"""O executor PET usa PostgreSQL descartável e respostas HTTP locais neste teste."""

import importlib
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import psycopg
import pytest
import requests
from fastapi import HTTPException
from operacao.pets.migrar_repasses import migrar
from operacao.pets.provisionar import SQL_CONTROLE_JANELAS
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
            observer.execute(SQL_CONTROLE_JANELAS)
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
    parcial = pet.run()
    assert parcial["estado"] == "parcial"
    falha = next(iter(parcial["dias"].values()))["falhas"][0]
    assert falha["etapa"] == "controle_final" and falha["http"] is None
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


def migrate_ordinary(pet, days):
    inventory = dict(
        segmento="PET", ambiente="homologacao", repasses={}, sem_repasse=days
    )
    plan = migrar(pet.observer, inventory)
    assert migrar(pet.observer, inventory, aplicar=plan["sha256"])["aplicada"]


def old_windows(pet):
    pet.observer.execute("""
        INSERT INTO janelas(dia,progresso,fechado,atualizado)
        SELECT date '2026-12-01'+d-1, NULL, false, now() - interval '24 hours' + i*interval '1 hour'
        FROM unnest(ARRAY[7,4,9,10]) WITH ORDINALITY AS dias(d,i)
    """)
    migrate_ordinary(pet, [f"2026-12-{d:02d}" for d in (7, 4, 9, 10)])


@pytest.fixture
def clock(monkeypatch):
    executor = importlib.import_module("executor")

    class Clock(datetime):
        elapsed = 0

        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 13, 10, tzinfo=executor.ZONE).astimezone(
                tz
            ) + timedelta(seconds=cls.elapsed)

    monkeypatch.setattr(executor, "datetime", Clock)
    return Clock


def test_night_priority_expires_on_receipt_not_on_closure(pet, clock):
    old_windows(pet)

    def timeout(url, *, params, **kw):
        if params["limite"] == 8:
            raise requests.Timeout()
        return response(params)

    pet.session.get.side_effect = timeout
    night = pet.run("1", "noturno")
    assert list(night["dias"]) == ["2026-12-" + d for d in ("12", "13", "07", "04")]
    assert pet.run("1", "noturno") == night
    assert pet.session.get.call_count == 8
    clock.elapsed += 60
    first = pet.run("2")
    assert list(first["dias"]) == ["2026-12-" + d for d in ("13", "12", "07")]
    assert pet.run("2") == first
    ids = {d: item["id"] for d, item in night["dias"].items()}
    assert set(night["encaminhadas_ao_incremental"]) == set(ids.values())
    pending = ids.pop("2026-12-04")
    assert set(first["recebidas_do_noturno"]) == set(ids.values())
    assert len(first["recebidas_do_noturno"]) == 3
    assert first["adiadas"]["2026-12-04"] == {"id": pending, "motivo": "limite_janelas"}
    for day, window in first["dias"].items():
        assert window["id"] == ids[day]
        assert window["tentativas"] == 2
        assert (
            window["primeira_observacao"] == night["dias"][day]["primeira_observacao"]
        )
        assert window["origem_noturno"] == "1"
        assert not window["fechado"]
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    second = pet.run("3")
    assert second["recebidas_do_noturno"] == [pending]
    assert list(second["dias"]) == ["2026-12-" + d for d in ("13", "04", "09")]
    assert second["dias"]["2026-12-04"]["fechado"]
    assert second["dias"]["2026-12-09"]["id"] == night["adiadas"]["2026-12-09"]["id"]
    assert pet.run("4")["recebidas_do_noturno"] == []


def page(params, total=10, base=100):
    size, page = params["limite"], params["pagina"]
    start = (page - 1) * size
    rows = [
        response(params, oid=base + i).json()["pedidos"][0]
        for i in range(start, min(total, start + size))
    ]
    return SimpleNamespace(
        status_code=200,
        json=lambda: dict(
            pedidos=rows,
            limite=size,
            pagina=page,
            totalRegistros=total,
            totalPaginas=(total + size - 1) // size,
        ),
    )


