"""Conciliação privada FARMA, com estados distintos para Chats e histórico oficial."""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from requests.exceptions import RequestException

from business_identity import cpf_checksum_valid
from order_history import HistoryError, IdentityIndex, _cpf, identity, normalize_order
from order_history_store import HistoryStore, collect
from pedido_utils import BUSINESS_TIMEZONE

from .hybrid_trace import incremental_stage
from .real_read_transport import ProbePending
from .transfer_reconciliation import fields

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY, contato TEXT NOT NULL, abertura TEXT NOT NULL,
    encerramento TEXT NOT NULL, dono TEXT, pedido TEXT, motivo TEXT NOT NULL DEFAULT 'AGUARDANDO');
CREATE INDEX IF NOT EXISTS tickets_encerramento ON tickets(encerramento);
CREATE INDEX IF NOT EXISTS tickets_dono ON tickets(dono);
CREATE UNIQUE INDEX IF NOT EXISTS tickets_pedido ON tickets(pedido) WHERE pedido IS NOT NULL;
CREATE TABLE IF NOT EXISTS incremental_releituras (
    ticket TEXT PRIMARY KEY REFERENCES tickets(id), tentado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recibos (
    id TEXT PRIMARY KEY, etapa TEXT NOT NULL, corte TEXT NOT NULL, resumo TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recibos_n8n (
    execucao TEXT NOT NULL, recibo TEXT NOT NULL REFERENCES recibos(id),
    PRIMARY KEY(execucao, recibo));
CREATE INDEX IF NOT EXISTS recibos_n8n_recibo ON recibos_n8n(recibo);
CREATE TABLE IF NOT EXISTS historico_confirmado (
    janela TEXT PRIMARY KEY, resumo TEXT NOT NULL);
"""


def iso_stamp(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("HORARIO_SEM_FUSO")
    return at.astimezone(UTC).isoformat()


def correlate_receipt(db, receipt, execution_id):
    if execution_id:
        db.execute(
            "INSERT OR IGNORE INTO recibos_n8n(execucao,recibo) VALUES(?,?)",
            (execution_id, receipt),
        )


def save_receipt(db, phase, cutoff, report, *, execution_id=None, ambiente="homologacao"):
    result = {
        **report,
        "recibo": str(uuid4()),
        "etapa": phase,
        "corte_belem": cutoff.astimezone(BUSINESS_TIMEZONE).isoformat(),
        "origem": "hub",
        "ambiente": ambiente,
        "publicado": False,
    }
    db.execute(
        "INSERT INTO recibos VALUES(?,?,?,?)",
        (result["recibo"], phase, iso_stamp(cutoff.isoformat()), json.dumps(result)),
    )
    correlate_receipt(db, result["recibo"], execution_id)
    return result


def connect(path):
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    return db


def collect_chats(path, source, start, cutoff, *, execution_id=None, ambiente="homologacao"):
    from delivery_tickets import select_tickets

    rooms = source.list_closed_rooms(
        start=start,
        cutoff=cutoff,
        tag="Pedido Finalizado",
        max_pages=100,
    )
    observed = len(rooms)
    # Revalida a tag no payload e o encerramento no horário solicitado.
    rooms = [
        room
        for room in rooms
        if any(
            isinstance(tag, dict) and tag.get("name") == "Pedido Finalizado"
            for tag in room.get("tags", [])
        )
    ]
    tickets, rejected = select_tickets(rooms, cutoff=cutoff)
    first, last = iso_stamp(start.isoformat()), iso_stamp(cutoff.isoformat())
    with closing(connect(path)) as db, db:
        before = db.total_changes
        db.executemany(
            """INSERT INTO tickets(id,contato,abertura,encerramento) VALUES(?,?,?,?)
               ON CONFLICT(id) DO NOTHING""",
            (
                (t["chats_room_uuid"], t["contact_uuid"], opened, ended)
                for t in tickets
                if first <= (ended := iso_stamp(t["encerrado_em"])) < last
                and (opened := iso_stamp(t["aberto_em"])) <= ended
            ),
        )
        return save_receipt(
            db,
            "coleta",
            cutoff,
            {
                "estado": "conferido",
                "paginacao_completa": True,
                "paginas_lidas": getattr(source, "pages_read", 0),
                "janela_inicio_belem": start.astimezone(BUSINESS_TIMEZONE).isoformat(),
                "salas_lidas": observed,
                "consultas_api": {"chats_http": getattr(source, "requests_made", 0)},
                "tickets_novos": db.total_changes - before,
                "rejeitados": sum(rejected.values()),
            },
            execution_id=execution_id,
            ambiente=ambiente,
        )


def import_collected_tickets(path, collector):
    """Importa somente a fila confirmada do coletor de produção em uma leitura consistente."""
    uri = collector.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as source, closing(connect(path)) as target:
        source.execute("BEGIN")
        invalid = source.execute(
            """SELECT 1 FROM recibos WHERE etapa <> 'coleta'
               OR json_extract(resumo,'$.ambiente') IS NOT 'producao' LIMIT 1"""
        ).fetchone()
        confirmed = source.execute(
            """SELECT 1 FROM recibos WHERE json_extract(resumo,'$.estado')='conferido'
               AND json_extract(resumo,'$.paginacao_completa')=1 LIMIT 1"""
        ).fetchone()
        if invalid or not confirmed:
            raise ProbePending("COLETA_PRODUCAO_NAO_CONFIRMADA")
        with target:
            target.executemany(
                """INSERT INTO tickets(id,contato,abertura,encerramento) VALUES(?,?,?,?)
                   ON CONFLICT(id) DO NOTHING""",
                source.execute("SELECT id,contato,abertura,encerramento FROM tickets"),
            )


def directory(customers):
    owners, conflicts = {}, set()
    entries = []
    for raw in customers:
        if not isinstance(raw, dict) or not isinstance(
            row := raw.get("cliente", raw), dict
        ):
            raise ProbePending("CADASTRO_OFICIAL_INCOMPLETO")
        owner = identity(row.get("id"))
        markers = {
            str(v).upper() for v in (row.get("segmento"), raw.get("segmento")) if v
        }
        if not owner or markers - {"FARMA"}:
            continue
        candidate = {
            key: row.get(key) for key in ("cpf", "nome", "celular", "telefone", "email")
        }
        if owners.setdefault(owner, candidate) != candidate:
            conflicts.add(owner)
        # Inclui as variantes na busca para detectar conflito mesmo quando
        # somente uma delas coincide com o contato.
        entries.append({"uuid": owner, "fields": candidate})
    if not owners:
        raise ProbePending("CADASTRO_OFICIAL_INDISPONIVEL")
    return IdentityIndex(entries), owners, conflicts


def match_contact(contact, index, owners, conflicts):
    data = fields(contact)
    owner, reason = index.match_commercial(
        {
            "cpf": data.get("cpf"),
            "nome": data.get("nome") or contact.get("name"),
            "telefones": [
                data.get("telefone"),
                data.get("celular"),
                data.get("whatsapp"),
                *(contact.get("urns") or []),
            ],
            "email": data.get("email"),
            "emails": [
                urn for urn in contact.get("urns") or []
                if isinstance(urn, str) and urn.casefold().startswith("mailto:")
            ],
        }
    )
    if not owner or owner in conflicts:
        return None, "AMBIGUO" if owner in conflicts else reason
    cpf = _cpf(owners[owner]["cpf"])
    if not cpf_checksum_valid(cpf):
        return None, "CPF_OFICIAL_INDISPONIVEL"
    if index.match_commercial({"cpf": cpf})[0] != owner:
        return None, "AMBIGUO"
    return (owner, cpf), reason


def read_order(farm, owner, cpf, cutoff):
    raw = farm.read_latest_for_hybrid(cpf)
    rows = raw if isinstance(raw, list) else [raw] if raw is not None else []
    if not rows:
        return None, "SEM_PEDIDO_NA_CONSULTA"
    if len(rows) != 1:
        return None, "AMBIGUO"
    row = rows[0]
    if not isinstance(row, dict) or not isinstance(
        customer := row.get("cliente"), dict
    ):
        return None, "RESPOSTA_OFICIAL_INCOMPLETA"
    if identity(customer.get("id")) != owner or _cpf(customer.get("cpf")) != cpf:
        return None, "IDENTIDADE_DIVERGENTE"
    header = row.get("ultimoPedido")
    if header is None and "ultimoPedido" in row:
        return None, "SEM_PEDIDO_NA_CONSULTA"
    if not isinstance(header, dict):
        return None, "RESPOSTA_OFICIAL_INCOMPLETA"
    oid = identity(header.get("id"))
    if not oid or identity(header.get("codCliente")) != owner:
        return None, "IDENTIDADE_DIVERGENTE"
    full = farm.get_pedido(oid)
    if not full:
        return None, "RESPOSTA_OFICIAL_INCOMPLETA"
    record = normalize_order(full, "FARMA", cutoff)
    if record["id"] != oid or record["owner"] != owner:
        return None, "IDENTIDADE_DIVERGENTE"
    if record["state"] not in ("valido", "cancelado"):
        return None, "PEDIDO_NAO_VALIDADO"
    return record, "VALIDADO"


def reconcile_incremental(path, weni, farm, cutoff, *, limit=100, execution_id=None, ambiente="homologacao", deadline=None):
    incremental_stage("selecao_tickets")
    stamp = iso_stamp(cutoff.isoformat())
    with closing(connect(path)) as db:
        rows = db.execute(
            """SELECT t.id,t.contato,t.abertura,t.encerramento FROM tickets t
               LEFT JOIN incremental_releituras r ON r.ticket=t.id
               WHERE t.motivo='AGUARDANDO' AND t.encerramento <= ?
               ORDER BY coalesce(r.tentado,t.encerramento),t.encerramento,t.id LIMIT ?""",
            (stamp, limit),
        ).fetchall()
        if not rows:
            incremental_stage("persistencia_recibo")
            with db:
                return save_receipt(
                    db,
                    "incremental",
                    cutoff,
                    {
                        "estado": "conferido",
                        "pedidos_conciliados": 0,
                        "consultas_api": {},
                        "casos_ambiguos": 0,
                        "encaminhados_historico": 0,
                    },
                    execution_id=execution_id, ambiente=ambiente,
                )
        from farmalider_client import (
            FarmaliderAuthError,
            FarmaliderError,
            FarmaliderUnavailableError,
        )
        from weni_client import WeniError

        incremental_stage("consulta_origem")
        index, owners, conflicts = directory(farm.iter_clientes_segmento("FARMA"))
        contacts, latest = {}, {}
        matched = defaultdict(list)
        records = {}
        delayed = {}
        retry = {}
        contact_errors, order_errors = {}, {}
        official_owners = {}
        interrupted = None
        http_status = None
        for ticket, uid, opened, ended in rows:
            if deadline is not None and monotonic() >= deadline:
                interrupted = "LIMITE_DE_TEMPO_INCREMENTAL"
                break
            if uid in contact_errors:
                retry[ticket] = contact_errors[uid]
                continue
            if uid not in contacts:
                try:
                    contact = weni.get_contact(uuid=uid)
                except ProbePending as exc:
                    interrupted = (
                        "LIMITE_DE_TEMPO_INCREMENTAL" if str(exc) == "LIMITE_AMOSTRA_EXCEDIDO"
                        else "WENI_FLOWS_INDISPONIVEL"
                    )
                    http_status = exc.http
                    break
                except (WeniError, RequestException, TimeoutError) as exc:
                    retry[ticket] = contact_errors[uid] = "WENI_CONTATO_INDISPONIVEL"
                    if isinstance(exc, WeniError) and exc.status_code in {401, 403, 429}:
                        interrupted = retry[ticket]
                        http_status = exc.status_code
                        break
                    continue
                contacts[uid] = (
                    contact if contact and str(contact.get("uuid")) == uid else None
                )
            contact = contacts[uid]
            if not contact:
                delayed[ticket] = "CONTATO_NAO_CONFIRMADO"
                continue
            locator, reason = match_contact(contact, index, owners, conflicts)
            if locator is None:
                delayed[ticket] = reason
                continue
            owner, cpf = locator
            official_owners[ticket] = owner
            if owner in order_errors:
                retry[ticket] = order_errors[owner]
                continue
            if owner not in latest:
                try:
                    latest[owner] = read_order(farm, owner, cpf, cutoff)
                except ProbePending as exc:
                    if str(exc) == "FARMALIDER_RETRY_AFTER":
                        interrupted, http_status = "FARMALIDER_RETRY_AFTER", 429
                    elif str(exc) == "LIMITE_AMOSTRA_EXCEDIDO":
                        interrupted = "LIMITE_DE_TEMPO_INCREMENTAL"
                    else:
                        interrupted = retry[ticket] = "FARMALIDER_CONSULTA_INDISPONIVEL"
                        http_status = exc.http
                    break
                except (FarmaliderError, HistoryError, RequestException, TimeoutError) as exc:
                    retry[ticket] = order_errors[owner] = "FARMALIDER_CONSULTA_INDISPONIVEL"
                    if isinstance(exc, (FarmaliderAuthError, FarmaliderUnavailableError)):
                        interrupted = retry[ticket]
                        break
                    continue
            order, reason = latest[owner]
            if not order:
                delayed[ticket] = reason
                continue
            emitted = iso_stamp(order["date"])
            if not opened <= emitted <= ended:
                delayed[ticket] = "FORA_DO_ATENDIMENTO"
                continue
            records[order["id"]] = order
            matched[order["id"]].append((ticket, uid, order["state"]))
        incremental_stage("persistencia_recibo")
        confirmed = {}
        with db:
            db.executemany(
                "UPDATE tickets SET dono=? WHERE id=?",
                [(owner, ticket) for ticket, owner in official_owners.items()],
            )
            for oid, candidates in matched.items():
                ticket, uid, state = candidates[0]
                # Uma segunda sala do mesmo contato, ainda em outra página do
                # lote, também impede atribuir o pedido a um único atendimento.
                emitted = iso_stamp(records[oid]["date"])
                overlap = db.execute(
                    """SELECT count(*) FROM tickets WHERE contato=? AND abertura<=?
                       AND encerramento>=?""",
                    (uid, emitted, emitted),
                ).fetchone()[0]
                if (
                    len(candidates) != 1
                    or overlap != 1
                    or db.execute(
                        "SELECT 1 FROM tickets WHERE pedido=? AND id!=?", (oid, ticket)
                    ).fetchone()
                ):
                    delayed.update(
                        (candidate[0], "AMBIGUO") for candidate in candidates
                    )
                elif state == "cancelado":
                    delayed[ticket] = "CANCELADO_APURAR_NO_HISTORICO"
                else:
                    confirmed[ticket] = oid
            db.executemany(
                "UPDATE tickets SET pedido=?,motivo='CONCILIADO' WHERE id=?",
                [(oid, ticket) for ticket, oid in confirmed.items()],
            )
            db.executemany(
                "UPDATE tickets SET motivo=? WHERE id=?",
                [(reason, ticket) for ticket, reason in delayed.items()],
            )
            db.executemany(
                """INSERT INTO incremental_releituras(ticket,tentado) VALUES(?,?)
                   ON CONFLICT(ticket) DO UPDATE SET tentado=excluded.tentado""",
                [(ticket, stamp) for ticket in retry],
            )
            db.executemany(
                "DELETE FROM incremental_releituras WHERE ticket=?",
                [(ticket,) for ticket in confirmed.keys() | delayed.keys()],
            )
            pending = Counter(delayed.values()) + Counter(retry.values())
            if interrupted and interrupted not in retry.values():
                pending[interrupted] += 1
            waiting = db.execute(
                """SELECT count(*) FROM incremental_releituras r JOIN tickets t ON t.id=r.ticket
                   WHERE t.motivo='AGUARDANDO' AND t.encerramento <= ?""",
                (stamp,),
            ).fetchone()[0]
            unprocessed = len(rows) - len(confirmed) - len(delayed) - len(retry)
            if unprocessed:
                pending["TICKETS_NAO_PROCESSADOS"] = unprocessed
            if waiting > len(retry):
                pending["TICKETS_AGUARDANDO_RELEITURA"] = waiting - len(retry)
            metrics = farm.metrics_snapshot()
            telemetry = {
                "contatos": len(contacts) + len(contact_errors),
                "clientes_por_cpf": len(latest) + len(order_errors),
                "cadastro": 1,
                "farmalider_http": int(metrics["total_requests"]),
            }
            if errors := int(metrics.get("server_errors", 0)):
                telemetry["farmalider_5xx"] = errors
            return save_receipt(
                db,
                "incremental",
                cutoff,
                {
                    "estado": "parcial" if waiting or interrupted else "conferido",
                    "http_origem": http_status,
                    "pedidos_conciliados": len(confirmed),
                    "casos_ambiguos": sum(
                        reason == "AMBIGUO" for reason in delayed.values()
                    ),
                    "encaminhados_historico": len(delayed),
                    "consultas_api": telemetry,
                    "pendencias": dict(pending),
                },
                execution_id=execution_id, ambiente=ambiente,
            )


def review_pending_tickets(db, staged, query):
    """Usa só a janela confirmada para resolver candidatos com dono já comprovado."""
    first, last = (
        iso_stamp(query.start_at.isoformat()),
        iso_stamp(query.end_at.isoformat()),
    )
    candidates = defaultdict(list)
    for row in staged.records():
        if row["state"] == "valido":
            candidates[row["owner"]].append((row["id"], iso_stamp(row["date"])))
    pending = db.execute(
        """SELECT id,dono,abertura,encerramento FROM tickets WHERE dono IS NOT NULL
           AND motivo NOT IN ('AGUARDANDO','CONCILIADO','HISTORICO_COMPATIVEL')
           AND abertura>=? AND encerramento<=?""",
        (first, last),
    ).fetchall()
    verified = 0
    for ticket, owner, opened, ended in pending:
        possible = [
            (order, at) for order, at in candidates[owner] if opened <= at <= ended
        ]
        if len(possible) != 1:
            continue
        order, at = possible[0]
        rooms = db.execute(
            """SELECT count(*) FROM tickets WHERE dono=? AND abertura<=?
               AND encerramento>=?""",
            (owner, at, at),
        ).fetchone()[0]
        if (
            rooms == 1
            and not db.execute(
                "SELECT 1 FROM tickets WHERE pedido=?", (order,)
            ).fetchone()
        ):
            db.execute(
                "UPDATE tickets SET pedido=?,motivo='HISTORICO_COMPATIVEL' WHERE id=?",
                (order, ticket),
            )
            verified += 1
    return verified


def reconcile_history(path, spool, farm, query, cutoff, *, max_pages=100, execution_id=None, ambiente="homologacao"):
    with closing(connect(path)) as db, closing(sqlite3.connect(spool)) as staging:
        staged = HistoryStore(staging, "FARMA")
        canonical = HistoryStore(db, "FARMA")
        last_receipt = db.execute(
            "SELECT resumo FROM historico_confirmado WHERE janela=?", (str(spool.name),)
        ).fetchone()
        if last_receipt:
            previous = json.loads(last_receipt[0])
            with db:
                correlate_receipt(db, previous["recibo"], execution_id)
            return previous
        # A página confirmada pertence à data civil; a observação oficial
        # da resposta valida emissões do pedido.
        failure = None
        try:
            result = collect(
                farm,
                staged,
                query,
                now=cutoff.isoformat(),
                max_pages=max_pages,
                include_totals=False,
                use_page_receipt_time=True,
            )
        except HistoryError as exc:
            failure = "HISTORICO_ORIGEM_NAO_CONFIRMADO"
            if str(exc) in {
                "TOTAL_INSTAVEL_RECONCILIAR",
                "PAGINA_REPETIDA_RECONCILIAR",
            }:
                staged.begin(query, restart=True)
            result = dict(staged.state(query), pages_this_run=0)
        except Exception:
            failure = "HISTORICO_ORIGEM_INDISPONIVEL"
            result = dict(staged.state(query), pages_this_run=0)
        complete = (
            result["status"] == "extraida"
            and result["total"] == result["received"]
            and not staging.execute("SELECT 1 FROM history_issues LIMIT 1").fetchone()
            and staging.execute("SELECT count(*) FROM history_orders").fetchone()[0]
            == result["received"]
        )
        cursor = result["next_page"]
        if type(cursor) is not int:
            raise ProbePending("CHECKPOINT_INVALIDO")
        metrics = farm.metrics_snapshot()
        telemetry = {"farmalider_http": int(metrics["total_requests"])}
        if errors := int(metrics.get("server_errors", 0)):
            telemetry["farmalider_5xx"] = errors
        report = {
            "paginacao_completa": complete,
            "inicio": query.start,
            "fim": query.end,
            "proxima_pagina": cursor,
            "paginas_confirmadas": cursor - 1,
            "consultas_api": telemetry,
            "pedidos_recuperados": None,
            "pedidos_atualizados": None,
            "estado": "parcial",
        }
        if not complete:
            if failure:
                report["pendencias"] = {failure: 1}
            with db:
                return save_receipt(db, "historico", cutoff, report, execution_id=execution_id, ambiente=ambiente)
        recovered, changes = 0, Counter()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                # Modificações acumulam apenas após cardinalidade/qualidade da janela
                # inteira. Um conflito interrompe a transação e preserva a base.
                for oid, previous in db.execute(
                    "SELECT id,record FROM history_orders WHERE segment='FARMA'"
                ):
                    record = json.loads(previous)
                    if (
                        query.contains(record["date"])
                        and not staging.execute(
                            "SELECT 1 FROM history_orders WHERE segment='FARMA' AND id=?",
                            (oid,),
                        ).fetchone()
                    ):
                        raise ProbePending("HISTORICO_SOBREPOSICAO_INCOMPLETA")
                for raw, at in staging.execute(
                    "SELECT record,updated FROM history_orders ORDER BY id"
                ):
                    order = json.loads(raw)
                    if order["state"] not in ("valido", "cancelado"):
                        raise ProbePending("HISTORICO_FINANCEIRO_PENDENTE")
                    previous = db.execute(
                        "SELECT updated FROM history_orders WHERE segment='FARMA' AND id=?",
                        (order["id"],),
                    ).fetchone()
                    if previous and iso_stamp(previous[0]) > iso_stamp(at):
                        changes["observacao_antiga"] += 1
                        continue
                    change = canonical.upsert(order, now=at, mode="reconciliacao")
                    changes[change] += 1
                    if (
                        change == "novo"
                        and not db.execute(
                            "SELECT 1 FROM tickets WHERE pedido=? AND motivo='CONCILIADO'",
                            (order["id"],),
                        ).fetchone()
                    ):
                        recovered += 1
                if changes["preservado"]:
                    raise ProbePending("HISTORICO_CONFLITANTE")
                # Mantém os recortes e checkpoints do livro canônico junto dos fatos.
                window = staging.execute(
                    "SELECT * FROM history_windows WHERE key=?", (query.key,)
                ).fetchone()
                existing = db.execute(
                    "SELECT updated FROM history_windows WHERE key=?", (query.key,)
                ).fetchone()
                if not existing or iso_stamp(existing[0]) <= iso_stamp(window[-1]):
                    db.execute(
                        "INSERT OR REPLACE INTO history_windows VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        window,
                    )
                    db.execute(
                        "DELETE FROM history_seen WHERE window_key=?", (query.key,)
                    )
                    db.executemany(
                        "INSERT INTO history_seen VALUES(?,?,?)",
                        staging.execute(
                            "SELECT * FROM history_seen WHERE window_key=?",
                            (query.key,),
                        ),
                    )
                report.update(
                    estado="conferido",
                    pedidos_recuperados=recovered,
                    pedidos_atualizados=changes["atualizado"],
                    pedidos_oficiais=result["received"],
                    observacoes_antigas=changes["observacao_antiga"],
                    tickets_reconferidos=review_pending_tickets(db, staged, query),
                )
                receipt = save_receipt(db, "historico", cutoff, report, execution_id=execution_id, ambiente=ambiente)
                db.execute(
                    "INSERT INTO historico_confirmado VALUES(?,?)",
                    (spool.name, json.dumps(receipt)),
                )
                return receipt
        except ProbePending as exc:
            report.update(
                estado="parcial", paginacao_completa=False, pendencias={str(exc): 1}
            )
            with db:
                return save_receipt(db, "historico", cutoff, report, execution_id=execution_id, ambiente=ambiente)
