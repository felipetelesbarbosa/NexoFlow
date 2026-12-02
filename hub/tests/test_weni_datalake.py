import json
import sqlite3
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from nexoflow_hub.weni_datalake import (
    BASE,
    DataError,
    collect,
    initialize,
    iso,
    pages,
    retry_after,
    stamp,
    ticket,
)

PROJECT = "22222222-2222-4222-8222-222222222222"
TICKET = "33333333-3333-4333-8333-333333333333"
NOW = datetime(2026, 11, 29, 19, 30, tzinfo=UTC)


def event(at=NOW, ident=TICKET):
    return {
        "event_name": "weni_nexus_data",
        "key": "tool_result",
        "value": "open-ticket",
        "value_type": "string",
        "date": iso(at),
        "metadata": {
            "backend": "openai",
            "tool_result": {
                "tool_name": "open-ticket",
                "function_name": None,
                "parameters": [{"name": "project_id", "value": PROJECT}],
                "result": f"Ticket created successfully! Response: {{'topic': {{'uuid':'{PROJECT}'}}, 'uuid':'{ident}'}}",
            },
        },
    }


def test_root_id_and_confirmed_result():
    rec = event()
    assert ticket(rec, PROJECT) == (TICKET, NOW)
    del rec["metadata"]["backend"]
    assert ticket(rec, PROJECT) == (TICKET, NOW)
    rec["metadata"]["tool_result"]["result"] = "Failed: Ticket created successfully!"
    assert ticket(rec, PROJECT) is None
    rec["value"] = "list-departaments"
    assert ticket(rec, PROJECT) is None


@pytest.mark.parametrize(
    "field,bad",
    [
        ("result", "Ticket created successfully! Response: {'external_id': 'uuid'}"),
        (
            "result",
            "Ticket created successfully! Response: {'topic':{'uuid':'nested'}}",
        ),
        ("result", "Ticket created successfully! Response: {'uuid':'a', 'uuid':'b'}"),
        ("result", "Ticket created successfully! Response: func()"),
        ("tool_name", "open-room"),
        ("parameters", [{"name": "project_id", "value": "inválido"}]),
        ("parameters", [{"name": "project_id", "value": PROJECT}] * 2),
    ],
)
def test_unproven_ticket_is_never_forwarded(field, bad):
    rec = event()
    rec["metadata"]["tool_result"][field] = bad
    with pytest.raises(DataError):
        ticket(rec, PROJECT)


def test_pagination_same_route_and_invalid_next():
    requests = []

    def upstream(request):
        requests.append(request)
        if request.url.params.get("cursor"):
            return httpx.Response(200, json={"results": [event()], "next": None})
        return httpx.Response(
            200, json={"results": [], "next": BASE + "events.json?cursor=next"}
        )

    with httpx.Client(transport=httpx.MockTransport(upstream)) as client:
        assert [
            len(page) for page in pages(client, "test", NOW - timedelta(minutes=1), NOW)
        ] == [0, 1]
    assert requests[0].url.params["key"] == "tool_result"
    assert all(r.url.host == "flows.weni.ai" for r in requests)
    calls = []

    def bad_page(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"results": [], "next": "https://invalid.example/api/v2/events.json"},
        )

    with (
        httpx.Client(transport=httpx.MockTransport(bad_page)) as client,
        pytest.raises(DataError),
    ):
        list(pages(client, "test", NOW, NOW))
    assert len(calls) == 1


def test_page_limit_and_repeated_cursor_have_distinct_results():
    def upstream(request):
        page = int(request.url.params.get("cursor", "0"))
        return httpx.Response(200, json={"results": [], "next": f"?cursor={page + 1}"})

    with httpx.Client(transport=httpx.MockTransport(upstream)) as client:
        with pytest.raises(DataError, match="LIMITE_DE_PAGINAS_DA_JANELA"):
            list(pages(client, "test", NOW, NOW))

    def same_page(request):
        return httpx.Response(200, json={"results": [], "next": "?cursor=igual"})

    with httpx.Client(transport=httpx.MockTransport(same_page)) as client:
        with pytest.raises(DataError, match="PAGINACAO_INCOMPLETA"):
            list(pages(client, "test", NOW, NOW))


