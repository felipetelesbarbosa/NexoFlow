"""O executor PET usa PostgreSQL descartável e respostas HTTP locais neste teste."""

import importlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import psycopg
import pytest
import requests
from fastapi import HTTPException
from psycopg import sql
from psycopg.pq import TransactionStatus

HUB = Path(__file__).resolve().parents[1]


@pytest.fixture
def pet(monkeypatch):
    monkeypatch.setenv("AMBIENTE", "homologacao")
    monkeypatch.syspath_prepend(str(HUB / "operacao" / "pedidos"))
    monkeypatch.syspath_prepend(str(HUB / "operacao" / "pets"))
    executor = importlib.import_module("executor")
    dsn_file = os.environ.get("HUB_TEST_DSN_FILE")
    if not dsn_file:
        pytest.fail("Requer PostgreSQL temporário de homologação do Hub")
    schema = "pet_test_" + uuid4().hex
    connect = psycopg.connect
    connections = []
    session = MagicMock()
    session.__enter__.return_value = session
    synthetic = {
        "orquestrador": "sintetico",
        "fontes.json": json.dumps({"FARMALIDER_API_TOKEN": "teste"}),
        "dsn": "temporario",
    }
    dsn = Path(dsn_file).read_text().strip()

    def open_connection(name, **kwargs):
        assert name == "temporario"
        db = connect(dsn, options=f"-c search_path={schema},pg_catalog", **kwargs)
        connections.append(db)
        return db

    monkeypatch.setattr(executor, "segredo", synthetic.__getitem__)
    monkeypatch.setattr(executor, "sessao", lambda: session)
    monkeypatch.setattr(executor.psycopg, "connect", open_connection)
    with connect(dsn, autocommit=True) as observer:
        assert observer.info.dbname == "nexoflow_hub_hml"
        observer.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            observer.execute(
                sql.SQL("SET search_path TO {},pg_catalog").format(
                    sql.Identifier(schema)
                )
            )
            observer.execute(
                "CREATE TABLE pedidos(pedido text PRIMARY KEY,dia date NOT NULL,registro jsonb NOT NULL)"
            )
            observer.execute(
                "CREATE TABLE janelas(dia date PRIMARY KEY,progresso jsonb,fechado boolean NOT NULL,atualizado timestamptz NOT NULL)"
            )
            observer.execute(
                "CREATE TABLE recibos(rotina text,execucao text,resultado jsonb NOT NULL,PRIMARY KEY(rotina,execucao))"
            )
            yield SimpleNamespace(
                observer=observer,
                session=session,
                connections=connections,
                run=lambda key="1", route="incremental": executor.executar(
                    route, "Bearer sintetico", key
                ),
            )
        finally:
            observer.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
            )


def response(params, *, oid=None, status=200):
    day = params["dataInicio"]
    number = oid or int(day.replace("-", ""))
    row = {
        "capa": {
            "id": number,
            "codCliente": 12,
            "segmento": "PET",
            "emissao": day + "T00:00:00-03:00",
            "status": 2,
            "formaPagamento": 3,
            "frete": 5,
        },
        "itens": [
            {
                "id": "1",
                "codPedido": number,
                "codProduto": 100,
                "descricao": "Produto",
                "quantidade": 1,
                "valor": 100,
                "total": 100,
                "desconto": 0,
            }
        ],
    }
    return SimpleNamespace(
        status_code=status,
        text="",
        json=lambda: {
            "pedidos": [row],
            "limite": params["limite"],
            "pagina": params["pagina"],
            "totalRegistros": 1,
            "totalPaginas": 1,
        },
    )


@pytest.mark.parametrize("route,days", [("incremental", 1), ("noturno", 2)])
def test_orders_http_outside_transaction_serialized_and_replayable(pet, route, days):
    states = []

    def get(url, *, params, timeout, allow_redirects):
        assert url.endswith("/pedidos/pet")
        assert timeout == (4, 9) and allow_redirects is False
        states.append(pet.connections[0].info.transaction_status)
        assert not pet.observer.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext(current_database()), hashtext('pet-pedidos'))"
        ).fetchone()[0]
        assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 0
        return response(params)

    pet.session.get.side_effect = get
    receipt = pet.run(route=route)
    assert states == [TransactionStatus.IDLE] * (days * 3)
    assert receipt["estado"] == "concluida" and len(receipt["dias"]) == days
    assert (
        pet.observer.execute(
            "SELECT sum((registro->>'revenue_cents')::int) FROM pedidos"
        ).fetchone()[0]
        == days * 10500
    )
    assert pet.run(route=route) == receipt
    assert pet.session.get.call_count == days * 3
    assert all(c.closed for c in pet.connections)
    assert pet.observer.execute(
        "SELECT pg_try_advisory_xact_lock(hashtext(current_database()), hashtext('pet-pedidos'))"
    ).fetchone()[0]


def test_error_returns_partial_then_new_execution_resumes(pet):
    pet.session.get.side_effect = requests.ConnectionError("conteudo-privado")
    first = pet.run()
    assert first["estado"] == "parcial"
    assert "conteudo-privado" not in json.dumps(first)
    assert pet.run() == first
    assert pet.session.get.call_count == 1
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    assert pet.run("2")["estado"] == "concluida"
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 1
    assert pet.observer.execute("SELECT count(*) FROM recibos").fetchone()[0] == 2


