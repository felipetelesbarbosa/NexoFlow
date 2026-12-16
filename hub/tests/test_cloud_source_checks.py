from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from nexoflow_hub.cloud_source_checks import (
    analytics,
    hourly_analytics,
    meta_observation,
)
from nexoflow_hub.history import SyntheticHistorySource
from nexoflow_hub.real_read_probe import ACCOUNT
from nexoflow_hub.real_read_transport import ProbePending

from order_history import HistoryQuery


def test_history_retains_confirmed_page_after_interruption(tmp_path: Path):
    query = HistoryQuery("FARMA", "2026-11-07", "2026-11-07", 1)
    synthetic = SyntheticHistorySource(2)
    calls = []
    broken = True

    class Source:
        def get_pedidos_history(self, q, page):
            calls.append(page)
            if page == 2 and broken:
                raise TimeoutError
            payload = synthetic.get_pedidos_history(q, page)
            payload["pedidos"][0]["capa"]["frete"] = "1.75"
            return payload

    path = tmp_path / "history.sqlite3"
    with pytest.raises(TimeoutError):
        analytics(query, Source(), path, query.end_at)
    broken = False
    result = analytics(query, Source(), path, query.end_at)
    assert calls == [1, 2, 2]
    assert result["paginacao_completa"]
    assert result["contagens"] == {"valido": 2}
    assert result["receita_produtos_centavos"] == 16000
    assert result["frete_centavos"] == 350
    assert result["receita_valida_centavos"] == 16350
    assert not result["publicado"]


def test_meta_preserves_missing_metrics_and_refuses_duplicates():
    day = date(2026, 11, 7)

    class Meta:
        repeated = False

        def account_details(self, account):
            return {"account_id": ACCOUNT, "currency": "BRL"}

        def daily_insights(self, account, start, end, *, pages):
            assert pages is None
            row = {
                "account_id": account,
                "ad_id": "1",
                "date_start": start,
                "date_stop": end,
                "spend": "8.00",
            }
            return {
                "dados": [row] * (2 if self.repeated else 1),
                "parcial": False,
                "time_increment": 1,
                "attribution": {"action_report_time": "impression"},
            }

    source = Meta()
    result = meta_observation(source, day, day)
    assert result["investimento_observado_brl"] == "8.00"
    assert result["conversas_observadas"] is None
    assert result["roas"] is None and result["cac"] is None
    assert not result["publicado"]
    source.repeated = True
    with pytest.raises(ProbePending, match="GRAO_META_DIVERGENTE"):
        meta_observation(source, day, day)


def test_hourly_analytics_uses_original_cursor_across_midnight(tmp_path):
    synthetic = SyntheticHistorySource(26)
    calls = []
    broken = True

    class Source:
        def get_pedidos_history(self, query, page):
            calls.append((query.start, query.end, page))
            if page == 2 and broken:
                raise TimeoutError
            return synthetic.get_pedidos_history(query, page)

    last = tmp_path / "analytics-ultima-leitura.sqlite3"
    now = datetime.fromisoformat("2026-12-01T23:35:00-03:00")
    interrupted = hourly_analytics(Source(), tmp_path, now)
    assert interrupted["estado"] == "parcial" and interrupted["proxima_pagina"] == 2
    assert not last.exists()
    broken = False
    completed = hourly_analytics(Source(), tmp_path, now + timedelta(hours=1))
    assert completed["estado"] == "leitura_concluida" and completed["recebidos"] == 26
    assert calls == [("2026-11-30", "2026-12-01", page) for page in (1, 2, 2)]
    previous = last.read_bytes()

    broken = True
    following = hourly_analytics(Source(), tmp_path, now + timedelta(hours=2))
    assert following["estado"] == "parcial" and following["fim"] == "2026-12-02"
    assert last.read_bytes() == previous