def test_retry_after_persists_and_interrupted_page_is_first(pet, clock):
    calls = []

    def get(url, *, params, **kw):
        calls.append((params["limite"], params["pagina"]))
        if len(calls) == 2:
            return SimpleNamespace(
                status_code=429, headers={"Retry-After": "90"}, text=""
            )
        return page(params)

    pet.session.get.side_effect = get
    first = pet.run()
    assert first["estado"] == "parcial"
    assert calls == [(1, 1), (8, 1)]
    clock.elapsed = 89
    early = pet.run("2")
    assert calls == [(1, 1), (8, 1)]
    assert early["estado"] == "parcial" and early["dias"] == {}
    assert pet.run("2") == early
    assert pet.observer.execute(
        "SELECT pg_try_advisory_xact_lock(hashtext(current_database()), hashtext('pet-pedidos'))"
    ).fetchone()[0]
    assert all(c.closed for c in pet.connections)
    window = first["dias"]["2026-12-13"]
    assert window["espera"] == {
        "segmento": "PET",
        "dia": "2026-12-13",
        "geracao": window["geracao"],
        "limite": 8,
        "pagina": 1,
        "retomar_em": "2026-12-13T10:01:30-03:00",
    }
    clock.elapsed = 90
    assert pet.run("3")["estado"] == "concluida"
    assert calls[2:] == [(1, 1), (8, 1), (8, 2), (1, 1)]
    assert pet.observer.execute(
        "SELECT count(*),sum((registro->>'revenue_cents')::int) FROM pedidos"
    ).fetchone() == (10, 105000)


def test_missing_and_conflicting_owner_remain_retryable(pet, clock):
    owner = None

    def get(url, *, params, **kw):
        payload = response(params).json()
        payload["pedidos"][0]["capa"]["codCliente"] = owner
        return SimpleNamespace(status_code=200, json=lambda: payload)

    pet.session.get.side_effect = get
    missing = pet.run()
    assert missing["estado"] == "parcial"
    assert missing["dias"]["2026-12-13"]["titulares_pendentes"] == 1
    owner = 12
    assert pet.run("2")["estado"] == "concluida"
    assert pet.run("3")["estado"] == "concluida"
    owner = 13
    conflict = pet.run("4")
    assert conflict["estado"] == "parcial"
    assert conflict["dias"]["2026-12-13"]["titulares_divergentes"] == 1
    assert pet.observer.execute(
        "SELECT registro->>'owner',registro->>'revenue_cents' FROM pedidos"
    ).fetchall() == [("12", "10500")]
    assert pet.observer.execute("SELECT progresso->'fila' FROM janelas").fetchone()[
        0
    ] == [[1, 1]]
    owner = 12
    assert pet.run("5")["estado"] == "concluida"
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 1


def test_concurrent_priority_change_outside_selected_days_rejects_write(pet, clock):
    old_windows(pet)

    def get(url, **kw):
        if pet.session.get.call_count == 1:
            pet.observer.execute("""
                UPDATE janelas
                SET controle_pet='{"repasse":{"instante":"2026-12-12","ordem":0}}'
                WHERE dia='2026-12-10'
            """)
        return response(kw["params"])

    pet.session.get.side_effect = get
    with pytest.raises(HTTPException) as failure:
        pet.run()
    assert failure.value.status_code == 409
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone() == (0,)
    assert pet.observer.execute("SELECT count(*) FROM recibos").fetchone() == (0,)
    assert pet.observer.execute("SELECT count(*) FROM janelas").fetchone() == (4,)


def test_retry_after_on_control_stops_other_days_and_routes(pet, clock):
    old_windows(pet)
    pet.session.get.return_value = SimpleNamespace(
        status_code=429, headers={"Retry-After": "Sun, 13 Dec 2026 13:01:30 GMT"}
    )
    night = pet.run("1", "noturno")
    assert list(night["dias"]) == ["2026-12-12"]
    assert night["retomar_em"] == "2026-12-13T10:01:30-03:00"
    assert night["adiadas"]["2026-12-13"]["motivo"] == "http_429"
    assert pet.session.get.call_count == 1
    clock.elapsed = 89
    before = pet.observer.execute("SELECT * FROM janelas ORDER BY dia").fetchall()
    for route in ("incremental", "noturno"):
        early = pet.run("2", route)
        assert early["recebidas_do_noturno"] == []
        assert early["retomar_em"] == night["retomar_em"]
    assert pet.session.get.call_count == 1
    assert (
        before == pet.observer.execute("SELECT * FROM janelas ORDER BY dia").fetchall()
    )
    clock.elapsed = 90
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    resumed = pet.run("3")
    assert list(resumed["dias"]) == ["2026-12-12", "2026-12-13", "2026-12-07"]
    assert resumed["recebidas_do_noturno"] == night["encaminhadas_ao_incremental"]
    assert resumed["dias"]["2026-12-12"]["fechado"]
    assert resumed["estado"] == "concluida"


