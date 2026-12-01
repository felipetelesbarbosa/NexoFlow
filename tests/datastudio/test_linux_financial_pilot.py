"""Publicador Linux com as rotinas oficiais e um PostgreSQL descartável."""

import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ds_backend.contract import StorageError
from hub.nexoflow_hub.financial_pilot import MARKER, PilotStore, publish_snapshot
from hub.nexoflow_hub.history import SyntheticHistorySource
from integrations.datastudio.admin import grants
from order_history import HistoryQuery
from order_history_store import HistoryStore, collect
from tests.datastudio.test_ds_database import DSN, store  # noqa: F401

QUERY = HistoryQuery("FARMA", "2026-11-27", "2026-11-27", 2)


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / "analytics.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        collect(
            SyntheticHistorySource(3),
            HistoryStore(db, "FARMA"),
            QUERY,
            now=QUERY.end_at,
        )
    return path


@pytest.mark.parametrize(
    "damage,reason",
    [
        ("UPDATE history_windows SET status='incompleta'", "JANELA_INCOMPLETA"),
        ("DELETE FROM history_orders WHERE id='1'", "MEMBROS_DA_JANELA"),
        (
            "INSERT INTO history_issues VALUES('FARMA','2','EMISSAO_INVALIDA')",
            "JANELA_FINANCEIRA_PENDENTE",
        ),
    ],
)
def test_partial_snapshot_cannot_open_a_revision(snapshot, damage, reason):
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute(damage)
    with pytest.raises(StorageError, match=reason):
        publish_snapshot(QUERY, snapshot, None)


@pytest.fixture
def pilot(store):  # noqa: F811
    # O fixture store só opera na instância descartável indicada pela suíte.
    with store.connect() as conn:
        grants(conn, "FARMA")
        conn.execute(
            sql.SQL("COMMENT ON DATABASE nexoflow_datastudio_homologacao IS {}").format(
                sql.Literal(MARKER)
            )
        )
    try:
        yield PilotStore(
            make_conninfo(store.dsn, options="-c role=nf_ds_farma_publish")
        )
    finally:
        with store.connect() as conn:
            conn.execute("COMMENT ON DATABASE nexoflow_datastudio_homologacao IS NULL")


@pytest.mark.skipif(not DSN, reason="PostgreSQL descartável obrigatório")
@pytest.mark.parametrize("count", [0, 2])
def test_zero_sales_distinguishes_no_orders_from_cancellations(pilot, tmp_path, count):
    class Cancellations(SyntheticHistorySource):
        def get_pedidos_history(self, query, page):
            result = super().get_pedidos_history(query, page)
            for order in result["pedidos"]:
                order["itens"] = []
            return result

    path = tmp_path / "sem-venda.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        collect(
            Cancellations(count), HistoryStore(db, "FARMA"), QUERY, now=QUERY.end_at
        )
    result = publish_snapshot(QUERY, path, pilot)
    assert result["totais_do_recorte"] == dict(
        pedidos=count,
        validos=0,
        cancelados=count,
        produtos_centavos=0,
        frete_centavos=0,
        faturamento_centavos=0,
    )


@pytest.mark.skipif(not DSN, reason="PostgreSQL descartável obrigatório")
def test_publisher_role_real_postgres_replay(snapshot, store, pilot, monkeypatch):  # noqa: F811
    with pilot.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (MARKER,))
        with pytest.raises(StorageError, match="EM_ANDAMENTO"):
            publish_snapshot(QUERY, snapshot, pilot)

    for method in ("batch", "seal", "finish"):
        with monkeypatch.context() as scoped:
            original = getattr(pilot, method)

            def lose_response(*args, _original=original, **kwargs):
                _original(*args, **kwargs)
                raise TimeoutError

            scoped.setattr(pilot, method, lose_response)
            with pytest.raises(TimeoutError):
                publish_snapshot(QUERY, snapshot, pilot)
    first = publish_snapshot(QUERY, snapshot, pilot)
    again = publish_snapshot(QUERY, snapshot, pilot)
    assert first["recibo"] == again["recibo"]
    assert first["recibo"]["state"] == "READY" and first["recibo"]["version"] > 0
    assert first["lotes"] == 5
    totals = next(r for r in first["conferencia"] if r["recorte"] == "TOTAL")
    assert totals["validos"] == 3
    assert Decimal(totals["faturamento_centavos"]) == 24000
    # Um recorte alterado não pode passar pelo recibo da fonte anterior.
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute(
            "UPDATE history_orders SET record=json_set(record,'$.items[0].name','Alterado') WHERE id='1'"
        )
    with pytest.raises(StorageError, match="RECIBO_DIVERGENTE"):
        publish_snapshot(QUERY, snapshot, pilot)
    other = HistoryQuery("FARMA", "2026-11-28", "2026-11-28", 2)
    empty = snapshot.with_name("sem-vendas.sqlite3")
    with closing(sqlite3.connect(empty)) as db:
        collect(
            SyntheticHistorySource(0),
            HistoryStore(db, "FARMA"),
            other,
            now=other.end_at,
        )
    with pytest.raises(StorageError, match="REVISAO_AUSENTE"):
        publish_snapshot(other, empty, pilot)
    with store.connect() as conn:
        assert (
            conn.execute("SELECT count(*) AS n FROM controle.nf_lotes").fetchone()["n"]
            == 5
        )
        assert (
            conn.execute("SELECT count(*) AS n FROM controle.nf_execucoes").fetchone()[
                "n"
            ]
            == 1
        )
        conn.execute("COMMENT ON DATABASE nexoflow_datastudio_homologacao IS NULL")
    with pytest.raises(StorageError, match="INSTANCIA_PILOTO_OBRIGATORIA"):
        publish_snapshot(QUERY, snapshot, pilot)