def test_prod_hourly_sources_protect_credentials_and_keep_meta_commercial_pending(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from fastapi.testclient import TestClient
    from nexoflow_hub import cloud_source_checks

    monkeypatch.setenv("HUB_ANALYTICS_RECORTE_EM_ESPERA", "configuracao-invalida")

    def require_prod(*, production):
        assert production is True

    monkeypatch.setattr(cloud_source_checks, "PRODUCTION_STATE", tmp_path)
    monkeypatch.setattr(cloud_source_checks, "require_scope", require_prod)
    tokens = {"HUB_ANALYTICS_PROD_TRIGGER_FILE": "a" * 32, "HUB_META_PROD_TRIGGER_FILE": "m" * 32}
    monkeypatch.setattr(cloud_source_checks, "private_token", tokens.__getitem__)

    @contextmanager
    def meta_source(**kwargs):
        assert kwargs["production"] is True and kwargs["deadline"] > 0
        yield object()

    monkeypatch.setattr(cloud_source_checks, "meta_client_from_worker", meta_source)
    monkeypatch.setattr(cloud_source_checks, "meta_observation", lambda *_: {"linhas_observadas": 20, "cac": None})
    with TestClient(cloud_source_checks.create_sources_prod_app()) as client:
        endpoint = "/v1/farma/meta/horario"
        headers = {"X-N8N-Execution-Id": "1841", "Authorization": "Bearer " + "a" * 32}
        assert client.post(endpoint, headers=headers).status_code == 401
        headers["Authorization"] = "Bearer " + "m" * 32
        response = client.post(endpoint, headers=headers)
        assert response.status_code == 200
        report = response.json()
        assert report["publicado"] is False and report["execucao_n8n"] == "1841"
        assert report["leitura_midia"] == "concluida" and report["estado"] == "parcial"
        assert report["motivo"] == "ATRIBUICAO_FARMA_E_CAC_PENDENTES"
        assert client.post("/v1/farma/meta/validar-atribuicao", headers=headers).status_code == 404


def test_hourly_attempts_available_by_execution_and_receipt(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from nexoflow_hub import cloud_source_checks as checks

    monkeypatch.setattr(checks, "require_scope", lambda **k: None)
    monkeypatch.setattr(checks, "PRODUCTION_STATE", tmp_path)
    monkeypatch.setattr(checks, "private_token", lambda variable: variable * 3)
    client = TestClient(checks.create_sources_prod_app())
    for stage in ("analytics", "meta"):
        token = f"HUB_{stage.upper()}_PROD_TRIGGER_FILE" * 3
        headers = {"Authorization": "Bearer " + token, "X-N8N-Execution-Id": "10"}
        route = f"/v1/farma/{stage}"
        first = client.post(route + "/horario", headers=headers).json()
        assert first["estado"] == "parcial"
        assert client.post(route + "/horario", headers=headers).json() == first
        headers["X-N8N-Execution-Id"] = "11"
        second = client.post(route + "/horario", headers=headers).json()
        assert first["recibo"] != second["recibo"]
        for key in ("10", first["recibo"]):
            assert client.get(route + "/recibos/" + key, headers=headers).json() == first
        assert client.get(route + "/recibos/10").status_code == 401


def test_commercial_events_read_flat_pages_and_official_cursor_before_confirming():
    from types import SimpleNamespace

    from nexoflow_hub.commercial_feed import FlowsEvents

    class Session:
        def __init__(self, bodies):
            self.bodies = iter(bodies)
            self.offsets = []

        def get(self, url, *, params, **kwargs):
            self.offsets.append(params["offset"] if params else None)
            return SimpleNamespace(json=lambda: next(self.bodies), status_code=200)

    clock = datetime.fromisoformat("2026-12-01T00:00:00-03:00")
    for bodies, offsets in [([[{"i": 1}], [{"i": 2}], []], [0, 1, 2]),
                            ([{"results": [{"i": 1}], "next": "?cursor=2"},
                              {"results": [{"i": 2}], "next": None}], [0, None])]:
        session = Session(bodies)
        assert list(FlowsEvents(session).list_ctwa_events(after=clock, before=clock)) == [{"i": 1}, {"i": 2}]
        assert session.offsets == offsets
    session = Session([{"results": [], "next": "/api/v2/org.json"}])
    with pytest.raises(ProbePending, match="CURSOR_WENI_INVALIDO"):
        list(FlowsEvents(session).list_ctwa_events(after=clock, before=clock))
    assert session.offsets == [0]


def test_weni_retries_the_interrupted_page_only():
    from types import SimpleNamespace
    from unittest.mock import Mock

    import requests
    from nexoflow_hub.commercial_feed import FlowsEvents
    from urllib3.exceptions import ReadTimeoutError

    clock = datetime.fromisoformat("2026-12-01T00:00:00-03:00")
    url = FlowsEvents.url + "?cursor=next"
    first = SimpleNamespace(status_code=200, json=lambda: {"results": [{"i": 1}], "next": url})
    last = SimpleNamespace(status_code=200, json=lambda: {"results": [{"i": 2}], "next": None})
    timeout = requests.ConnectionError(ReadTimeoutError(None, "", "timeout"))
    session = Mock()
    session.get.side_effect = [first, timeout, last]
    assert list(FlowsEvents(session).list_ctwa_events(after=clock, before=clock)) == [{"i": 1}, {"i": 2}]
    assert [c.args[0] for c in session.get.call_args_list] == [FlowsEvents.url, url, url]
    session.get.side_effect = [first, requests.Timeout(), requests.Timeout()]
    with pytest.raises(ProbePending, match="^WENI_EVENTOS_TIMEOUT$"):
        list(FlowsEvents(session).list_ctwa_events(after=clock, before=clock))


def test_published_signatures_preserve_multiplicity_and_classify_link_changes():
    from collections import Counter
    from decimal import Decimal

    from nexoflow_hub.commercial_feed import compare_signatures

    key = ("ad", "2026-11-01", "2026-11-02", Decimal("149.00"))
    direct, later = (*key, "direto"), (*key, "posterior")
    result = compare_signatures(
        Counter({direct: 3}), Counter({direct: 1, later: 1}), {key[:2]: {"identidade", "ctwa"}}
    )
    assert result == {
        "por_vinculo": {
            "ready": {"direto": {"quantidade": 3, "receita_centavos": 44700}},
            "replay": {"direto": {"quantidade": 1, "receita_centavos": 14900},
                       "posterior": {"quantidade": 1, "receita_centavos": 14900}},
        },
        "somente_ready": {"quantidade": 1, "receita_centavos": 14900},
        "somente_replay": {"quantidade": 0, "receita_centavos": 0},
        "somente_vinculo_divergente": {"quantidade": 1, "receita_centavos": 14900},
        "etapa_observada_na_coorte_das_ausencias": {"identidade": 1},
    }


def test_classification_checkpoint_is_bound_to_revision_cut_and_ctwa_and_expires(tmp_path, monkeypatch):
    import sqlite3
    import sys
    from contextlib import closing

    import synthetic_settings
    from nexoflow_hub.classification_checkpoint import ClassificationCheckpoint

    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    scope = {"revisao": "r1", "corte": "c1"}
    events = {"e": {"ad_id": "a"}}
    checkpoint = ClassificationCheckpoint(tmp_path, scope, events)
    checkpoint.save(0, ())
    assert ClassificationCheckpoint(tmp_path, scope, events).read(0) == ()
    for change in ({"revisao": "r2"}, {"corte": "c2"}):
        assert ClassificationCheckpoint(tmp_path, scope | change, events).read(0) is None
    assert ClassificationCheckpoint(tmp_path, scope, {"f": {"ad_id": "a"}}).read(0) is None
    with closing(sqlite3.connect(checkpoint.path)) as db, db:
        db.execute("UPDATE classificacoes SET criado=unixepoch()-86400")
    assert ClassificationCheckpoint(tmp_path, scope, events).read(0) is None


def test_analytics_partial_receipt_records_only_observed_status_and_retries(tmp_path, monkeypatch):
    import sys
    from contextlib import contextmanager

    import synthetic_settings
    from fastapi.testclient import TestClient
    from nexoflow_hub import cloud_source_checks as checks

    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    from farmalider_client import FarmaliderError

    monkeypatch.setattr(checks, "require_scope", lambda **_: None)
    monkeypatch.setattr(checks, "PRODUCTION_STATE", tmp_path)
    monkeypatch.setattr(checks, "private_token", lambda name: name[4] * 32)
    errors = iter([FarmaliderError("private body", http_origem=500, tentativas=4),
                   TimeoutError("previous call had HTTP 500")])

    class Source:
        def get_pedidos_history(self, query, page):
            assert page == 1
            raise next(errors)

    @contextmanager
    def source(**kwargs):
        yield Source()

    monkeypatch.setattr(checks, "farmalider_client_from_worker", source)
    route = "/v1/farma/analytics"
    with TestClient(checks.create_sources_prod_app()) as client:
        headers = {"Authorization": "Bearer " + "A" * 32, "X-N8N-Execution-Id": "10"}
        first = client.post(route + "/horario", headers=headers).json()
        assert (first["estado"], first["motivo"], first["http_origem"], first["tentativas_na_pagina"]) == (
            "parcial", "FARMALIDER_HTTP_500", 500, 4)
        headers["X-N8N-Execution-Id"] = "11"
        second = client.post(route + "/horario", headers=headers).json()
        assert second["motivo"] == "FONTE_ANALYTICS_NAO_CONFIRMADA" and "http_origem" not in second
        assert first["proxima_pagina"] == second["proxima_pagina"] == 1
        assert all(first[k] == second[k] for k in ("inicio", "fim"))
        for key in ("10", first["recibo"]):
            saved = client.get(route + "/recibos/" + key, headers=headers)
            assert saved.json() == first and "private body" not in saved.text


def test_analytics_standby_parks_original_cursor_and_keeps_current_snapshot(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from fastapi.testclient import TestClient
    from nexoflow_hub import cloud_source_checks as checks

    now = datetime.fromisoformat("2020-12-02T07:40:00-03:00")
    hold = checks.Period(inicio=date(2020, 12, 1), fim=date(2020, 12, 2))
    broken = True
    calls = []
    synthetic = SyntheticHistorySource(26)

    class Source:
        def get_pedidos_history(self, query, page):
            calls.append((query.start, query.end, page))
            if broken and page == 2:
                raise TimeoutError
            return synthetic.get_pedidos_history(query, page)

    @contextmanager
    def client_source(**kwargs):
        yield Source()

    class Clock:
        fromisoformat = staticmethod(datetime.fromisoformat)

        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(checks, "datetime", Clock)
    monkeypatch.setattr(checks, "require_scope", lambda **kwargs: None)
    monkeypatch.setattr(checks, "PRODUCTION_STATE", tmp_path)
    monkeypatch.setattr(checks, "farmalider_client_from_worker", client_source)
    monkeypatch.setattr(checks, "private_token", lambda variable: variable * 3)
    assert hourly_analytics(Source(), tmp_path, now)["proxima_pagina"] == 2
    monkeypatch.setenv("HUB_ANALYTICS_RECORTE_EM_ESPERA", "2020-12-01/2020-12-02")
    client = TestClient(checks.create_sources_prod_app())
    route = "/v1/farma/analytics/horario"
    headers = {"Authorization": "Bearer " + "HUB_ANALYTICS_PROD_TRIGGER_FILE" * 3}

    def run(execution, **kwargs):
        return client.post(route, headers=headers | {"X-N8N-Execution-Id": str(execution)}, **kwargs).json()

    held = run(1)
    assert held["motivo"] == "RECORTE_ANALYTICS_EM_ESPERA"
    assert held["tentativas_na_pagina"] == 0
    assert run(1) == held
    assert len(calls) == 2
    broken = False
    now += timedelta(days=1)
    current = run(2)
    assert current["estado"] == "leitura_concluida", current
    assert calls[-2:] == [("2020-12-03", "2020-12-03", p) for p in (1, 2)]
    snapshot = tmp_path / "analytics-ultima-leitura.sqlite3"
    latest = tmp_path / "analytics-ultima-leitura.json"
    before = (snapshot.read_bytes(), latest.read_bytes())
    recovered = run(3, json=hold.model_dump(mode="json"))
    assert recovered["reconferencia_em_espera"] and recovered["recebidos"] == 26
    assert calls[-1] == ("2020-12-01", "2020-12-02", 2) and len(calls) == 5
    assert (snapshot.read_bytes(), latest.read_bytes()) == before
    assert run(3, json=hold.model_dump(mode="json")) == recovered
    unavailable = run(4, json={"inicio": "2020-11-01", "fim": "2020-11-02"})
    assert unavailable["motivo"] == "RECORTE_ARQUIVADO_INDISPONIVEL"
    assert calls[-1][2] == 2 and len(calls) == 5
    assert client.get("/v1/farma/analytics/recibos/1", headers=headers).json() == held


def test_analytics_standby_preserves_unrelated_pending_and_recovers_interrupted_move(tmp_path):
    import json

    from nexoflow_hub import cloud_source_checks as checks

    now = datetime.fromisoformat("2020-12-03T07:35:00-03:00")
    hold = checks.Period(inicio=date(2020, 12, 1), fim=date(2020, 12, 2))
    marker = tmp_path / "analytics-recorte-pendente.json"
    other = {"inicio": "2020-11-29", "fim": "2020-11-30"}
    marker.write_text(json.dumps(other))
    assert checks.schedule_analytics_scope(tmp_path, now, hold) == (other, False)
    marker.write_text(hold.model_dump_json())
    archive = checks.analytics_standby(tmp_path, hold)
    archive.mkdir()
    parked = archive / "analytics-pendente.sqlite3"
    parked.write_bytes(b"checkpoint-already-moved")
    scope, waiting = checks.schedule_analytics_scope(tmp_path, now, hold)
    assert not waiting and scope["inicio"] == "2020-12-03"
    assert parked.read_bytes() == b"checkpoint-already-moved"
    assert json.loads((archive / marker.name).read_text()) == hold.model_dump(mode="json")


def test_analytics_data_bloqueada_nao_impede_retomada_de_outros_dias(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from fastapi.testclient import TestClient
    from nexoflow_hub import cloud_source_checks as checks

    now = datetime.fromisoformat("2026-12-15T18:35:00-03:00")
    calls = []
    synthetic = SyntheticHistorySource(26)
    interrupted = True

    class Source:
        def get_pedidos_history(self, query, page):
            nonlocal interrupted
            calls.append((query.start, query.end, page))
            if query.start == "2026-12-03":
                failure = RuntimeError()
                failure.http_origem = 500
                raise failure
            if page == 2 and interrupted:
                interrupted = False
                raise TimeoutError()
            return synthetic.get_pedidos_history(query, page)

    @contextmanager
    def source(**kwargs):
        yield Source()

    class Clock:
        fromisoformat = staticmethod(datetime.fromisoformat)

        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(checks, "datetime", Clock)
    monkeypatch.setattr(checks, "require_scope", lambda **kwargs: None)
    monkeypatch.setattr(checks, "PRODUCTION_STATE", tmp_path)
    monkeypatch.setattr(checks, "farmalider_client_from_worker", source)
    monkeypatch.setattr(checks, "private_token", lambda variable: variable * 3)
    monkeypatch.setenv("HUB_ANALYTICS_RECORTE_EM_ESPERA", "2026-12-01/2026-12-02")
    original = {"inicio": "2026-12-03", "fim": "2026-12-03"}
    checks.receipt(original, tmp_path / "analytics-recorte-pendente.json")
    latest = tmp_path / "analytics-ultima-leitura.sqlite3"
    latest.write_bytes(b"snapshot-integro")

    def run(n):
        with TestClient(checks.create_sources_prod_app()) as client:
            return client.post("/v1/farma/analytics/horario", headers={
                "Authorization": "Bearer " + "HUB_ANALYTICS_PROD_TRIGGER_FILE"*3,
                "X-N8N-Execution-Id": str(n),
            }).json()

    assert run(1)["http_origem"] == 500
    before = (tmp_path / "analytics-pendente.sqlite3").read_bytes()
    now += timedelta(hours=1)
    second = run(2)
    assert second["inicio"] == second["fim"] == "2026-12-14"
    assert second["proxima_pagina"] == 2
    assert run(2) == second and len(calls) == 3
    assert before == (tmp_path / "analytics-pendente.sqlite3").read_bytes()
    now += timedelta(hours=1)
    assert run(3)["inicio"] == "2026-12-03"
    now += timedelta(hours=1)
    done = run(4)
    assert done["inicio"] == "2026-12-13" and done["dia_confirmado"]
    assert done["estado"] == "parcial" and done["recorte_principal_pendente"]
    assert run(4) == done
    assert latest.read_bytes() == b"snapshot-integro"
    assert not (tmp_path / "analytics-ultima-leitura.json").exists()
    assert len(calls) == 6


def test_analytics_fila_reabre_mesma_pagina_e_protege_espera(tmp_path):
    import json

    from nexoflow_hub import analytics_rotation as queue
    from nexoflow_hub import cloud_source_checks as checks

    now = datetime.fromisoformat("2026-12-15T19:35:00-03:00")
    scope = dict(inicio="2026-12-12", fim="2026-12-12")
    hold = checks.Period(inicio=date(2026,12,13), fim=date(2026,12,13))
    marker = tmp_path / "analytics-ultima-tentativa.json"
    checks.receipt({"http_origem":429}, marker)
    assert queue.select_day(tmp_path,scope,now,hold,checks.receipt) is None
    checks.receipt({"http_origem":500}, marker)
    root,day = queue.select_day(tmp_path,scope,now,hold,checks.receipt)
    assert day["inicio"] == day["fim"] == "2026-12-14"
    assert set(json.loads((tmp_path / queue.QUEUE).read_text())["dias"]) == {"2026-12-14"}
    assert queue.select_day(tmp_path,scope,now+timedelta(hours=1),hold,checks.receipt) is None
    synthetic = SyntheticHistorySource(26)
    calls = []
    class Source:
        def get_pedidos_history(self, query, page):
            calls.append(page)
            if calls == [1,2]:
                raise TimeoutError()
            return synthetic.get_pedidos_history(query, page)
    assert hourly_analytics(Source(), root, now)["proxima_pagina"] == 2
    root2,day2 = queue.select_day(tmp_path,scope,now+timedelta(hours=2),hold,checks.receipt)
    assert (root2,day2) == (root,day)
    report = hourly_analytics(Source(), root2, now+timedelta(hours=2))
    assert calls == [1,2,2] and report["estado"] == "leitura_concluida"
    with pytest.raises(ValueError):
        queue.confirm_day(tmp_path,report,checks.receipt)
    queue.confirm_day(tmp_path,report | {"dia_confirmado": True},checks.receipt)
    assert queue.select_day(tmp_path,scope,now,hold,checks.receipt) is None


def test_analytics_cursor_incompativel_permanece_intacto(tmp_path):
    from nexoflow_hub import analytics_rotation as queue
    from nexoflow_hub import cloud_source_checks as checks
    now = datetime.fromisoformat("2026-12-15T19:35:00-03:00")
    scope = dict(inicio="2026-12-03", fim="2026-12-03")
    root = tmp_path / "analytics-dia-2026-12-14"
    root.mkdir()
    cursor = root / "analytics-pendente.sqlite3"
    cursor.write_bytes(b"controle")
    with pytest.raises(ValueError, match="SEM_RECORTE"):
        queue.select_day(tmp_path,scope,now,None,checks.receipt)
    checks.receipt(scope,root / queue.PENDING)
    with pytest.raises(ValueError, match="DIVERGENTE"):
        queue.select_day(tmp_path,scope,now,None,checks.receipt)
    assert cursor.read_bytes() == b"controle"