@pytest.mark.parametrize("changed", [False, True])
def test_retry_after_second_page_rechecks_generation_and_preserves_progress(
    pet, clock, changed
):
    calls = []

    def get(url, *, params, **kw):
        calls.append((params["limite"], params["pagina"]))
        if len(calls) == 3:
            return SimpleNamespace(status_code=429, headers={"Retry-After": "inválido"})
        return page(params, base=101 if changed and len(calls) > 3 else 100)

    pet.session.get.side_effect = get
    first = pet.run()["dias"]["2026-12-13"]
    assert first["lidos"] == 8
    assert first["espera"]["pagina"] == 2
    clock.elapsed = 59
    assert pet.run("2")["estado"] == "parcial"
    assert len(calls) == 3
    clock.elapsed = 60
    second = pet.run("3")["dias"]["2026-12-13"]
    assert second["conferido_ate_o_corte"] and second["lidos"] == 10
    assert first["id"] == second["id"]
    assert (first["geracao"] != second["geracao"]) is changed
    assert calls[3:] == (
        [(1, 1), (8, 1), (8, 2), (1, 1)] if changed else [(1, 1), (8, 2), (1, 1)]
    )


def test_retry_after_final_check_reopens_without_repeating_sale(pet, clock):
    calls = []

    def get(url, *, params, **kw):
        calls.append((params["limite"], params["pagina"]))
        if len(calls) == 6:
            return SimpleNamespace(status_code=429, headers={})
        return response(params)

    pet.session.get.side_effect = get
    complete = pet.run()["dias"]["2026-12-13"]
    partial = pet.run("2")["dias"]["2026-12-13"]
    assert partial["reaberta_de"] == complete["id"] != partial["id"]
    assert partial["lidos"] == 1
    assert partial["espera"]["retomar_em"] == "2026-12-13T10:01:00-03:00"
    clock.elapsed = 60
    resumed = pet.run("3")
    assert resumed["estado"] == "concluida"
    assert calls[6:] == [(1, 1), (1, 1)]
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone() == (1,)


def test_legacy_checkpoint_with_unconfirmed_owner_is_retried(pet, clock):
    pet.observer.execute("""
        INSERT INTO janelas VALUES('2026-12-13',
            '{"total":1,"primeiro":"20261213","lidos":{"0":"20261213"},"fila":[]}',false,now())
    """)
    pet.observer.execute(
        """INSERT INTO pedidos VALUES('20261213','2026-12-13','{"owner":""}')"""
    )
    pet.observer.execute(SQL_CONTROLE_JANELAS)
    migrate_ordinary(pet, ["2026-12-13"])
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    first = pet.run()
    assert first["estado"] == "parcial"
    assert first["dias"]["2026-12-13"]["titulares_pendentes"] == 1
    assert pet.run("2")["estado"] == "concluida"
    assert pet.observer.execute(
        "SELECT registro->>'owner' FROM pedidos"
    ).fetchall() == [("12",)]


def test_retry_after_in_split_keeps_children_and_valid_orders(pet, clock):
    calls = []

    def get(url, *, params, **kw):
        call = params["limite"], params["pagina"]
        calls.append(call)
        if call == (8, 1):
            return response(params, status=500)
        if call == (1, 2) and len(calls) == 4:
            return SimpleNamespace(status_code=429, headers={"Retry-After": "1"})
        return page(params, total=3)

    pet.session.get.side_effect = get
    first = pet.run()
    assert first["estado"] == "parcial"
    assert first["dias"]["2026-12-13"]["lidos"] == 1
    assert pet.observer.execute("SELECT progresso->'fila' FROM janelas").fetchone()[
        0
    ] == [[1, 2], [1, 3]]
    clock.elapsed = 1
    assert pet.run("2")["estado"] == "concluida"
    assert calls[4:] == [(1, 1), (1, 2), (1, 3), (1, 1)]
    assert pet.observer.execute("SELECT count(*) FROM pedidos").fetchone() == (3,)


