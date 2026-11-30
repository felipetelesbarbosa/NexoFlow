"""Conciliação FARMA. Apenas a criação opcional usa um destino Weni de laboratório."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from business_identity import cpf_checksum_valid
from order_history import HistoryQuery, IdentityIndex, _cpf, identity, normalize_order
from pedido_utils import business_order_datetime

from .farma_read_probe import farmalider_client_from_worker
from .real_plan import collect_history
from .real_read_probe import weni_client_from_worker
from .real_read_transport import (
    ProbePending,
    ReadOnlySession,
    private_token,
    require_scope,
)
from .weni_datalake import BASE, iso, retry_after, stamp

STATE = Path("/var/lib/nexoflow-weni-datalake")
CONTACTS = BASE + "contacts.json"
LAB = "Laboratório e Homologação"
WINDOW = timedelta(hours=24)


def uuid(value):
    try:
        return str(UUID(str(value)))
    except ValueError:
        return ""


def fields(contact):
    result = contact.get("fields")
    if not isinstance(result, dict):
        return {}
    return {k: v.get("value") if isinstance(v, dict) else v for k, v in result.items()}


def as_customer(contact):
    data = fields(contact)
    urns = contact.get("urns") or []
    return {
        "cpf": data.get("cpf"),
        "nome": data.get("nome") or contact.get("name"),
        "celular": data.get("celular")
        or data.get("telefone")
        or data.get("whatsapp")
        or next((u for u in urns if str(u).startswith(("whatsapp:", "tel:"))), ""),
    }


def directory_rows(payload):
    if not isinstance(payload, (list, Iterator)):
        raise ProbePending("CADASTRO_OFICIAL_INDISPONIVEL")
    candidates = defaultdict(set)
    incomplete = False
    for raw in payload:
        row = raw.get("cliente", raw) if isinstance(raw, dict) else None
        if not isinstance(row, dict):
            incomplete = True
            continue
        markers = {
            str(part.get("segmento")).strip().upper()
            for part in (raw, row)
            if part.get("segmento") not in (None, "")
        }
        owner = identity(row.get("id"))
        if not owner or markers - {"FARMA"}:
            incomplete = True
            continue
        candidates[owner].add(
            (
                _cpf(row.get("cpf")),
                str(row.get("nome") or "").strip(),
                str(row.get("celular") or row.get("telefone") or "").strip(),
            )
        )
    owners = {
        owner: dict(zip(("cpf", "nome", "celular"), next(iter(values)), strict=True))
        for owner, values in candidates.items()
        if len(values) == 1
    }
    if not owners:
        raise ProbePending("CADASTRO_OFICIAL_INDISPONIVEL")
    return owners, incomplete or len(owners) != len(candidates)


@dataclass(frozen=True)
class TransferCoverage:
    start: datetime | None
    end: datetime | None
    gaps: tuple[tuple[datetime, datetime], ...] = ()

    def covers(self, start, end):
        return bool(
            self.start
            and self.end
            and self.start <= start
            and end <= self.end
            and not any(a <= end and start <= b for a, b in self.gaps)
        )


def reconcile(orders, tickets, contacts, owners, *, coverage, directory_partial=False):
    """Não altera a READY. Cada pedido válido recebe um único estado."""
    weni = IdentityIndex(contacts.values(), transferencias=True)
    official = IdentityIndex(
        (
            {
                "uuid": owner,
                "name": data["nome"],
                "fields": {"cpf": data["cpf"], "celular": data["celular"]},
            }
            for owner, data in owners.items()
        ),
        transferencias=True,
    )
    identities = {owner: weni.match(data) for owner, data in owners.items()}
    matches = defaultdict(list)
    for owner, (contact, _) in identities.items():
        if contact:
            matches[contact].append(owner)

    by_contact = defaultdict(list)
    missing = []
    for ticket, occurred, contact in tickets:
        if contact in contacts:
            by_contact[contact].append((ticket, occurred))
        else:
            missing.append(occurred)

    results = []
    creation = {}
    summary = Counter()
    for order_id, owner, emitted in orders:
        contact, reason = identities.get(owner, ("", "CADASTRO_OFICIAL_AUSENTE"))
        person = owners.get(owner)
        state, ticket_id = "Identidade em revisão", None
        if emitted is None:
            state = "Horário do pedido pendente"
        elif person and reason == "SEM_CONTATO" and not directory_partial:
            # A identidade do cadastro oficial também precisa ser única, inclusive
            # quando nenhum contato foi encontrado na Weni.
            if (
                official.match(person)[0] == owner
                and official.match({**person, "cpf": ""})[0] == owner
            ):
                state = "Contato ausente na Weni"
                creation.setdefault(owner, (order_id, person))
        elif contact and len(matches[contact]) == 1:
            reverse = official.match(as_customer(contacts[contact]))[0]
            if reverse == owner:
                eligible = [
                    (i, at)
                    for i, at in by_contact[contact]
                    if at <= emitted <= at + WINDOW
                ]
                if len(eligible) > 1:
                    state = "Múltiplos atendimentos candidatos"
                elif (
                    not coverage.covers(emitted - WINDOW, emitted)
                    or directory_partial
                    or any(at <= emitted <= at + WINDOW for at in missing)
                ):
                    state = (
                        "Um candidato com cobertura parcial"
                        if eligible
                        else "Cobertura de atendimento pendente"
                    )
                elif eligible:
                    ticket_id = eligible[0][0]
                    state = (
                        "Conciliado por CPF"
                        if reason == "CPF_VALIDO_UNICO"
                        else "Conciliado por nome e telefone"
                    )
                else:
                    state = (
                        "Pedido fora da janela"
                        if by_contact[contact]
                        else "Sem atendimento elegível"
                    )
        summary[state] += 1
        results.append((order_id, ticket_id, state))
    return results, creation, dict(summary)


def read_transfers(connection, start, cutoff):
    bounds = dict(
        connection.execute(
            "SELECT chave,valor FROM controle WHERE chave IN ('inicio_cobertura','continuo')"
        )
    )
    begin, read_to = (bounds.get(key) for key in ("inicio_cobertura", "continuo"))
    lower, upper = (
        value.isoformat(timespec="microseconds") for value in (start, cutoff)
    )
    gaps = [
        (stamp(a), stamp(b))
        for a, b in connection.execute(
            "SELECT inicio,fim FROM revisoes WHERE fim>=? AND inicio<=?", (lower, upper)
        )
    ]
    rows = connection.execute(
        """SELECT id,ocorrido,recibo,conflito FROM tickets
           WHERE ocorrido>=? AND ocorrido<=? ORDER BY ocorrido,id""",
        (lower, upper),
    ).fetchall()
    gaps.extend(
        (stamp(t), stamp(t)) for _, t, receipt, fault in rows if not receipt or fault
    )
    return {
        i: stamp(t) for i, t, receipt, conflict in rows if receipt and not conflict
    }, TransferCoverage(
        stamp(begin) if begin else None,
        stamp(read_to) if read_to else None,
        tuple(gaps),
    )


def read_ticket_contacts(weni, transfers, start):
    if not transfers:
        return {}
    # A API filtra pela modificação do ticket. O fim do recorte comercial não
    # pode excluir um ticket antigo que foi alterado depois.
    rows = weni._iter_paginated(
        BASE + "tickets.json",
        {"after": weni.format_datetime(start)},
        item_label="tickets",
        strict_items=True,
    )
    found = {}
    for row in rows:
        ticket = uuid(row.get("uuid"))
        if ticket not in transfers:
            continue
        contact = row.get("contact")
        contact = uuid(contact.get("uuid") if isinstance(contact, dict) else contact)
        if ticket in found and found[ticket] != contact:
            raise ProbePending("TICKET_COM_CONTATOS_DIVERGENTES")
        found[ticket] = contact
        if len(found) == len(transfers):
            break
    return found


def read_contacts(weni):
    contacts = {}
    for row in weni._iter_paginated(
        CONTACTS, {"deleted": "false"}, item_label="contatos", strict_items=True
    ):
        key = uuid(row.get("uuid"))
        if not key or (key in contacts and contacts[key] != row):
            raise ProbePending("LISTAGEM_DE_CONTATOS_INCONSISTENTE")
        contacts[key] = row
    return contacts


def precise_time(raw):
    if not isinstance(raw, str) or len(raw.strip()) <= 10:
        return None
    return business_order_datetime(raw)


def already_in_lab(contacts, person):
    existing, state = IdentityIndex(contacts, transferencias=True).match(person)
    return "já existe" if existing else state


def create_lab_contact(db, weni, contacts, owner, person):
    """Espelha o Windows: procura antes do POST e reserva uma tentativa durável."""
    from customer_discovery import contact_phones, phone_lookup_keys
    from order_history import transfer_phone
    from weni_client import WeniError

    number = transfer_phone(person["celular"])
    if len(number) not in (10, 11):
        return "Telefone sem DDD confirmado"
    state = already_in_lab(contacts, person)
    if state == "já existe":
        with db:
            db.execute(
                "UPDATE criacoes SET situacao='confirmado' WHERE cliente=?", (owner,)
            )
        return state
    if state != "SEM_CONTATO":
        return state
    urn = "whatsapp:55" + number
    for variant in sorted(phone_lookup_keys(number)):
        for prefix in ("whatsapp:", "tel:+"):
            current = list(
                weni._iter_paginated(
                    CONTACTS,
                    {"deleted": "false", "urn": prefix + variant},
                    item_label="contatos",
                    strict_items=True,
                )
            )
            if current:
                state = (
                    already_in_lab(current, person)
                    if len(current) == 1
                    else "Identidade em revisão"
                )
                if state == "já existe":
                    with db:
                        db.execute(
                            "UPDATE criacoes SET situacao='confirmado' WHERE cliente=?",
                            (owner,),
                        )
                return state
    with db:
        reserved = db.execute(
            "INSERT OR IGNORE INTO criacoes VALUES (?,'pendente')", (owner,)
        )
        if not reserved.rowcount:
            return "Criação anterior em conferência"
    cpf = _cpf(person["cpf"])
    expected = {"cpf": cpf} if cpf_checksum_valid(cpf) else {}
    try:
        created = weni.create_contact(name=person["nome"], urns=[urn], fields=expected)
    except WeniError as exc:
        if exc.status_code in {400, 401, 403, 404, 422}:
            with db:
                db.execute("DELETE FROM criacoes WHERE cliente=?", (owner,))
            return "Criação recusada"
        return "Criação sem confirmação"
    if (
        not isinstance(created, dict)
        or not uuid(created.get("uuid"))
        or "55" + number not in contact_phones(created)
        or (already_in_lab([created], person) != "já existe")
    ):
        return "Criação sem confirmação"
    with db:
        db.execute(
            "UPDATE criacoes SET situacao='confirmado' WHERE cliente=?", (owner,)
        )
    contacts.append(created)
    return "Criado no laboratório"


@contextmanager
def laboratory(*, production=False):
    from weni_client import WeniClient

    variable = (
        "HUB_WENI_FARMA_WRITE_TOKEN_FILE"
        if production
        else "HUB_WENI_LAB_CONTACT_TOKEN_FILE"
    )
    expected_org = "Delivery FarmaLíder" if production else LAB
    token = private_token(variable)
    # A produção pode reutilizar a credencial Flows da mesma organização.
    # O laboratório continua separado da origem comercial.
    if not production and token == private_token("HUB_WENI_FLOWS_READ_TOKEN_FILE"):
        raise ProbePending("CREDENCIAL_WENI_LAB_EXCLUSIVA")

    class LabSession(ReadOnlySession):
        verified = False

        def _method_allowed(self, method, path, query):
            return method == "GET" or (
                self.verified
                and method == "POST"
                and path == "/api/v2/contacts.json"
                and not query
            )

    class LabClient(WeniClient):
        def _check_profile_org(self):
            org = self.get_org()
            if not isinstance(org, dict) or org.get("name") != expected_org:
                raise ProbePending("PROJETO_WENI_DESTINO_NAO_CONFIRMADO")
            session.verified = self._profile_verified = True

    client = LabClient(token, retry_mutations=False)
    original = client.session
    try:
        session = LabSession(
            host="flows.weni.ai",
            port=443,
            path_allowed=lambda p: p in ("/api/v2/org.json", "/api/v2/contacts.json"),
            proxy_var="HUB_SOURCE_PROXY_URL",
            proxy_expected="http://farma-fontes-egress:3128",
        )
        session.headers.update(original.headers)
        client.session = session
        client._check_profile_org()
        yield client
    finally:
        original.close()
        client.close()


@contextmanager
def reconciliation_stage(stage):
    """Propaga apenas a etapa e diagnósticos internos, nunca o texto do fornecedor."""
    try:
        yield
    except ProbePending as exc:
        if exc.etapa is None:
            exc.etapa = stage
        raise
    except Exception as exc:
        failure = ProbePending("FALHA_NA_LEITURA_OU_CONCILIACAO")
        failure.etapa = stage
        status = getattr(exc, "status_code", None)
        if type(status) is int and 400 <= status <= 599:
            failure.http = status
        raise failure from None


def farm_cooldown(header=None):
    path = STATE / "farmalider-retomar-em"
    now = datetime.now(UTC)
    if header is not None:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(iso(retry_after(header, now)), encoding="ascii")
        temporary.replace(path)
        raise ProbePending("FARMALIDER_RETRY_AFTER")
    if path.exists() and stamp(path.read_text(encoding="ascii")) > now:
        raise ProbePending("FARMALIDER_RETRY_AFTER")


def run(query, lab_customer=None, *, production=False, cutoff=None):
    if production:
        require_scope(production=True)
        if lab_customer or private_token("HUB_FARMA_CREATION_OWNER_FILE") != "hub":
            raise ProbePending("EXCLUSIVIDADE_DE_CRIACAO_NAO_CONFIRMADA")
    else:
        require_scope()
    cutoff = cutoff if cutoff is not None else datetime.now(UTC)
    start = query.start_at.astimezone(UTC) - WINDOW
    end = min(query.end_at.astimezone(UTC), cutoff)
    with (STATE / "conciliacao.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProbePending("CONCILIACAO_EM_ANDAMENTO") from None
        state_file = STATE / "coleta.sqlite3"
        with closing(
            sqlite3.connect(state_file.as_uri() + "?mode=ro", uri=True)
        ) as events:
            events.execute("BEGIN")
            transfers, coverage = read_transfers(events, start, end)
        farm_options = (
            {"production": True, "cooldown": farm_cooldown} if production else {}
        )
        with farmalider_client_from_worker(**farm_options) as farm:
            with reconciliation_stage("farmalider_historico"):
                records, raw = collect_history(farm, query, cutoff, max_pages=100)
            with reconciliation_stage("farmalider_cadastros"):
                owners, incomplete = directory_rows(farm.iter_clientes_segmento("FARMA"))
            with (
                reconciliation_stage("weni_organizacao"),
                weni_client_from_worker(
                    transferencias=True, **({"production": True} if production else {})
                ) as weni,
            ):
                with reconciliation_stage("weni_tickets"):
                    contacts_by_ticket = read_ticket_contacts(weni, transfers, start)
                with reconciliation_stage("weni_contatos"):
                    contacts = read_contacts(weni)
            orders = [
                (
                    record["id"],
                    record["owner"],
                    precise_time(raw[record["id"]]["capa"].get("emissao")),
                )
                for record in records
                if record["state"] == "valido"
            ]
            tickets = [
                (i, at, contacts_by_ticket.get(i, "")) for i, at in transfers.items()
            ]
            results, planned, summary = reconcile(
                orders,
                tickets,
                contacts,
                owners,
                coverage=coverage,
                directory_partial=incomplete,
            )
            with closing(sqlite3.connect(STATE / "conciliacao.sqlite3")) as db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS resultados(
                        inicio TEXT NOT NULL, fim TEXT NOT NULL, pedido TEXT NOT NULL, ticket TEXT,
                        situacao TEXT NOT NULL, corte TEXT NOT NULL, PRIMARY KEY(inicio,fim,pedido));
                    CREATE TABLE IF NOT EXISTS criacoes(cliente TEXT PRIMARY KEY,situacao TEXT NOT NULL);
                """)
                with db:
                    db.execute(
                        "DELETE FROM resultados WHERE inicio=? AND fim=?",
                        (query.start, query.end),
                    )
                    db.executemany(
                        "INSERT INTO resultados VALUES(?,?,?,?,?,?)",
                        [
                            (query.start, query.end, o, t, s, cutoff.isoformat())
                            for o, t, s in results
                        ],
                    )
                created = Counter()
                if lab_customer and lab_customer not in planned:
                    created["Cadastro de teste sem criação elegível"] += 1
                selected = (
                    sorted(planned)[:20]
                    if production
                    else ([lab_customer] if lab_customer in planned else [])
                )
                if selected:
                    with (
                        reconciliation_stage("weni_destino"),
                        laboratory(production=production) as target,
                    ):
                        target_contacts = list(read_contacts(target).values())
                        for owner in selected:
                            if (
                                production
                                and private_token("HUB_FARMA_CREATION_OWNER_FILE")
                                != "hub"
                            ):
                                raise ProbePending(
                                    "EXCLUSIVIDADE_DE_CRIACAO_NAO_CONFIRMADA"
                                )
                            order, person = planned[owner]
                            with reconciliation_stage("farmalider_reconfirmacao"):
                                confirmed = farm.get_pedido(order)
                            check = (
                                normalize_order(confirmed, "FARMA", cutoff.isoformat())
                                if (
                                    isinstance(confirmed, dict)
                                    and isinstance(confirmed.get("capa"), dict)
                                )
                                else {}
                            )
                            if (
                                check.get("id"),
                                check.get("owner"),
                                check.get("state"),
                            ) != (order, owner, "valido"):
                                created["Pedido precisa de reconfirmação"] += 1
                                continue
                            state = create_lab_contact(
                                db, target, target_contacts, owner, person
                            )
                            created[
                                "Contato criado"
                                if production and state == "Criado no laboratório"
                                else state
                            ] += 1
                if production and len(planned) > len(selected):
                    created["Aguardando próxima execução"] += len(planned) - len(
                        selected
                    )
    return {
        "ambiente": "producao" if production else "homologacao",
        "corte": cutoff.isoformat(),
        "inicio": query.start,
        "fim": query.end,
        "tickets_com_contato": sum(c in contacts for _, _, c in tickets),
        "tickets_sem_contato": sum(c not in contacts for _, _, c in tickets),
        "pedidos_validos": len(orders),
        "pedidos_cancelados": sum(row["state"] == "cancelado" for row in records),
        "pedidos_em_validacao": sum(
            row["state"] in {"pendente", "ignorado"} for row in records
        ),
        "cobertura_integral_datalake": coverage.covers(start, end)
        and all(c in contacts for _, _, c in tickets),
        "pendencia_na_origem": not coverage.covers(start, end)
        or incomplete
        or any(c not in contacts for _, _, c in tickets),
        "pedidos": summary,
        ("criacao" if production else "criacao_laboratorio"): dict(created),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Conciliação de transferências FARMA em homologação"
    )
    parser.add_argument("--inicio", required=True)
    parser.add_argument("--fim", required=True)
    parser.add_argument("--criar-no-laboratorio", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        lab_customer = None
        if args.criar_no_laboratorio:
            lab_customer = identity(os.environ.get("HUB_CONCILIACAO_CLIENTE_TESTE"))
            if not lab_customer:
                raise ProbePending("CADASTRO_CONTROLADO_NAO_SELECIONADO")
        result = run(HistoryQuery("FARMA", args.inicio, args.fim), lab_customer)
    except ProbePending as exc:
        print(json.dumps({"estado": "pendente", "motivo": str(exc)}))
        return 3
    except Exception:
        print(
            json.dumps(
                {"estado": "pendente", "motivo": "FALHA_NA_LEITURA_OU_CONCILIACAO"}
            )
        )
        return 3
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