def test_explicit_foreign_project_does_not_block_valid_ticket():
    db = sqlite3.connect(":memory:")
    initialize(db)
    foreign = event(ident=str(uuid4()))
    foreign["metadata"]["tool_result"]["parameters"][0]["value"] = str(uuid4())
    deliveries = []

    def read(start, end):
        return [[foreign, event()]] if start <= NOW <= end else [[]]

    def send(body):
        deliveries.append(body["evento_id"])
        return {"estado": "CONFIRMADO", "recibo": TICKET, "recebido_em": iso(NOW)}

    result = collect(db, read, send, lambda: NOW, PROJECT)
    assert deliveries == [TICKET]
    assert result["estado"] == "confirmado"
    assert result["janelas_para_reconferir"] == 0


@pytest.mark.parametrize(
    "header,seconds",
    [
        ("60", 60),
        ("Sun, 29 Nov 2026 19:32:00 GMT", 120),
        ("Sun, 29 Nov 2026 19:29:00 GMT", 1),
        ("0", 1),
        ("n/a", 300),
        (None, 300),
    ],
)
def test_retry_after_seconds_dates_and_invalid_values(header, seconds):
    assert retry_after(header, NOW) == NOW + timedelta(seconds=seconds)


def test_429_on_next_page_waits_across_restart_and_still_delivers(tmp_path):
    db_path = tmp_path / "collector.db"
    now = [NOW]
    calls = []
    sends = []
    limited = True

    def upstream(request):
        calls.append(request.url)
        if limited and request.url.params.get("cursor"):
            return httpx.Response(429, headers={"Retry-After": "60"})
        if limited:
            return httpx.Response(
                200, json={"results": [event()], "next": "?cursor=next"}
            )
        return httpx.Response(200, json={"results": [], "next": None})

    def send(body):
        sends.append(body["evento_id"])
        return {"estado": "CONFIRMADO", "recibo": TICKET, "recebido_em": iso(now[0])}

    def tick():
        with (
            sqlite3.connect(db_path) as db,
            httpx.Client(transport=httpx.MockTransport(upstream)) as client,
        ):
            initialize(db)
            return collect(
                db,
                lambda start, end: pages(client, "fake", start, end),
                send,
                lambda: now[0],
                PROJECT,
            )

    first = tick()
    assert len(calls) == 2
    assert first["weni_retomar_em"] == iso(NOW + timedelta(seconds=60))
    assert first["confirmado_hub_ate"] is None
    assert sends == [TICKET]
    now[0] += timedelta(seconds=59)
    assert "WENI_AGUARDANDO_RETRY_AFTER" in tick()["motivos"]
    assert len(calls) == 2
    now[0] += timedelta(seconds=1)
    limited = False
    result = tick()
    assert len(calls) > 2
    assert result["weni_retomar_em"] is None
    assert sends == [TICKET]


def test_read_frontier_can_advance_without_receipt_and_persistent_alert_recovers():
    db = sqlite3.connect(":memory:")
    initialize(db)
    now = [NOW]
    receipt_ok = False
    occurred = NOW - timedelta(minutes=4)

    def read(start, end):
        return [[event(occurred)]] if start <= occurred <= end else [[]]

    def send(body):
        if not receipt_ok:
            raise httpx.ReadTimeout("simulada")
        return {"estado": "CONFIRMADO", "recibo": TICKET, "recebido_em": iso(now[0])}

    def tick():
        return collect(db, read, send, lambda: now[0], PROJECT)

    first = tick()
    assert first["leitura_continua_ate"] == iso(NOW)
    assert first["confirmado_hub_ate"] == iso(occurred)
    assert not first["alerta_persistente"]
    for _ in range(2):
        now[0] += timedelta(minutes=5)
        assert not tick()["alerta_persistente"]
    now[0] += timedelta(minutes=5)
    blocked = tick()
    assert blocked["leitura_continua_ate"] == iso(now[0])
    assert blocked["confirmado_hub_ate"] == iso(occurred)
    assert blocked["alerta_persistente"]
    receipt_ok = True
    now[0] += timedelta(minutes=5)
    result = tick()
    assert result["confirmado_hub_ate"] == iso(now[0])
    assert not result["alerta_persistente"]
    assert result["parcial_desde"] is None