@pytest.fixture
def windows(tmp_path):
    def snapshot(first, last, orders):
        query = HistoryQuery("FARMA", first, last)

        class Source(SyntheticHistorySource):
            def get_pedidos_history(self, query, page):
                raw = super().get_pedidos_history(query, page)
                for row, (oid, day) in zip(raw["pedidos"], orders, strict=True):
                    row["capa"].update(id=oid, emissao=day + "T13:00:00-03:00", frete=3)
                    row["itens"][0].update(id=f"item-{oid}", codPedido=oid)
                    if oid == 112:
                        item = row["itens"][0]
                        item.update(valor=40, total=40)
                        row["itens"].append(dict(item, id=f"outro-{oid}"))
                        if query.start == "2026-11-27":
                            row["itens"].reverse()
                return raw

        path = tmp_path / f"{query.key}.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            collect(
                Source(len(orders)), HistoryStore(db, "FARMA"), query, now=query.end_at
            )
        return query, path

    return snapshot


@pytest.mark.skipif(not DSN, reason="PostgreSQL descartável obrigatório")
def test_series_replays_and_extends_ready_under_overlap(
    pilot,
    store,  # noqa: F811
    windows,
    monkeypatch,
):
    from hub.nexoflow_hub.financial_pilot import SERIES_MARKER, publish_series

    first = windows(
        "2026-11-26", "2026-11-27", [(111, "2026-11-26"), (112, "2026-11-27")]
    )
    second = windows(
        "2026-11-27", "2026-11-28", [(112, "2026-11-27"), (113, "2026-11-28")]
    )
    series = PilotStore(pilot.dsn, series=True)
    with pytest.raises(StorageError, match="INSTANCIA_PILOTO_OBRIGATORIA"):
        publish_series([first, second], series)
    with store.connect() as db:
        db.execute(
            sql.SQL("COMMENT ON DATABASE nexoflow_datastudio_homologacao IS {}").format(
                sql.Literal(SERIES_MARKER)
            )
        )
    initial = publish_series([first], series)
    assert initial["totais_do_recorte"]["faturamento_centavos"] == 16600
    with monkeypatch.context() as m:
        write = series.batch

        def lost(*args):
            write(*args)
            raise TimeoutError

        m.setattr(series, "batch", lost)
        with pytest.raises(TimeoutError):
            publish_series([first, second], series)
    assert series.info()["version"] == initial["recibo"]["version"]
    with monkeypatch.context() as m:
        finish = series.finish

        def lost_final(*args, **kwargs):
            finish(*args, **kwargs)
            raise TimeoutError

        m.setattr(series, "finish", lost_final)
        with pytest.raises(TimeoutError):
            publish_series([first, second], series)
    combined = publish_series([second, first], series)
    assert combined["recibo"]["version"] > initial["recibo"]["version"]
    assert combined["totais_do_recorte"] == dict(
        pedidos=3,
        validos=3,
        cancelados=0,
        produtos_centavos=24000,
        frete_centavos=900,
        faturamento_centavos=24900,
    )
    ltv = series.rows("BI_LTV_Clientes")["rows"]
    assert len(ltv) == 1 and int(ltv[0]["pedidos"]) == 3
    assert Decimal(ltv[0]["ltv_observado"]) == 249
    assert len(series.rows("BI_Cobertura_Historica")["rows"]) == 2
    assert publish_series([first, second], series)["recibo"] == combined["recibo"]
    with pytest.raises(StorageError, match="EXTENSAO_DE_JANELAS_DIVERGENTE"):
        publish_series([first], series)
    with closing(sqlite3.connect(first[1])) as db, db:
        db.execute(
            "UPDATE history_orders SET record=json_set(record,'$.owner','42'),owner='42' WHERE id='111'"
        )
    with pytest.raises(StorageError, match="FONTE_CONFIRMADA_DIVERGENTE"):
        publish_series([first, second], series)
    with store.connect() as db:
        assert (
            db.execute("SELECT count(*) AS n FROM controle.nf_execucoes").fetchone()[
                "n"
            ]
            == 2
        )


