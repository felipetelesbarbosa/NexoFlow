"""Leitura privada das evidências FARMA; somente o agregado sai do worker."""

import os
import re
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin
from uuid import UUID

import psycopg
import requests
from psycopg.rows import dict_row
from urllib3.exceptions import ReadTimeoutError

from pedido_utils import BUSINESS_TIMEZONE
from publication_receipt import ready_receipt_matches

from .classification_checkpoint import ClassificationCheckpoint, ClassificationPending
from .real_read_probe import ACCOUNT
from .real_read_transport import ProbePending, ReadOnlySession, private_token


@contextmanager
def snapshot():
    dsn = Path(os.environ["HUB_ATRIBUICAO_DSN_FILE"]).read_text().strip()
    database = {
        "producao": "nexoflow_datastudio",
        "homologacao": "nexoflow_datastudio_homologacao",
    }[os.environ["HUB_AMBIENTE"]]
    with (
        psycopg.connect(dsn, connect_timeout=5) as connection,
        connection.cursor(row_factory=dict_row) as db,
    ):
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        db.execute("SET LOCAL statement_timeout='40s'")
        pointer = db.execute("""SELECT *,current_database() AS banco,current_user AS papel
                                FROM farma.ds_fontes_ready""").fetchone()
        if (
            not pointer
            or pointer["banco"] != database
            or pointer["papel"] != "nf_fontes_farma_leitor"
        ):
            raise ProbePending("DESTINO_READY_DIVERGENTE")
        receipt = pointer["recibo"]
        if not re.fullmatch(
            "[0-9a-f]{64}", receipt.get("manifest_hash", "")
        ) or not ready_receipt_matches(
            receipt,
            revision=str(pointer["revisao"]),
            manifest_hash=receipt["manifest_hash"],
            version=pointer["versao"],
        ):
            raise ProbePending("RECIBO_READY_DIVERGENTE")
        yield db, pointer


class FlowsEvents:
    """As listas planas do Datalake usam offset; envelopes seguem o cursor da origem."""

    url = "https://flows.weni.ai/api/v2/events.json"

    def __init__(self, session):
        self.session = session

    def _page(self, url, params):
        # Repetir o mesmo GET conserva o cursor e o prazo absoluto da sessão.
        for seconds in (20, 60):
            try:
                return self.session.get(url, params=params, timeout=(5, seconds), allow_redirects=False)
            except requests.Timeout:
                continue
            except requests.ConnectionError as exc:
                # requests envolve timeouts ocorridos durante a leitura do corpo.
                if not exc.args or not isinstance(exc.args[0], ReadTimeoutError):
                    raise
        raise ProbePending("WENI_EVENTOS_TIMEOUT")

    def pages(self, after, before, query):
        url = self.url
        params = dict(
            query,
            date_start=after.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            date_end=before.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            limit=100,
            offset=0,
        )
        previous = None
        cursors = set()
        while True:
            response = self._page(url, params)
            if response.status_code != 200:
                raise ProbePending(f"WENI_HTTP_{response.status_code}")
            body = response.json()
            rows = body.get("results") if isinstance(body, dict) else body
            if (
                not isinstance(rows, list)
                or len(rows) > 100
                or any(not isinstance(row, dict) for row in rows)
            ):
                raise ProbePending("PAGINA_WENI_INVALIDA")
            if rows and previous == rows:
                raise ProbePending("PAGINA_WENI_REPETIDA")
            yield from rows
            previous = rows
            if isinstance(body, dict):
                if "next" not in body:
                    raise ProbePending("PAGINACAO_WENI_INCOMPLETA")
                link = body["next"]
                if link is None:
                    return
                if not isinstance(link, str) or not link.strip():
                    raise ProbePending("CURSOR_WENI_INVALIDO")
                url = urljoin(self.url, link)
                if url.split("?", 1)[0] != self.url or url in cursors or "#" in url:
                    raise ProbePending("CURSOR_WENI_INVALIDO")
                cursors.add(url)
                params = None
            elif not rows:
                return
            elif params is None:
                raise ProbePending("PAGINACAO_WENI_INCOMPLETA")
            else:
                params["offset"] += len(rows)

    def list_ctwa_events(self, *, after, before):
        return self.pages(after, before, {"event_name": "ctwa"})

    def list_conversation_classifications(self, urn, *, after, before):
        return self.pages(
            after,
            before,
            {
                "event_name": "weni_nexus_data",
                "key": "conversation_classification",
                "contact_urn": urn,
            },
        )