def test_retries_restore_coverage_for_two_windows_from_existing_volume():
    db = sqlite3.connect(":memory:")
    initialize(db)
    start = NOW - timedelta(minutes=15)
    historical = NOW - timedelta(days=2)
    windows = [
        (start, start + timedelta(minutes=3)),
        (historical, historical + timedelta(minutes=15)),
    ]
    db.executemany(
        "INSERT INTO controle VALUES(?,?)",
        [("ativado", iso(NOW)), ("continuo", iso(NOW))],
    )
    db.executemany(
        "INSERT INTO revisoes VALUES(?,?,?)",
        [(iso(a), iso(b), iso(NOW)) for a, b in windows],
    )

    def read(start, end):
        if (start, end) == windows[1]:
            raise httpx.ReadTimeout("simulada")
        return [[]]

    partial = collect(db, read, None, lambda: NOW, PROJECT)
    assert partial["janelas_para_reconferir"] == 1
    assert partial["confirmado_hub_ate"] == iso(NOW)
    later = NOW + timedelta(minutes=15)
    result = collect(db, lambda start, end: [[]], None, lambda: later, PROJECT)
    assert result["janelas_para_reconferir"] == 0
    assert result["confirmado_hub_ate"] == iso(later)


def test_sweep_respects_queued_retry_after_restart_and_keeps_scanning(tmp_path):
    path = tmp_path / "collector.sqlite3"
    oldest = NOW - timedelta(days=30)
    failed = (oldest - timedelta(seconds=1), oldest + timedelta(hours=3))
    attempts = []
    now = NOW

    def read(start, end):
        attempts.append((start, end))
        if (start, end) == failed and now < NOW + timedelta(minutes=15):
            raise httpx.ReadTimeout("falha de leitura simulada")
        return [[]]

    def tick():
        with sqlite3.connect(path) as db:
            initialize(db)
            return collect(db, read, None, lambda: now, PROJECT)

    assert tick()["janelas_para_reconferir"] == 1
    with sqlite3.connect(path) as db:
        # Volume legado com a lacuna já gravada e o cursor ainda no início dela.
        db.execute(
            "UPDATE controle SET valor=? WHERE chave='revisita_longa'", (iso(oldest),)
        )
    now += timedelta(minutes=5)
    tick()
    now += timedelta(minutes=5)
    tick()
    assert attempts.count(failed) == 1
    assert any(
        start >= failed[1] - timedelta(seconds=1) and end < NOW - timedelta(days=29)
        for start, end in attempts
    )
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT tentar_em FROM revisoes").fetchall() == [
            (iso(NOW + timedelta(minutes=15)),)
        ]
    # O mesmo cenário é possível com o prazo já vencido no primeiro disparo
    # depois da atualização da imagem. A fila já relê a janela nesse disparo.
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE controle SET valor=? WHERE chave='revisita_longa'", (iso(oldest),)
        )
    now += timedelta(minutes=5)
    assert tick()["estado"] == "confirmado"
    assert attempts.count(failed) == 2