@pytest.mark.parametrize("change", ["absent", "conflict"])
def test_conflicting_overlaps_fail_before_postgres(windows, change):
    from hub.nexoflow_hub.financial_pilot import publish_series

    first = windows("2026-11-26", "2026-11-27", [(111, "2026-11-27")])
    second = windows(
        "2026-11-27",
        "2026-11-28",
        [(111, "2026-11-27")] if change == "conflict" else [],
    )
    if change == "conflict":
        with closing(sqlite3.connect(second[1])) as db, db:
            db.execute(
                "UPDATE history_orders SET record=json_set(record,'$.owner','41'),owner='41'"
            )
    with pytest.raises(StorageError, match="DIVERGENTE"):
        publish_series([first, second], None)


@pytest.mark.skipif(not DSN, reason="PostgreSQL descartável obrigatório")
def test_gaps_and_prior_receipt(store, pilot, windows):  # noqa: F811
    from hub.nexoflow_hub.financial_pilot import SERIES_MARKER, publish_series

    first = windows("2026-11-24", "2026-11-24", [])
    second = windows("2026-11-27", "2026-11-27", [])
    third = windows("2026-11-28", "2026-11-28", [])
    with store.connect() as db:
        db.execute(
            sql.SQL("COMMENT ON DATABASE nexoflow_datastudio_homologacao IS {}").format(
                sql.Literal(SERIES_MARKER)
            )
        )
    series = PilotStore(pilot.dsn, series=True)
    prior = publish_series([first, second], series)
    assert prior["intervalos_sem_cobertura"] == [["2026-11-25", "2026-11-26"]]
    with store.connect() as db:
        db.execute(
            "UPDATE controle.nf_execucoes SET recibo=recibo-'manifest_hash' WHERE id=%s",
            (prior["recibo"]["revision"],),
        )
    with pytest.raises(StorageError, match="DS_RECIBO_BASE_DIVERGENTE"):
        publish_series([first, second, third], series)
    assert (
        series.info()["version"] == prior["recibo"]["version"]
        and not series.info()["pending"]
    )


@pytest.mark.skipif(not DSN, reason="PostgreSQL descartável obrigatório")
def test_failed_precommit_reconciliation_preserves_ready(
    store, pilot, windows, monkeypatch  # noqa: F811
):  # noqa: F811
    from hub.nexoflow_hub import financial_pilot as financial

    first = windows("2026-11-24", "2026-11-24", [])
    second = windows("2026-11-25", "2026-11-25", [])
    with store.connect() as db:
        db.execute(
            sql.SQL("COMMENT ON DATABASE nexoflow_datastudio_homologacao IS {}").format(
                sql.Literal(financial.SERIES_MARKER)
            )
        )
    series = PilotStore(pilot.dsn, series=True)
    prior = financial.publish_series([first], series)
    original = financial.verify_financial_totals
    with monkeypatch.context() as changes:
        changes.setattr(
            financial,
            "verify_financial_totals",
            lambda conn, expected: original(conn, (expected[0] + 1, *expected[1:])),
        )
        with pytest.raises(StorageError, match="DS_CONFERENCIA_FINANCEIRA_DIVERGENTE"):
            financial.publish_series([first, second], series)
    assert series.info()["version"] == prior["recibo"]["version"]
    assert len(series.info()["pending"]) == 1
    assert financial.publish_series([first, second], series)["recibo"]["version"] == 2
    assert not series.info()["pending"]


@pytest.mark.skipif(not DSN, reason="PostgreSQL descartável obrigatório")
def test_hybrid_ready_requires_complete_history_and_preserves_receipt_on_retry(
    store,  # noqa: F811
    pilot,
    tmp_path,
):
    from hub.nexoflow_hub.financial_pilot import HYBRID_MARKER, publish_hybrid
    from hub.nexoflow_hub.hybrid_reconciliation import reconcile_history

    class Source(SyntheticHistorySource):
        def metrics_snapshot(self):
            return {"total_requests": 1}

    with store.connect() as db:
        db.execute(
            sql.SQL("COMMENT ON DATABASE nexoflow_datastudio_homologacao IS {}").format(
                sql.Literal(HYBRID_MARKER)
            )
        )
    publisher = PilotStore(pilot.dsn, hybrid=True)
    query = HistoryQuery("FARMA", "2026-11-27", "2026-11-27", 1)
    source = Source(2)
    path, spool = tmp_path / "hibrido.sqlite3", tmp_path / "lote.sqlite3"
    reconcile_history(path, spool, source, query, query.end_at, max_pages=1)
    with pytest.raises(StorageError, match="DS_HISTORICO_HIBRIDO_INCOMPLETO"):
        publish_hybrid(path, publisher)
    assert not publisher.info()["version"]
    completion = reconcile_history(path, spool, source, query, query.end_at)
    assert completion["pedidos_recuperados"] == 2
    first = publish_hybrid(path, publisher)
    assert first["totais_do_recorte"]["faturamento_centavos"] == 16000
    assert first["recibo"] == publish_hybrid(path, publisher)["recibo"]
    assert not publisher.info()["pending"]
