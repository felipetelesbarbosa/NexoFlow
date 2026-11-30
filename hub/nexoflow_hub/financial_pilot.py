"""Publica o histórico de um recorte do Analytics em um banco vazio de ensaio FARMA."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import psycopg

from ds_backend.contract import SCHEMA_HASH, StorageError, digest, normalize
from integrations.datastudio.store import Store
from order_history import HistoryQuery
from order_history_sheets import iter_tables
from order_history_store import HistoryStore
from pedido_utils import BUSINESS_TIMEZONE
from publication_receipt import ready_receipt_matches

MARKER = "nexoflow:piloto-financeiro:farma:hml"
SOURCE_VOLUME = Path("/var/lib/nexoflow-fontes-farma")


class PilotStore(Store):
    def __init__(self, dsn):
        super().__init__(dsn, "homologacao", "FARMA", require_dedicated_role=True)

    @contextmanager
    def connect(self, *, readonly=False):
        with super().connect(readonly=readonly) as conn:
            row = conn.execute(
                """SELECT shobj_description(oid, 'pg_database') AS marker
                   FROM pg_database WHERE datname=current_database()"""
            ).fetchone()
            if not isinstance(row, dict) or row.get("marker") != MARKER:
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


def publish_snapshot(query, path, store):
    # Uma mesma janela tem a mesma revisão, inclusive após queda do processo.
    uid = uuid5(NAMESPACE_URL, MARKER + "/" + query.key)
    revision = str(uid)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        history = HistoryStore(db, "FARMA")
        db.execute("BEGIN")
        check_window(db, history, query)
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
            hashes[bid] = digest(
                dict(revision=revision, table=name, rows=rows, remove=[])
            )
        manifest = dict(schema_hash=SCHEMA_HASH, batches=hashes, complete_sources=True)
        signature = digest(manifest)
        with store.connect() as guard:
            lock = guard.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS acquired",
                (MARKER,),
            ).fetchone()
            if not lock or not lock["acquired"]:
                raise StorageError("DS_PUBLICACAO_PILOTO_EM_ANDAMENTO")
            info = store.info()
            if info["version"] != 0:
                # Preserva qualquer publicação de origem diferente, inclusive a v20.
                status = store.inspect(revision)
                if status["base"] != 0 or status["version"] != info["version"]:
                    raise StorageError("DS_BASE_PILOTO_DIVERGENTE")
                result = status["receipt"]
            else:
                evidence = dict(
                    scope="HISTORICO_PILOTO_FARMA", window=query.key, plan=signature
                )
                status = store.begin(revision, "teste", evidence, expected_base=0)
                if status.get("state") != "WRITING" or status.get("base") != 0:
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
                result = store.finish(revision, manifest, complete=True)
            if not ready_receipt_matches(
                result, revision=revision, manifest_hash=signature
            ):
                raise StorageError("DS_RECIBO_DIVERGENTE")
            audit = store.audit()
            if audit["version"] != result["version"] or audit["segment"] != "FARMA":
                raise StorageError("DS_CONFERENCIA_DIVERGENTE")
            totals = [row for row in audit["periods"] if row["recorte"] == "TOTAL"]
            keys = (
                "pedidos",
                "validos",
                "cancelados",
                "produtos_centavos",
                "frete_centavos",
                "faturamento_centavos",
            )
            observed = (
                tuple(Decimal(str(totals[0][k])) for k in keys)
                if totals
                else (0,) * len(keys)
            )
            if len(totals) > 1 or observed != expected:
                raise StorageError("DS_CONFERENCIA_FINANCEIRA_DIVERGENTE")
    return {
        "ambiente": "homologacao",
        "escopo": "histórico financeiro do recorte em banco isolado",
        "inicio": query.start,
        "fim": query.end,
        "recibo": result,
        "lotes": len(hashes),
        "totais_do_recorte": dict(zip(keys, expected, strict=True)),
        "conferencia": audit["periods"],
        "conferido_em_belem": datetime.now(BUSINESS_TIMEZONE).isoformat(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inicio", required=True)
    parser.add_argument("--fim", required=True)
    args = parser.parse_args()
    if (
        os.environ.get("HUB_AMBIENTE") != "homologacao"
        or os.environ.get("HUB_ESCRITA_REAL") != "false"
        or os.environ.get("NEXOFLOW_PERFIL") != "FARMA"
    ):
        parser.exit(1, "ESCOPO_FARMA_HML_OBRIGATORIO\n")
    if not re.fullmatch(r"[0-9a-f]{40}", os.environ.get("NEXOFLOW_SOURCE_SHA", "")):
        parser.exit(1, "SHA_DA_IMAGEM_PILOTO_OBRIGATORIO\n")
    try:
        query = HistoryQuery("FARMA", args.inicio, args.fim)
        path = SOURCE_VOLUME / f"analytics-{query.key}.sqlite3"
        dsn = Path("/run/secrets/financeiro_piloto_dsn").read_text().strip()
        report = publish_snapshot(query, path, PilotStore(dsn))
    except StorageError as exc:
        parser.exit(1, str(exc) + "\n")
    except (ValueError, OSError, sqlite3.Error, psycopg.Error, KeyError):
        parser.exit(1, "FONTE_OU_DESTINO_NAO_CONFIRMADO\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