@pytest.mark.parametrize(
    "failure",
    [httpx.ReadTimeout("volume simulado"), DataError("LIMITE_DE_PAGINAS_DA_JANELA")],
)
def test_dense_window_recovers_complete_interval_and_one_receipt(failure):
    db = sqlite3.connect(":memory:")
    initialize(db)
    oldest = NOW - timedelta(days=30)
    left, right = oldest - timedelta(seconds=1), oldest + timedelta(hours=3)
    event_at = left + (right - left) / 2
    now = NOW
    attempts, deliveries = [], []

    def read(start, end):
        if left <= start < end <= right:
            if end - start > timedelta(hours=1):
                raise failure
            attempts.append((start, end))
            if start <= event_at <= end:
                return [[event(event_at)]]
        return [[]]

    def send(body):
        deliveries.append(body["evento_id"])
        return {"estado": "CONFIRMADO", "recibo": TICKET, "recebido_em": iso(now)}

    for tick in range(18):
        now = NOW + timedelta(minutes=5 * tick)
        result = collect(db, read, send, lambda now=now: now, PROJECT)
        if not result["janelas_para_reconferir"]:
            break
        assert result["estado"] == "parcial"
    assert result["estado"] == "confirmado"
    coverage = left
    for start, end in sorted(attempts):
        if start <= coverage:
            coverage = max(coverage, end)
    assert coverage >= right
    assert deliveries == [TICKET]


def test_rate_limited_historical_retry_keeps_entire_window_and_cooldown():
    db = sqlite3.connect(":memory:")
    initialize(db)
    left, right = NOW - timedelta(days=3), NOW - timedelta(days=3) + timedelta(hours=3)
    db.execute("INSERT INTO revisoes VALUES(?,?,?)", (iso(left), iso(right), iso(NOW)))

    def read(start, end):
        if (start, end) == (left, right):
            request = httpx.Request("GET", "https://example.invalid")
            httpx.Response(
                429, request=request, headers={"Retry-After": "1200"}
            ).raise_for_status()
        return [[]]

    first = collect(db, read, None, lambda: NOW, PROJECT)
    assert first["weni_retomar_em"] == iso(NOW + timedelta(minutes=20))
    assert db.execute("SELECT inicio,fim FROM revisoes").fetchall() == [
        (iso(left), iso(right))
    ]

    def no_read(start, end):
        pytest.fail("A Weni solicitou espera")

    later = collect(db, no_read, None, lambda: NOW + timedelta(minutes=15), PROJECT)
    assert later["janelas_para_reconferir"] == 1
    assert later["estado"] == "parcial"


def test_late_event_restart_and_lost_receipt(tmp_path):
    database = tmp_path / "local.db"
    now = [NOW]
    items = []
    sent = {}

    def read(start, end):
        yield [r for r in items if start <= stamp(r["date"]) <= end]

    def send(body):
        assert set(body) == {"evento_id", "ocorrido_em", "tipo"}
        key = body["evento_id"]
        prior = sent.get(key)
        if not prior:
            sent[key] = (
                deepcopy(body),
                {
                    "estado": "CONFIRMADO",
                    "recibo": str(uuid4()),
                    "recebido_em": iso(now[0]),
                },
            )
            raise httpx.ReadTimeout("simulada")
        original, receipt = prior
        assert original == body
        return receipt

    def run():
        db = sqlite3.connect(database)
        try:
            initialize(db)
            return collect(db, read, send, lambda: now[0], PROJECT)
        finally:
            db.close()

    assert run()["latencia_observada"] is None
    now[0] += timedelta(minutes=1)
    items.extend([event(NOW + timedelta(seconds=10))] * 2)
    assert run()["entregas_pendentes"] == 1
    items.clear()
    now[0] += timedelta(minutes=1)
    result = run()
    assert result["entregas_pendentes"] == 0 and result["entregues"] == 1
    assert result["latencia_observada"]["segundos_ate_leitura"] == 50
    late_id = str(uuid4())
    items.extend(
        [event(NOW - timedelta(hours=23), late_id), event(NOW + timedelta(minutes=1))]
    )
    for _ in range(6):
        now[0] += timedelta(minutes=1)
        run()
    assert set(sent) == {late_id, TICKET}
    assert run()["entregas_pendentes"] == 0
    with sqlite3.connect(database) as db:
        assert db.execute(
            "select count(*),count(distinct recibo) from tickets"
        ).fetchone() == (2, 2)
        with pytest.raises(DataError, match="VOLUME_DE_OUTRO_PROJETO"):
            collect(db, read, send, lambda: now[0], TICKET)


