"""Publica recortes de histórico do Analytics em instâncias exclusivas de ensaio FARMA."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import psycopg

from ds_backend.contract import SCHEMA_HASH, StorageError, digest, normalize
from integrations.datastudio.store import Store
from order_history import HistoryQuery, preserve_item_positions
from order_history_sheets import iter_tables
from order_history_store import HistoryStore
from pedido_utils import BUSINESS_TIMEZONE, business_order_datetime
from publication_receipt import ready_receipt_matches

MARKER = "nexoflow:piloto-financeiro:farma:hml"
SERIES_MARKER = "nexoflow:piloto-financeiro:janelas:farma:hml"
HYBRID_MARKER = "nexoflow:piloto-financeiro:hibrido:farma:hml"
SOURCE_VOLUME = Path("/var/lib/nexoflow-fontes-farma")


class PilotStore(Store):
    def __init__(self, dsn, *, series=False, hybrid=False):
        self.marker = HYBRID_MARKER if hybrid else SERIES_MARKER if series else MARKER
        super().__init__(dsn, "homologacao", "FARMA", require_dedicated_role=True)

    @contextmanager
    def connect(self, *, readonly=False):
        with super().connect(readonly=readonly) as conn:
            row = conn.execute(
                """SELECT shobj_description(oid, 'pg_database') AS marker
                   FROM pg_database WHERE datname=current_database()"""
            ).fetchone()
            if not isinstance(row, dict) or row.get("marker") != self.marker:
                raise StorageError("DS_INSTANCIA_PILOTO_OBRIGATORIA")
            yield conn


def batches(history):
    buffers = {}
    for table, row in iter_tables(history):
        buffer = buffers.setdefault(table, [])
        buffer.append(row)
        if len(buffer) == 500:
            yield table, normalize(table, buffer, "FARMA")
            buffers[table] = []
    for table, buffer in buffers.items():
        if buffer:
            yield table, normalize(table, buffer, "FARMA")


def check_window(db, history, query):
    state = history.state(query)
    if (
        query.segment != "FARMA"
        or state["status"] != "extraida"
        or state["total"] != state["received"]
        or db.execute("SELECT count(*) FROM history_windows").fetchone()[0] != 1
    ):
        raise StorageError("DS_JANELA_INCOMPLETA")
    # Uma paginação reiniciada pode deixar pedidos da tentativa anterior fora
    # de history_seen. iter_tables agrega a tabela inteira, portanto exija igualdade.
    extra = db.execute(
        """SELECT 1 FROM history_orders o WHERE segment!='FARMA' OR NOT EXISTS
           (SELECT 1 FROM history_seen s WHERE s.window_key=? AND s.id=o.id) LIMIT 1""",
        (query.key,),
    ).fetchone()
    missing = db.execute(
        """SELECT 1 FROM history_seen s WHERE window_key=? AND NOT EXISTS
           (SELECT 1 FROM history_orders o WHERE o.segment='FARMA' AND o.id=s.id) LIMIT 1""",
        (query.key,),
    ).fetchone()
    if extra or missing:
        raise StorageError("DS_MEMBROS_DA_JANELA_DIVERGENTES")
    if (
        db.execute("SELECT 1 FROM history_issues LIMIT 1").fetchone()
        or db.execute(
            """SELECT 1 FROM history_orders WHERE
           coalesce(json_extract(record,'$.state'),'') NOT IN ('valido','cancelado') LIMIT 1"""
        ).fetchone()
    ):
        raise StorageError("DS_JANELA_FINANCEIRA_PENDENTE")


@contextmanager
def source_snapshot(query, path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        history = HistoryStore(db, "FARMA")
        db.execute("BEGIN")
        check_window(db, history, query)
        yield db, history


def publish_snapshot(query, path, store):
    with source_snapshot(query, path) as (_, history):
        return publish(history, [query], store, None)


def publish_series(snapshots, store):
    """Une snapshots completos em SQLite temporário e exige acordo na sobreposição."""
    if not snapshots or len({q.key for q, _ in snapshots}) != len(snapshots):
        raise StorageError("DS_SELECAO_DE_JANELAS_INVALIDA")
    snapshots = sorted(
        snapshots, key=lambda pair: (pair[0].start, pair[0].end, pair[0].key)
    )
    sources = {}
    # Um nome vazio cria um SQLite temporário privado, removido ao fechar.
    with closing(sqlite3.connect("")) as merged:
        history = HistoryStore(merged, "FARMA")
        merged.execute("CREATE TABLE dias(id TEXT PRIMARY KEY, dia TEXT NOT NULL)")
        merged.execute("CREATE INDEX dias_emissao ON dias(dia)")
        for query, path in snapshots:
            if len(query.start) != 10 or len(query.end) != 10:
                raise StorageError("DS_SERIE_EXIGE_DATAS_CIVIS")
            with source_snapshot(query, path) as (source, _):
                window = source.execute(
                    "SELECT * FROM history_windows WHERE key=?", (query.key,)
                ).fetchone()
                if window is None or window[1:5] != (
                    query.segment,
                    query.start,
                    query.end,
                    query.limit,
                ):
                    raise StorageError("DS_JANELA_INCOMPLETA")
                merged.execute(
                    "INSERT INTO history_windows VALUES(?,?,?,?,?,?,?,?,?,?,?)", window
                )
                fingerprint = hashlib.sha256(digest(window).encode("ascii"))
                for row in source.execute(
                    """SELECT o.segment,o.id,o.owner,o.record,o.first_seen,o.updated,s.page
                       FROM history_orders o JOIN history_seen s ON s.id=o.id
                       WHERE s.window_key=? ORDER BY o.id""",
                    (query.key,),
                ):
                    segment, oid, owner, raw, first_seen, updated, page = row
                    record = json.loads(raw)
                    day = business_order_datetime(record["date"])
                    if (
                        not day
                        or not query.contains(day)
                        or (segment, oid, owner)
                        != (record["segment"], record["id"], record["owner"])
                    ):
                        raise StorageError("DS_MEMBROS_DA_JANELA_DIVERGENTES")
                    stamp = digest(record)
                    fingerprint.update(stamp.encode("ascii"))
                    old = merged.execute(
                        "SELECT record FROM history_orders WHERE segment=? AND id=?",
                        (segment, oid),
                    ).fetchone()
                    if old is not None:
                        previous = json.loads(old[0])
                        if previous != preserve_item_positions(previous, record):
                            raise StorageError("DS_PEDIDO_DIVERGENTE_ENTRE_JANELAS")
                    else:
                        merged.execute(
                            "INSERT INTO history_orders VALUES(?,?,?,?,?,?)",
                            (segment, oid, owner, raw, first_seen, updated),
                        )
                        merged.execute(
                            "INSERT INTO dias VALUES(?,?)",
                            (oid, day.date().isoformat()),
                        )
                    merged.execute(
                        "INSERT INTO history_seen VALUES(?,?,?)", (query.key, oid, page)
                    )
                sources[query.key] = fingerprint.hexdigest()
        # O total de cada origem pode fechar mesmo se um pedido existir em
        # apenas uma das duas listas que cobrem seu dia de emissão.
        mismatch = merged.execute(
            """SELECT 1 FROM history_windows w JOIN dias d ON d.dia BETWEEN w.start AND w.end
               WHERE NOT EXISTS (SELECT 1 FROM history_seen s WHERE s.window_key=w.key AND s.id=d.id)
               LIMIT 1"""
        ).fetchone()
        if mismatch:
            raise StorageError("DS_POPULACAO_DIVERGENTE_NA_SOBREPOSICAO")
        return publish(history, [q for q, _ in snapshots], store, sources)


def confirmed_receipt(store, guard, base, revision, evidence, sources):
    if not base:
        return None
    if sources is None:
        status = store.inspect(revision)
        if status["base"] != 0 or status["version"] != base:
            raise StorageError("DS_BASE_PILOTO_DIVERGENTE")
        return status["receipt"]
    active = guard.execute(
        """SELECT e.id,e.evidencia,e.recibo FROM controle.nf_publicacoes p
           JOIN controle.nf_execucoes e ON e.id=p.execucao AND e.segmento=p.segmento
           WHERE p.segmento='FARMA' AND e.estado='READY' AND e.versao=p.versao AND p.versao=%s""",
        (base,),
    ).fetchone()
    if not active or active["evidencia"].get("scope") != evidence["scope"]:
        raise StorageError("DS_BASE_PILOTO_DIVERGENTE")
    previous = active["evidencia"].get("janelas")
    if not isinstance(previous, dict) or not previous:
        raise StorageError("DS_BASE_PILOTO_DIVERGENTE")
    base_plan = active["evidencia"].get("plan")
    if not isinstance(base_plan, str) or not ready_receipt_matches(
        active["recibo"],
        revision=str(active["id"]),
        manifest_hash=base_plan,
        version=base,
    ):
        raise StorageError("DS_RECIBO_BASE_DIVERGENTE")
    if str(active["id"]) == revision:
        if active["evidencia"] != evidence:
            raise StorageError("DS_FONTE_CONFIRMADA_DIVERGENTE")
        return active["recibo"]
    if not previous.keys() < sources.keys() or any(
        sources[k] != v for k, v in previous.items()
    ):
        raise StorageError("DS_EXTENSAO_DE_JANELAS_DIVERGENTE")
    # Toda chave anterior continua presente e com o mesmo conteúdo. As cinco
    # projeções só ganham linhas ou atualizam os agregados com a união.
    return None


def uncovered_dates(queries):
    end = date.fromisoformat(queries[0].end)
    gaps = []
    for query in queries[1:]:
        start = date.fromisoformat(query.start)
        if (start - end).days > 1:
            gaps.append(
                [
                    (end + timedelta(days=1)).isoformat(),
                    (start - timedelta(days=1)).isoformat(),
                ]
            )
        end = max(end, date.fromisoformat(query.end))
    return gaps


def publish_hybrid(path, store):
    """Fecha somente o histórico oficial completo do serviço híbrido."""
    if store.marker != HYBRID_MARKER:
        raise StorageError("DS_INSTANCIA_PILOTO_OBRIGATORIA")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        history = HistoryStore(db, "FARMA")
        db.execute("BEGIN")
        queries = [
            HistoryQuery("FARMA", first, last)
            for first, last in db.execute(
                "SELECT start,end FROM history_windows ORDER BY start,end"
            )
        ]
        sources = {
            key: digest(json.loads(report))
            for key, report in db.execute(
                "SELECT janela,resumo FROM historico_confirmado"
            )
        }
        pending = db.execute(
            """SELECT 1 FROM recibos r JOIN (
               SELECT max(rowid) AS ultima FROM recibos WHERE etapa='historico'
               GROUP BY json_extract(resumo,'$.inicio'),json_extract(resumo,'$.fim')
               ) x ON x.ultima=r.rowid
               WHERE NOT json_extract(r.resumo,'$.paginacao_completa') LIMIT 1"""
        ).fetchone()
        if (
            not queries
            or not sources
            or uncovered_dates(queries)
            or pending
            or db.execute("SELECT 1 FROM history_issues LIMIT 1").fetchone()
        ):
            raise StorageError("DS_HISTORICO_HIBRIDO_INCOMPLETO")
        return publish(history, queries, store, sources, hybrid=True)


def verify_financial_totals(conn, expected):
    row = conn.execute(
        """SELECT count(*) AS pedidos,
           count(*) FILTER (WHERE estado='valido') AS validos,
           count(*) FILTER (WHERE estado='cancelado') AS cancelados,
           coalesce(sum(produtos*100) FILTER (WHERE estado='valido'),0) AS produtos,
           coalesce(sum(frete*100) FILTER (WHERE estado='valido'),0) AS frete,
           coalesce(sum(faturamento*100) FILTER (WHERE estado='valido'),0) AS faturamento
           FROM farma.ds_historico_pedidos WHERE vigente='Sim'"""
    ).fetchone()
    if row is None or tuple(row.values()) != expected:
        raise StorageError("DS_CONFERENCIA_FINANCEIRA_DIVERGENTE")


def publish(history, queries, store, sources, *, hybrid=False):
    series = sources is not None
    marker = HYBRID_MARKER if hybrid else SERIES_MARKER if series else MARKER
    if store.marker != marker:
        raise StorageError("DS_INSTANCIA_PILOTO_OBRIGATORIA")
    if series:
        # A revisão independe da ordem dos argumentos e de relógios de reexecução.
        assert sources is not None
        key = digest(sorted(sources))
        scope = (
            "HISTORICO_HIBRIDO_FARMA"
            if store.marker == HYBRID_MARKER
            else "HISTORICO_PILOTO_JANELAS_FARMA"
        )
        evidence = dict(scope=scope, janelas=sources)
    else:
        key = queries[0].key
        evidence = dict(scope="HISTORICO_PILOTO_FARMA", window=key)
    uid = uuid5(NAMESPACE_URL, store.marker + "/" + key)
    revision = str(uid)
    db = history.db
    expected = db.execute(
        """WITH fatos AS (SELECT record,json_extract(record,'$.state') AS estado FROM history_orders)
           SELECT count(*), count(*) FILTER (WHERE estado='valido'),
           count(*) FILTER (WHERE estado='cancelado'),
           coalesce(sum(json_extract(record,'$.products_cents')) FILTER (WHERE estado='valido'),0),
           coalesce(sum(json_extract(record,'$.freight_cents')) FILTER (WHERE estado='valido'),0),
           coalesce(sum(json_extract(record,'$.revenue_cents')) FILTER (WHERE estado='valido'),0) FROM fatos"""
    ).fetchone()
    # As duas passagens leem o mesmo snapshot SQLite, inclusive em modo WAL.
    hashes = {}
    for n, (name, rows) in enumerate(batches(history)):
        bid = str(uuid5(uid, str(n)))
        hashes[bid] = digest(dict(revision=revision, table=name, rows=rows, remove=[]))
    manifest = dict(schema_hash=SCHEMA_HASH, batches=hashes, complete_sources=True)
    signature = digest(manifest)
    with store.connect() as guard:
        lock = guard.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS acquired",
            (store.marker,),
        ).fetchone()
        if not lock or not lock["acquired"]:
            raise StorageError("DS_PUBLICACAO_PILOTO_EM_ANDAMENTO")
        info = store.info()
        base = info["version"]
        evidence["plan"] = signature
        result = confirmed_receipt(store, guard, base, revision, evidence, sources)
        if result is None:
            status = store.begin(revision, "teste", evidence, expected_base=base)
            if status.get("state") != "WRITING" or status.get("base") != base:
                raise StorageError("DS_BASE_PILOTO_DIVERGENTE")
            if status["sealed_manifest"] is None:
                for n, (name, rows) in enumerate(batches(history)):
                    bid = str(uuid5(uid, str(n)))
                    batch = store.batch(revision, bid, name, rows)
                    if (
                        batch.get("id") != bid
                        or batch.get("revision") != revision
                        or batch.get("state") != "CONFIRMADO"
                        or batch.get("hash") != hashes[bid]
                    ):
                        raise StorageError("DS_RECIBO_DIVERGENTE")
                store.seal(revision, manifest)
            elif status["sealed_manifest"] != manifest:
                raise StorageError("DS_PLANO_SELADO_DIVERGENTE")
            result = store.finish(
                revision,
                manifest,
                complete=True,
                verify_candidate=lambda conn: verify_financial_totals(conn, expected),
            )
        if not isinstance(result, dict) or not ready_receipt_matches(
            result, revision=revision, manifest_hash=signature
        ):
            raise StorageError("DS_RECIBO_DIVERGENTE")
        # A conferência dentro do fechamento protege o ponteiro READY. A
        # repetição também valida os totais da revisão que recuperou.
        with store.connect(readonly=True) as conn:
            if store.active(conn) != result["version"]:
                raise StorageError("DS_CONFERENCIA_DIVERGENTE")
            verify_financial_totals(conn, expected)
        audit = store.audit()
        if audit["version"] != result["version"] or audit["segment"] != "FARMA":
            raise StorageError("DS_CONFERENCIA_DIVERGENTE")
    keys = (
        "pedidos",
        "validos",
        "cancelados",
        "produtos_centavos",
        "frete_centavos",
        "faturamento_centavos",
    )
    return {
        "ambiente": "homologacao",
        "escopo": "histórico financeiro do recorte em banco isolado",
        "inicio": min(query.start for query in queries),
        "fim": max(query.end for query in queries),
        "recortes": [[query.start, query.end] for query in queries],
        "intervalos_sem_cobertura": uncovered_dates(queries) if series else [],
        "recibo": result,
        "lotes": len(hashes),
        "totais_do_recorte": dict(zip(keys, expected, strict=True)),
        "conferencia": audit["periods"],
        "conferido_em_belem": datetime.now(BUSINESS_TIMEZONE).isoformat(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inicio")
    parser.add_argument("--fim")
    parser.add_argument("--janela", action="append", nargs=2, metavar=("INICIO", "FIM"))
    parser.add_argument("--hibrido", action="store_true")
    args = parser.parse_args()
    if (
        args.hibrido
        and (args.janela or args.inicio or args.fim)
        or not args.hibrido
        and (
            (bool(args.janela) == bool(args.inicio and args.fim))
            or bool(args.inicio) != bool(args.fim)
            or args.janela
            and (args.inicio or args.fim)
        )
    ):
        parser.error("Use --hibrido, --inicio e --fim juntos, ou --janela INICIO FIM.")
    if (
        os.environ.get("HUB_AMBIENTE") != "homologacao"
        or os.environ.get("HUB_ESCRITA_REAL") != "false"
        or os.environ.get("NEXOFLOW_PERFIL") != "FARMA"
    ):
        parser.exit(1, "ESCOPO_FARMA_HML_OBRIGATORIO\n")
    if not re.fullmatch(r"[0-9a-f]{40}", os.environ.get("NEXOFLOW_SOURCE_SHA", "")):
        parser.exit(1, "SHA_DA_IMAGEM_PILOTO_OBRIGATORIO\n")
    try:
        dsn = Path("/run/secrets/financeiro_piloto_dsn").read_text().strip()
        if args.hibrido:
            report = publish_hybrid(
                Path("/var/lib/nexoflow-hibrido/conciliacao.sqlite3"),
                PilotStore(dsn, hybrid=True),
            )
        elif args.janela:
            queries = [
                HistoryQuery("FARMA", first, last) for first, last in args.janela
            ]
            snapshots = [
                (q, SOURCE_VOLUME / f"analytics-{q.key}.sqlite3") for q in queries
            ]
            report = publish_series(snapshots, PilotStore(dsn, series=True))
        else:
            query = HistoryQuery("FARMA", args.inicio, args.fim)
            path = SOURCE_VOLUME / f"analytics-{query.key}.sqlite3"
            report = publish_snapshot(query, path, PilotStore(dsn))
    except StorageError as exc:
        parser.exit(1, str(exc) + "\n")
    except (ValueError, OSError, sqlite3.Error, psycopg.Error, KeyError):
        parser.exit(1, "FONTE_OU_DESTINO_NAO_CONFIRMADO\n")
    if args.hibrido:
        from .cloud_source_checks import receipt

        result = report["recibo"]
        aggregate = {
            field: result[field]
            for field in ("revision", "version", "manifest_hash", "state", "source_sha")
        }
        receipt(aggregate, Path("/var/lib/nexoflow-hibrido-resumo/publicacao.json"))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