@pytest.mark.parametrize(
    "cause,reason,kind,http",
    [
        ("timeout", "FALHA_TRANSPORTE", "ReadTimeout", None),
        ("500", "ORIGEM_HTTP", "HTTPError", 500),
        ("json", "JSON_INVALIDO", "JSONDecodeError", 200),
        ("envelope", "PAGINA_INCOMPLETA", "ValueError", 200),
    ],
)
def test_diagnostico_do_controle_inicial_sem_conteudo_privado(
    pet, clock, cause, reason, kind, http
):
    private = "https://privado.invalid/?token=nao-divulgar"

    def get(url, **kw):
        if cause == "timeout":
            raise requests.ReadTimeout(private)
        if cause == "500":
            return SimpleNamespace(status_code=500, text=private)
        if cause == "envelope":
            return SimpleNamespace(status_code=200, json=lambda: {"privado": private})
        return SimpleNamespace(
            status_code=200,
            json=MagicMock(
                side_effect=requests.exceptions.JSONDecodeError(private, private, 0)
            ),
        )

    pet.session.get.side_effect = get
    receipt = pet.run()
    assert receipt["estado"] == "parcial"
    resumo = receipt["dias"]["2026-12-13"]
    assert resumo["informados"] is None and resumo["lidos"] == 0
    assert resumo["falhas"] == [
        dict(
            rota="GET pedidos/pet",
            etapa="controle_inicial",
            motivo=reason,
            classe=kind,
            http=http,
            pagina=1,
            limite=1,
        )
    ]
    assert "privado" not in json.dumps(receipt) and "token" not in json.dumps(receipt)
    assert pet.run() == receipt and pet.session.get.call_count == 1
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    ok = pet.run("depois")
    assert ok["estado"] == "concluida" and ok["dias"]["2026-12-13"]["falhas"] == []


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_leitor_rejeita_pagina_de_erro_mesmo_com_corpo_valido(pet, clock, status):
    from leitura_diaria import ler_dia

    aceitos = []

    def ler(consulta, n):
        params = dict(dataInicio=consulta.start, limite=consulta.limit, pagina=n)
        return (status if consulta.limit == 8 or n == 2 else 200), page(
            params, total=2, base=12
        ).json()

    parcial, ok = ler_dia(
        "PET", "2026-12-12", None, ler, lambda oid, _: aceitos.append(oid), lambda: True
    )
    assert not ok and (not aceitos if status != 500 else aceitos == ["12"])
    assert parcial["fila"] == ([[8, 1]] if status != 500 else [[1, 2]])


@pytest.mark.parametrize(
    "alterar", ["posicao", "data", "identidade", "recibo", "sem_execucao", "integro"]
)
def test_prova_de_posicao_na_mesma_geracao_e_retomada_429(pet, clock, alterar):
    db = pet.observer
    chamadas = []

    def ler(url, *, params, **kw):
        chamadas.append((params["limite"], params["pagina"]))
        if len(chamadas) == 3:
            return SimpleNamespace(status_code=429, headers={"Retry-After": "1"})
        return page(params, total=10)

    pet.session.get.side_effect = ler
    anterior = pet.run("parcial")
    dia = "2026-12-13"
    janela = anterior["dias"][dia]
    assert janela["lidos"] == 8 and janela["prova_posicoes"]
    if alterar == "posicao":
        db.execute(
            """UPDATE janelas SET progresso=jsonb_set(progresso,'{lidos,1}','"999"')"""
        )
        db.execute("""INSERT INTO pedidos SELECT '999',dia,jsonb_set(registro,'{id}','"999"')
                      FROM pedidos WHERE pedido='101'""")
    elif alterar == "data":
        db.execute("""UPDATE pedidos SET registro=jsonb_set(registro,'{date}','"2026-12-12T00:00:00-03:00"')
                      WHERE pedido='101'""")
    elif alterar == "identidade":
        db.execute(
            """UPDATE pedidos SET registro=jsonb_set(registro,'{id}','"999"') WHERE pedido='101'"""
        )
    elif alterar == "sem_execucao":
        db.execute(
            "UPDATE janelas SET controle_pet=controle_pet #- '{prova_posicoes,execucao}'"
        )
    elif alterar == "recibo":
        db.execute("""UPDATE recibos SET resultado=resultado #- '{dias,2026-12-13,prova_posicoes}'
                      WHERE execucao='parcial'""")
    assert pet.run("antes")["estado"] == "parcial" and len(chamadas) == 3
    clock.elapsed = 1
    resumo = pet.run("depois")["dias"][dia]
    assert chamadas[3:5] == [(1, 1), (8, 2)]
    if alterar == "posicao":
        assert (
            not resumo["conferido_ate_o_corte"]
            and resumo["motivo_releitura"] == "POSICAO_DIVERGENTE"
        )
        assert resumo["geracao_invalidada"] == janela["geracao"] != resumo["geracao"]
        assert pet.run("parcial") == anterior
        resumo = pet.run("limpa")["dias"][dia]
    elif alterar == "integro":
        assert chamadas[3:] == [(1, 1), (8, 2), (1, 1)]
    else:
        assert (1, 2) in chamadas
    assert resumo["conferido_ate_o_corte"] and resumo["lidos"] == 10
    assert db.execute("""SELECT registro->>'id', substring(registro->>'date',1,10) FROM pedidos
                         WHERE pedido='101'""").fetchone() == ("101", dia)