def test_incomplete_page_does_not_advance_and_keeps_confirmed_ticket():
    db = sqlite3.connect(":memory:")
    initialize(db)

    def broken(start, end):
        if start <= NOW <= end:
            yield [event()]
        raise httpx.ReadTimeout("simulada")

    def send(body):
        return {"estado": "CONFIRMADO", "recibo": str(uuid4()), "recebido_em": iso(NOW)}

    result = collect(db, broken, send, lambda: NOW, PROJECT)
    assert result["estado"] == "parcial" and result["entregues"] == 1
    assert db.execute("select valor from controle where chave='continuo'").fetchone()[
        0
    ] == iso(NOW - timedelta(minutes=15))
    assert not any(
        k in json.dumps(result) for k in (TICKET, "conversation_uuid", "tool_result")
    )


def test_sweep_restarts_after_reaching_the_recent_window():
    db = sqlite3.connect(":memory:")
    initialize(db)
    dates = []

    def read(start, end):
        dates.append((start, end))
        return [[]]

    collect(db, read, None, lambda: NOW, PROJECT)
    db.execute(
        "update controle set valor=? where chave='revisita'",
        (iso(NOW - timedelta(minutes=16)),),
    )
    collect(db, read, None, lambda: NOW, PROJECT)
    now = NOW + timedelta(minutes=1)
    collect(db, read, None, lambda: now, PROJECT)
    assert dates[-2][0] <= NOW - timedelta(days=1)


def test_service_auth_and_overlapping_tick(tmp_path, monkeypatch):
    import fcntl

    from fastapi.testclient import TestClient
    from nexoflow_hub import weni_datalake_service as service

    for index, name in enumerate(
        (
            "DATALAKE_N8N_TOKEN_FILE",
            "DATALAKE_FLOWS_TOKEN_FILE",
            "DATALAKE_RECEPTOR_TOKEN_FILE",
        ),
        1,
    ):
        path = tmp_path / name
        path.write_text(str(index) * 36)
        monkeypatch.setenv(name, str(path))
    monkeypatch.setenv("HUB_AMBIENTE", "homologacao")
    monkeypatch.setenv("HUB_ESCRITA_REAL", "false")
    monkeypatch.setenv("DATALAKE_FARMA_PROJECT_UUID", PROJECT)
    monkeypatch.setenv("DATALAKE_EGRESS_PROXY", "http://proxy.invalid")
    monkeypatch.setattr(service, "STATE", tmp_path)
    client = TestClient(service.create_app())
    route = "/v1/datalake/transferencias"
    assert client.post(route).status_code == 401
    with (tmp_path / "coleta.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert (
            client.post(route, headers={"Authorization": "Bearer " + "1" * 36}).json()[
                "estado"
            ]
            == "em_andamento"
        )
    calls = []
    real_client = httpx.Client

    def rate_limited(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "600"})

    monkeypatch.setattr(
        service.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(rate_limited)),
    )
    headers = {"Authorization": "Bearer " + "1" * 36}
    headers["X-N8N-Execution-Id"] = "1234"
    response = client.post(route, headers=headers)
    assert response.status_code == 200
    with sqlite3.connect(tmp_path / "coleta.sqlite3") as db:
        (reasons,) = db.execute("SELECT motivos FROM falhas_execucao WHERE execucao=?", ("1234",)).fetchone()
        assert {"WENI_CONSULTA_PROJETO", "WENI_HTTP_429"} <= set(json.loads(reasons))
    assert "WENI_LIMITE_DE_CONSULTAS" in response.json()["motivos"]
    response = client.post(route, headers=headers)
    assert "WENI_AGUARDANDO_RETRY_AFTER" in response.json()["motivos"]
    assert calls == ["/api/v2/org.json"]
    monkeypatch.setenv("HUB_AMBIENTE", "producao")
    with pytest.raises(ValueError, match="HOMOLOGACAO_OBRIGATORIA"):
        service.create_app()