@pytest.mark.parametrize("changed", ["pedido", "janela"])
def test_stale_snapshot_cannot_overwrite_a_concurrent_change(pet, changed):
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    assert pet.run()["estado"] == "concluida"

    def update(url, **kw):
        if changed == "pedido":
            pet.observer.execute("""UPDATE pedidos SET registro='{"revisao":2}'""")
        else:
            pet.observer.execute("UPDATE janelas SET fechado=true,atualizado=now()")
        return response(kw["params"])

    pet.session.get.side_effect = update
    with pytest.raises(HTTPException) as failure:
        pet.run("2")
    assert failure.value.status_code == 409
    assert pet.observer.execute("SELECT count(*) FROM recibos").fetchone()[0] == 1
    if changed == "pedido":
        assert pet.observer.execute("SELECT registro FROM pedidos").fetchone()[0] == {
            "revisao": 2
        }
    else:
        assert pet.observer.execute("SELECT fechado FROM janelas").fetchone()[0]
    assert all(c.closed for c in pet.connections)


def test_snapshot_anchor_change_never_commits_unconfirmed_orders(pet):
    def change_anchor(url, **kw):
        return response(kw["params"], oid=22 if pet.session.get.call_count == 3 else 11)

    pet.session.get.side_effect = change_anchor
    assert pet.run()["estado"] == "parcial"
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 0
    assert pet.observer.execute("SELECT progresso,fechado FROM janelas").fetchone() == (
        None,
        False,
    )


def test_resumes_from_pending_final_check_without_duplicating_rows(pet):
    def final_timeout(url, **kw):
        if pet.session.get.call_count == 3:
            raise requests.Timeout("falha simulada")
        return response(kw["params"])

    pet.session.get.side_effect = final_timeout
    assert pet.run()["estado"] == "parcial"
    progress = pet.observer.execute("SELECT progresso FROM janelas").fetchone()[0]
    assert len(progress["lidos"]) == 1 and progress["fila"] == []
    assert pet.run("2")["estado"] == "concluida"
    assert pet.session.get.call_count == 5
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 1
    assert pet.observer.execute("SELECT progresso FROM janelas").fetchone() == (None,)


def test_rollback_and_retry_when_receipt_fails(pet):
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    pet.observer.execute(
        "ALTER TABLE recibos ADD CONSTRAINT falha CHECK (execucao <> '1')"
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        pet.run(route="noturno")
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 0
    assert pet.observer.execute("SELECT count(*) FROM janelas").fetchone()[0] == 0
    assert pet.observer.execute("SELECT count(*) FROM recibos").fetchone()[0] == 0
    pet.observer.execute("ALTER TABLE recibos DROP CONSTRAINT falha")
    assert pet.run(route="noturno")["estado"] == "concluida"
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 2
    assert pet.observer.execute("SELECT count(*) FROM recibos").fetchone()[0] == 1


def test_orders_share_the_lock_and_lgpd_keeps_its_own_transaction(pet, monkeypatch):
    executor = importlib.import_module("executor")

    def simulated_lgpd(db, sess):
        assert db.info.transaction_status == TransactionStatus.INTRANS
        assert not pet.observer.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext(current_database()), hashtext('pet-grupos'))"
        ).fetchone()[0]
        return {"estado": "concluida"}

    lgpd = MagicMock(side_effect=simulated_lgpd)
    monkeypatch.setattr(executor, "sincronizar", lgpd)

    def attempt(url, **kw):
        if pet.session.get.call_count == 1:
            with pytest.raises(HTTPException) as failure:
                pet.run("another", "noturno")
            assert failure.value.status_code == 409
            assert pet.run("1", "lgpd") == pet.run("1", "lgpd")
        return response(kw["params"])

    pet.session.get.side_effect = attempt
    assert pet.run()["estado"] == "concluida"
    assert pet.session.get.call_count == 3
    assert lgpd.call_count == 1
    assert pet.observer.execute("SELECT count(*) FROM recibos").fetchone()[0] == 2


def test_receipt_created_during_read_prevents_stale_writes(pet):
    def get(url, **kw):
        if pet.session.get.call_count == 1:
            pet.observer.execute(
                """INSERT INTO recibos VALUES('incremental','1','{"estado":"parcial"}')"""
            )
        return response(kw["params"])

    pet.session.get.side_effect = get
    assert pet.run() == {"estado": "parcial"}
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 0
    assert pet.observer.execute("SELECT count(*) FROM janelas").fetchone()[0] == 0


def test_wrong_session_blocks_before_network_access(pet):
    executor = importlib.import_module("executor")
    connection = MagicMock()
    connection.info.backend_pid = 1
    connection.execute.return_value.fetchone.return_value = (2,)
    with pytest.raises(HTTPException) as failure:
        executor.executar_pedidos(connection, "incremental", "1")
    assert failure.value.status_code == 503
    assert connection.execute.call_count == 1
    pet.session.get.assert_not_called()