@contextmanager
def weni_source(deadline):
    token = private_token("HUB_ATRIBUICAO_WENI_FILE")
    project = str(UUID(os.environ["HUB_ATRIBUICAO_WENI_PROJETO"]))
    with ReadOnlySession(
        host="flows.weni.ai",
        port=443,
        path_allowed=lambda p: p in {"/api/v2/org.json", "/api/v2/events.json"},
        proxy_var="HUB_ATRIBUICAO_WENI_PROXY",
        proxy_expected="http://farma-weni-egress:3128",
    ) as session:
        session.headers.update(
            {"Authorization": "Token " + token, "Accept": "application/json"}
        )
        session.deadline = deadline
        response = session.get(
            "https://flows.weni.ai/api/v2/org.json",
            timeout=(5, 20),
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise ProbePending("PROJETO_WENI_NAO_CONFIRMADO")
        org = response.json()
        if (org.get("uuid"), org.get("name"), org.get("timezone")) != (
            project,
            "Delivery FarmaLíder",
            "America/Belem",
        ):
            raise ProbePending("PROJETO_WENI_DIVERGENTE")
        yield FlowsEvents(session)


def weni_inputs(client, first, last, cutoff, context, checkpoint_dir):
    from meta_ads_attribution import parse_conversations
    from meta_events import event_datetime, event_message

    begin = datetime.combine(first, time.min, BUSINESS_TIMEZONE) - timedelta(seconds=5)
    stop = min(
        cutoff, datetime.combine(last + timedelta(days=1), time.min, BUSINESS_TIMEZONE)
    )
    events = {}
    cursor = begin
    while cursor < stop:
        end = min(cursor + timedelta(days=7), stop)
        for row in client.list_ctwa_events(after=cursor, before=end):
            msg = event_message(row)
            at = event_datetime(row.get("date"))
            if not msg or at is None:
                raise ProbePending("EVENTO_CTWA_INVALIDO")
            ad = row["metadata"]["campaign_source"]
            if not begin <= at < stop:
                continue
            event = dict(
                segment="FARMA",
                event_id=msg["id"],
                date=at.isoformat(),
                contact_urn=msg["urn"],
                ad_id=ad,
                conversation_id=row["metadata"].get("conversation_id")
                or row.get("conversation_id"),
            )
            if events.setdefault(msg["id"], event) != event:
                raise ProbePending("EVENTO_CTWA_DIVERGENTE")
        cursor = end
    urns = sorted({event["contact_urn"] for event in events.values()})
    checkpoint = ClassificationCheckpoint(checkpoint_dir, context, events) if checkpoint_dir is not None else None
    progress = {key: context[key] for key in ("inicio", "fim", "corte", "revisao", "versao", "manifesto")}
    progress.update(total=len(urns), confirmadas=0, reaproveitadas=0)
    conversations = {}
    for index, urn in enumerate(urns):
        entries = checkpoint.read(index) if checkpoint else None
        if entries is None:
            try:
                entries = parse_conversations(
                    client.list_conversation_classifications(urn, after=begin, before=cutoff), urn
                )
            except ProbePending as exc:
                raise ClassificationPending(str(exc), progress) from None
            except requests.RequestException:
                raise ClassificationPending("WENI_CLASSIFICACAO_INDISPONIVEL", progress) from None
            except (ValueError, TypeError, KeyError):
                raise ClassificationPending("WENI_CLASSIFICACAO_INVALIDA", progress) from None
            if checkpoint:
                entries = checkpoint.save(index, entries)
        else:
            progress["reaproveitadas"] += 1
        conversations[urn] = entries
        progress["confirmadas"] += 1
    if checkpoint:
        for event in events.values():
            event["conversation_id"] = checkpoint.alias(event["conversation_id"])
    return list(events.values()), conversations, checkpoint, progress


def inputs(db, events):
    urns = sorted({event["contact_urn"] for event in events})
    contacts = db.execute(
        """SELECT * FROM farma.ds_fontes_contatos
                WHERE urn=ANY(%s)""",
        (urns,),
    ).fetchall()
    linked = {}
    for row in contacts:
        linked.setdefault(row["urn"], set()).add(row["contact_uuid"])
    for event in events:
        ids = linked.get(event["contact_urn"], set())
        event.update(
            link_status="unique" if len(ids) == 1 else "pendente",
            contact_uuid=next(iter(ids)) if len(ids) == 1 else "",
        )
    owners = sorted(
        {
            r["farmalider_cliente_id"]
            for r in contacts
            if r["farmalider_cliente_status"] == "CPF_CONFIRMADO"
        }
    )
    history = db.execute(
        "SELECT * FROM farma.ds_fontes_pedidos WHERE cliente_id=ANY(%s)", (owners,)
    ).fetchall()
    ids = [r["pedido_id"] for r in history]
    raw = db.execute(
        "SELECT * FROM farma.ds_fontes_emissoes WHERE id=ANY(%s)", (ids,)
    ).fetchall()
    orders = db.execute(
        "SELECT * FROM farma.ds_fontes_vinculos WHERE pedido_id=ANY(%s)", (ids,)
    ).fetchall()
    coverage = db.execute("SELECT * FROM farma.ds_fontes_cobertura").fetchall()
    return contacts, orders, history, raw, coverage


def commercial_period(first, last, observation, deadline, *, closed=False, checkpoint_dir=None):
    from meta_ads_attribution import audit_conversations

    media_first, media_last = first, last
    with snapshot() as (db, pointer):
        if closed:
            # O Analytics e o histórico de pedidos têm seu próprio corte. Uma
            # leitura de mídia de hoje jamais completa a janela de pedidos.
            last = min(
                last - timedelta(days=1),
                pointer["confirmado"].astimezone(BUSINESS_TIMEZONE).date()
                - timedelta(days=1),
            )
            first = last.replace(day=1)
        media = db.execute(
            """SELECT * FROM farma.ds_fontes_midia WHERE data BETWEEN %s AND %s
                              AND conta_id=%s""",
            (first.isoformat(), last.isoformat(), ACCOUNT),
        ).fetchall()
    context = {
        "revisao": str(pointer["revisao"]),
        "versao": pointer["versao"],
        "manifesto": pointer["recibo"]["manifest_hash"],
        "inicio": first.isoformat(),
        "fim": last.isoformat(),
    }
    if not media:
        empty = (
            media_first <= first <= last <= media_last
            and observation["linhas_observadas"] == 0
        )
        return context | {
            "situacao": "sem_veiculacao" if empty else "cobertura_incompleta",
            "investimento_brl": "0.00" if empty else None,
            "cac": None,
        }

    groups = {
        (r["conta_id"], r["moeda"], r["fuso"], r["politica_atribuicao"]) for r in media
    }
    if len(groups) != 1 or any(r["moeda"] != "BRL" for r in media):
        raise ProbePending("GRUPOS_DE_MIDIA_NAO_COMPARAVEIS")
    if len({(r["anuncio_id"], r["data"]) for r in media}) != len(media):
        raise ProbePending("GRAO_META_DIVERGENTE")
    media_ads = {r["anuncio_id"] for r in media}
    cutoff = pointer["confirmado"]
    with weni_source(deadline) as source:
        generation = context | {
            "corte": cutoff.isoformat(), "ambiente": os.environ["HUB_AMBIENTE"],
            "projeto": os.getenv("HUB_ATRIBUICAO_WENI_PROJETO"), "formato": 1,
        }
        events, conversations, checkpoint, progress = weni_inputs(
            source, first, last, cutoff, generation, checkpoint_dir
        )
    with snapshot() as (db, current):
        if current["recibo"] != pointer["recibo"]:
            raise ProbePending("READY_ALTERADA_DURANTE_A_LEITURA")
        contacts, orders, history, raw, coverage = inputs(db, events)
        group = groups.pop()
        packages = db.execute(
            """SELECT DISTINCT ON(ad) ad,evidencia FROM farma.ds_fontes_pacotes
            WHERE conta=%s AND moeda=%s AND fuso=%s AND politica=%s AND ad=ANY(%s)
              AND evidencia IS NOT NULL
            ORDER BY ad,evidencia->>'coletado_em' DESC NULLS LAST,dia DESC""",
            (*group, sorted(media_ads)),
        ).fetchall()
    evidence = defaultdict(list)
    cohort_stages = {}
    report = audit_conversations(
        {"BI_Meta_Resultados": media},
        events,
        contacts,
        orders,
        history,
        raw,
        coverage,
        conversations,
        None,
        first,
        last,
        cutoff,
        period_evidence=evidence,
        cohort_stages=cohort_stages,
        compare_media_by_ad=True,
    )
    commercial = aggregate(context, group, report, cutoff)

    # Fontes históricas v20 não publicavam IDs individuais no pacote. Comparamos o
    # multiconjunto, conservando multiplicidade, depois de deduplicar IDs no replay.
    def signature(ad, item):
        return (
            ad,
            item["abertura"],
            item["emissao"],
            Decimal(item["receita"]),
            item["vinculo"],
        )

    observed = Counter(
        signature(ad, item)
        for ad, items in evidence.items()
        if ad in media_ads
        for item in items
        if context["inicio"] <= item["emissao"] <= context["fim"]
    )
    released = Counter(
        signature(row["ad"], item)
        for row in packages
        for item in row["evidencia"]["pedidos"]
        if all(
            context["inicio"] <= item[k] <= context["fim"]
            for k in ("emissao", "abertura")
        )
    )
    commercial["conferencia_pedidos"] = compare_signatures(released, observed, cohort_stages)
    commercial["pacotes_conciliados"] = (
        bool(packages)
        and observed == released
        and all(
            row["evidencia"]["inicio"] <= context["inicio"]
            and row["evidencia"]["fim"] >= context["fim"]
            for row in packages
        )
        and len(packages) == len(media_ads)
    )
    overlapping = [
        p
        for p in packages
        if p["evidencia"]["inicio"] <= context["fim"]
        and p["evidencia"]["fim"] >= context["inicio"]
    ]
    commercial["apuracao_integral"] = (
        report["status"] == "conferida"
        and context["fim"] < cutoff.astimezone(BUSINESS_TIMEZONE).date().isoformat()
        and (not overlapping or commercial["pacotes_conciliados"])
    )
    if not commercial["pacotes_conciliados"] and not commercial["apuracao_integral"]:
        commercial.update(
            situacao="cobertura_incompleta",
            situacao_cac="historico_incompleto",
            novos_clientes=None,
            cac=None,
        )
    if (
        commercial["novos_clientes"] == 0
        and not commercial["apuracao_integral"]
        and not all(row["evidencia"].get("cobertura") == "conferida" for row in packages)
    ):
        commercial.update(novos_clientes=None, situacao_cac="historico_incompleto")
    commercial["classificacoes_weni"] = progress
    if checkpoint:
        checkpoint.finish()
    return commercial


def compare_signatures(released, observed, cohort_stages):
    """Os pacotes v20 preservam anúncio, datas, receita e vínculo, sem ID do pedido."""
    def without_link(signatures):
        result = Counter()
        for signature, count in signatures.items():
            result[signature[:-1]] += count
        return result

    missing = released - observed
    extra = observed - released
    missing_orders = without_link(missing)
    extra_orders = without_link(extra)
    link_changes = missing_orders & extra_orders
    missing_orders -= link_changes
    extra_orders -= link_changes

    def totals(rows):
        cents = sum((key[-1] * 100 * count for key, count in rows.items()), Decimal(0))
        return {"quantidade": rows.total(), "receita_centavos": int(cents)}

    def by_link(rows):
        result = {}
        for (*_, value, link), count in rows.items():
            label = link if link in {"direto", "posterior", "sem_vinculo_conversa"} else "outro"
            bucket = result.setdefault(label, {"quantidade": 0, "receita_centavos": 0})
            bucket["quantidade"] += count
            bucket["receita_centavos"] += int(value * 100) * count
        return result

    stages = Counter()
    for (ad, opening, _, _), count in missing_orders.items():
        seen = cohort_stages.get((ad, opening), set())
        stage = next((s for s in ("pedido_elegivel", "identidade", "classificacao", "ctwa")
                      if s in seen), "sem_ctwa_no_dia")
        stages[stage] += count
    return {
        "por_vinculo": {"ready": by_link(released), "replay": by_link(observed)},
        "somente_ready": totals(missing_orders),
        "somente_replay": totals(extra_orders),
        "somente_vinculo_divergente": totals(link_changes),
        "etapa_observada_na_coorte_das_ausencias": dict(stages),
    }


def aggregate(context, group, report, cutoff):
    closed = context["fim"] < cutoff.astimezone(BUSINESS_TIMEZONE).date().isoformat()
    spend = report["investimento_brl"]
    orders = report["pedidos_atribuidos_no_periodo"]
    customers = report["novos_clientes_historicos_comprovados"]
    # A prova histórica dos compradores observados e a cobertura total de conversas são independentes.
    proven = (
        closed and orders is not None and customers is not None and spend is not None
    )
    if not orders and report["status"] != "conferida":
        proven = False
    return context | {
        "grupo": list(group),
        "compradores_por_evidencia_historica": report["compradores_por_evidencia_historica"],
        "situacao": "conferida"
        if proven and report["status"] == "conferida"
        else "cobertura_incompleta",
        "investimento_brl": spend,
        "conversas": report["conversas_meta_informadas"],
        "pedidos": orders,
        "receita": report["receita_atribuida_anuncios_com_investimento"]
        if orders is not None
        else None,
        "cpa": report["cpa_sobre_pedidos_comprovados"],
        "roas": report["roas_sobre_receita_comprovada"],
        "novos_clientes": customers if proven else None,
        "cac": report["cac_novos_clientes_historicos"] if proven else None,
        "situacao_cac": (
            "historico_incompleto"
            if not proven
            else "sem_novos_clientes"
            if customers == 0
            else "calculado"
        ),
    }