def test_postgres_receiver_confirms_only_one_row_on_replay(tmp_path):
    import os
    from contextlib import contextmanager

    import psycopg
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from nexoflow_hub.weni_events import register_webhook
    from psycopg.rows import dict_row

    dsn = os.getenv("DATALAKE_TEST_DSN")
    if not dsn:
        pytest.skip("requer receptor PostgreSQL descartável migrado")

    class Isolated:
        @contextmanager
        def connect(self):
            with psycopg.connect(dsn, row_factory=dict_row) as conn:
                assert (
                    conn.execute(
                        "SELECT current_setting('nexoflow.test_instance',true) AS marca"
                    ).fetchone()["marca"]
                    == "isolated_synthetic_only"
                )
                yield conn

    store = Isolated()
    api = FastAPI()
    token = "w" * 40
    register_webhook(api, store, token)
    client = TestClient(api)
    ticket_id = str(uuid4())
    row = event(NOW, ticket_id)
    seen = []

    def send(payload):
        response = client.post(
            "/v1/webhooks/weni/farma",
            json=payload,
            headers={"Authorization": "Bearer " + token},
        )
        assert response.status_code == 200
        seen.append(response.json())
        if len(seen) == 1:
            raise httpx.ReadTimeout("simulada")
        return seen[-1]

    def read(start, end):
        return [[row, row]] if start <= NOW <= end else [[]]

    with sqlite3.connect(tmp_path / "tickets.sqlite3") as db:
        initialize(db)
        assert collect(db, read, send, lambda: NOW, PROJECT)["estado"] == "parcial"
        assert collect(db, read, send, lambda: NOW, PROJECT)["estado"] == "confirmado"
        assert len(seen) == 2 and seen[0] == seen[1]
    with store.connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) n FROM hub.eventos_weni WHERE segmento='FARMA' AND evento_id=%s",
                (ticket_id,),
            ).fetchone()["n"]
            == 1
        )
        conn.execute(
            "DELETE FROM hub.eventos_weni WHERE segmento='FARMA' AND evento_id=%s",
            (ticket_id,),
        )


def test_bad_record_keeps_healthy_tickets_and_interval_can_be_rechecked():
    db = sqlite3.connect(":memory:")
    initialize(db)
    now = [NOW]
    broken = [True]

    def read(start, end):
        if not start <= NOW <= end:
            return [[]]
        bad = event()
        if broken[0]:
            bad["metadata"]["tool_result"]["result"] = (
                "Ticket created successfully! Response: {}"
            )
        return [[bad, event()]]

    def send(body):
        return {
            "estado": "CONFIRMADO",
            "recibo": str(uuid4()),
            "recebido_em": iso(now[0]),
        }

    original = collect(db, read, send, lambda: now[0], PROJECT)
    assert original["estado"] == "parcial" and original["entregues"] == 1
    assert original["janelas_para_reconferir"] == 1
    assert db.execute("select valor from controle where chave='continuo'").fetchone()[
        0
    ] == iso(NOW - timedelta(minutes=15))
    broken[0] = False
    now[0] += timedelta(minutes=16)
    result = collect(db, read, send, lambda: now[0], PROJECT)
    assert result["leitura_continua_ate"] == iso(NOW)
    assert result["janelas_para_reconferir"] == 0
    now[0] += timedelta(minutes=5)
    result = collect(db, read, send, lambda: now[0], PROJECT)
    assert result["estado"] == "confirmado" and result["janelas_para_reconferir"] == 0
    assert db.execute("select count(*) from tickets").fetchone() == (1,)