@pytest.mark.parametrize("oficial", [True, False])
def test_so_404_oficial_sem_pedidos_confirma_janela_vazia(pet, clock, oficial):
    from order_history import HISTORY_EMPTY_MESSAGE

    pet.session.get.return_value = SimpleNamespace(
        status_code=404, text=HISTORY_EMPTY_MESSAGE if oficial else "rota ausente"
    )
    recibo = pet.run()
    assert (recibo["estado"] == "concluida") is oficial
    assert pet.session.get.call_count == (2 if oficial else 1)


@pytest.mark.parametrize("posicao", [12, 13])
@pytest.mark.parametrize(
    "campo,valor",
    [
        ("revenue_cents", 15000),
        ("state", "cancelado"),
        ("items", []),
        ("freight_cents", 0),
        ("revenue_cents", None),
    ],
)
def test_429_controle_final_exige_conteudo_integral(pet, clock, posicao, campo, valor):
    from psycopg.types.json import Jsonb

    dia = "2026-12-12"
    chamadas = []

    def obter(url, *, params, **kw):
        if params["dataInicio"] != dia:
            return response(params)
        chamadas.append((params["limite"], params["pagina"]))
        if len(chamadas) == 3:
            return SimpleNamespace(status_code=429, headers={"Retry-After": "1"})
        return page(params, total=2, base=12)

    pet.session.get.side_effect = obter
    db = pet.observer
    anterior = pet.run("a", "noturno")
    assert anterior["dias"][dia]["espera"]["pagina"] == 1
    consulta = "SELECT pedido,registro FROM pedidos WHERE dia=%s ORDER BY pedido"
    esperado = db.execute(consulta, (dia,)).fetchall()
    assert len(esperado) == 2 and sum(x["revenue_cents"] for _, x in esperado) == 21000
    db.execute(
        "UPDATE pedidos SET registro=jsonb_set(registro,%s,%s) WHERE pedido=%s",
        ([campo], Jsonb(valor), str(posicao)),
    )
    assert esperado != db.execute(consulta, (dia,)).fetchall()
    clock.elapsed = 1.05
    final = pet.run("b")["dias"][dia]
    assert final["fechado"] and final["lidos"] == 2
    assert db.execute(consulta, (dia,)).fetchall() == esperado
    assert pet.run("a", "noturno") == anterior


def test_pedido_alterado_na_gravacao_nao_fecha_nem_grava_recibo(pet):
    db = pet.observer
    db.execute("""
        CREATE FUNCTION adulterar() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.registro := jsonb_set(NEW.registro, '{revenue_cents}', '123');
            RETURN NEW;
        END $$;
        CREATE TRIGGER adulterar BEFORE INSERT ON pedidos
            FOR EACH ROW EXECUTE FUNCTION adulterar()
    """)
    pet.session.get.side_effect = lambda url, *, params, **kw: response(params)
    with pytest.raises(HTTPException) as erro:
        pet.run()
    assert erro.value.status_code == 409
    assert db.execute("SELECT count(*) FROM pedidos").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM recibos").fetchone() == (0,)
    db.execute("DROP TRIGGER adulterar ON pedidos")
    assert pet.run()["estado"] == "concluida"