def test_deep_replay_after_two_weeks_and_retention_preserves_receipts():
    from nexoflow_hub.weni_datalake import maintain, record_errors

    db = sqlite3.connect(":memory:")
    initialize(db)
    old = NOW - timedelta(days=14)
    db.execute("insert into controle values('revisita_longa',?)", (iso(old),))
    sends = []

    def read(start, end):
        return [[event(old)]] if start <= old <= end else [[]]

    def send(body):
        sends.append(body)
        return {"estado": "CONFIRMADO", "recibo": TICKET, "recebido_em": iso(NOW)}

    collect(db, read, send, lambda: NOW, PROJECT)
    assert len(sends) == 1 and sends[0]["ocorrido_em"] == iso(old)
    record_errors(db, NOW, ["FALHA_TESTE"])
    record_errors(db, NOW + timedelta(days=1), ["FALHA_TESTE"])
    pending = (iso(old), iso(old + timedelta(hours=1)), iso(NOW + timedelta(days=31)))
    db.execute("insert into revisoes values(?,?,?)", pending)
    maintain(db, NOW + timedelta(days=30))
    assert db.execute("select total from incidentes").fetchall() == [(1,)]
    assert db.execute(
        "select ocorrido,recibo,recebido,visto,tentado from tickets"
    ).fetchone() == (
        iso(old),
        TICKET,
        iso(NOW),
        "",
        None,
    )
    assert db.execute("select * from revisoes").fetchone() == pending
    assert db.execute(
        "select valor from controle where chave='continuo'"
    ).fetchone() == (iso(NOW),)
    db.execute("update controle set valor=? where chave='revisita_longa'", (iso(old),))
    collect(db, read, send, lambda: NOW + timedelta(days=30), PROJECT)
    assert len(sends) == 1


def test_workflow_five_minutes_private_and_inactive_on_import():
    from pathlib import Path

    workflow = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "n8n"
            / "transferencias-datalake-farma-hml.json"
        ).read_text()
    )
    (schedule,) = [
        node for node in workflow["nodes"] if node["type"].endswith("scheduleTrigger")
    ]
    assert schedule["parameters"]["rule"]["interval"] == [
        {"field": "minutes", "minutesInterval": 5}
    ]
    assert workflow["settings"]["timezone"] == "America/Belem"
    assert workflow["settings"]["saveDataSuccessExecution"] == "none"
    assert not workflow["settings"]["saveManualExecutions"]
    assert workflow["active"] is False
    gate = next(node for node in workflow["nodes"] if node["type"].endswith(".if"))
    condition = gate["parameters"]["conditions"]["conditions"][0]
    assert "alerta_persistente === true" in condition["leftValue"]
    on_alert, otherwise = workflow["connections"][gate["name"]]["main"]
    assert not otherwise
    assert any(
        node["name"] == on_alert[0]["node"] and node["type"].endswith("stopAndError")
        for node in workflow["nodes"]
    )


def test_read_model_orders_before_and_after_capture():
    import os
    from pathlib import Path

    import psycopg

    dsn = os.getenv("DATALAKE_TEST_DSN")
    if not dsn:
        pytest.skip("requer PostgreSQL descartável migrado")
    script = (
        Path(__file__).resolve().parents[1] / "conciliar-transferencias-farma-hml.sql"
    ).read_text()
    receipt_id, known_ticket, revision = uuid4(), uuid4(), uuid4()
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT current_setting('nexoflow.test_instance',true)"
        ).fetchone() == ("isolated_synthetic_only",)
        # Executar todo o ensaio sob rollback, incluindo os objetos de teste.
        conn.execute("""CREATE TABLE hub.pedidos_farma_confirmados_para_conciliar (
            revisao uuid not null, pedido_chave text not null, emissao timestamptz, ticket_uuid uuid)""")
        conn.execute(script.split("BEGIN;", 1)[1].removesuffix("COMMIT;\n"))

        def insert(key, moment, ident):
            conn.execute(
                "insert into hub.pedidos_farma_confirmados_para_conciliar values(%s,%s,%s,%s)",
                (revision, key, moment, ident),
            )

        def states():
            return dict(
                conn.execute(
                    "select pedido_chave,situacao from hub.conciliacao_transferencias_farma"
                )
            )

        insert("a", NOW + timedelta(seconds=10), known_ticket)
        assert states() == {"a": "Aguardando transferência"}
        conn.execute(
            """insert into hub.eventos_weni(segmento,evento_id,tipo,ocorrido_em,recebido_em,recibo)
                    values('FARMA',%s,'atendimento_transferido',%s,%s,%s)""",
            (known_ticket, NOW, NOW + timedelta(hours=4), receipt_id),
        )
        insert("b", NOW, known_ticket)
        insert("b", NOW, known_ticket)
        insert("c", NOW - timedelta(microseconds=1), known_ticket)
        insert("d", NOW, None)
        insert("e", NOW, known_ticket)
        insert("e", NOW, uuid4())
        insert("f", None, known_ticket)
        insert("g", None, None)
        assert states() == {
            "a": "Conciliado",
            "b": "Conciliado",
            "c": "Pedido anterior à transferência",
            "d": "Vínculo com atendimento pendente",
            "e": "Evidência divergente",
            "f": "Vínculo com atendimento pendente",
            "g": "Vínculo com atendimento pendente",
        }
        conn.rollback()


@pytest.mark.parametrize("failure,reason", [("http","WENI_HTTP_503"),("timeout","WENI_TIMEOUT")])
def test_recheck_distinguishes_http_and_timeout_without_payload(failure, reason):
    with sqlite3.connect(":memory:") as db:
        initialize(db)
        def read(start, end):
            req = httpx.Request("GET","https://flows.weni.ai/api/v2/events.json?cursor=private")
            if failure == "timeout":
                raise httpx.ReadTimeout("private", request=req)
            httpx.Response(503,request=req).raise_for_status()
        result = collect(db, read, lambda _: None, lambda: NOW, PROJECT)
        assert {reason, "WENI_CONSULTA_EVENTOS"} <= set(result["motivos"])
        assert "private" not in str(result) and result["janelas_para_reconferir"] > 0
        assert result["confirmado_hub_ate"] is None


@pytest.mark.parametrize(("failure", "reason"), [
    (401, "RECEPTOR_HTTP_401"),
    (409, "RECEPTOR_HTTP_409"),
    (503, "RECEPTOR_HTTP_503"),
    ("timeout", "RECEPTOR_TIMEOUT"),
    ("connection", "RECEPTOR_TRANSPORTE"),
    ("json", "RECEPTOR_JSON_INVALIDO"),
    ("state", "RECEPTOR_RECIBO_NAO_CONFIRMADO"),
    ("uuid", "RECEPTOR_UUID_INVALIDO"),
    ("time", "RECEPTOR_HORARIO_INVALIDO"),
])
def test_delivery_failure_then_replay(failure, reason):
    req = httpx.Request("POST", "http://hub.invalid/v1/webhooks/weni/farma")
    confirmed = {"estado": "CONFIRMADO", "recibo": str(uuid4()), "recebido_em": iso(NOW)}
    attempts = []

    def read(start, end):
        return [[event()]] if start <= NOW <= end else [[]]

    def send(item):
        attempts.append(item.copy())
        if len(attempts) > 1:
            return confirmed
        if isinstance(failure, int):
            httpx.Response(failure, request=req, text="privado").raise_for_status()
        if failure == "connection":
            raise httpx.ConnectError("privado", request=req)
        if failure == "timeout":
            raise httpx.ReadTimeout("privado", request=req)
        if failure == "json":
            return json.loads("privado")
        field = {"state": "estado", "uuid": "recibo", "time": "recebido_em"}[failure]
        return confirmed | {field: "privado"}

    with sqlite3.connect(":memory:") as db:
        initialize(db)
        result = collect(db, read, send, lambda: NOW, PROJECT)
        assert {reason, "ENTREGA_SEM_CONFIRMACAO"} <= set(result["motivos"])
        assert result["entregas_pendentes"] == 1 and result["janelas_para_reconferir"] == 0
        assert "privado" not in str(result) and TICKET not in str(result)
        recovered = collect(db, read, send, lambda: NOW + timedelta(minutes=5), PROJECT)
        assert recovered["entregues"] == 1 and recovered["entregas_pendentes"] == 0
        assert attempts[0] == attempts[1] and len(attempts) == 2
        assert db.execute("SELECT recibo FROM tickets").fetchall() == [(confirmed["recibo"],)]
