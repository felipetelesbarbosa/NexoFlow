import sys
from contextlib import nullcontext
from datetime import datetime

import pytest
import synthetic_settings
from fastapi.testclient import TestClient
from nexoflow_hub import cloud_source_checks as checks
from nexoflow_hub.history import SyntheticHistorySource

NOW = datetime.fromisoformat("2026-12-15T18:35:00-03:00")


@pytest.fixture
def error(monkeypatch):
    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    from farmalider_client import FarmaliderError

    return FarmaliderError("private", http_origem=500, tentativas=4)


class Source:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.calls = []

    def get_pedidos_history(self, query, page):
        self.calls.append((query.start, query.api_end, query.limit, page))
        step = next(self.steps)
        if isinstance(step, Exception):
            raise step
        return SyntheticHistorySource(step).get_pedidos_history(query, page)

    def metrics_snapshot(self):
        return dict(
            total_requests=len(self.calls),
            p95_response_ms=1,
            rate_limits=0,
            server_errors=0,
            network_errors=0,
        )


def test_hml_http500_parcial_retomada_apos_reinicio(tmp_path, monkeypatch, error):
    monkeypatch.setattr(checks, "STATE", tmp_path)
    monkeypatch.setattr(checks, "require_scope", lambda: None)
    monkeypatch.setattr(checks, "private_token", lambda key: key * 3)
    source = Source(error, 26, TimeoutError(), 26)
    monkeypatch.setattr(
        checks, "farmalider_client_from_worker", lambda: nullcontext(source)
    )
    body = {"inicio": "2020-11-30", "fim": "2020-12-01"}
    headers = {"Authorization": "Bearer " + "HUB_ANALYTICS_HML_TRIGGER_FILE" * 3}

    def run():
        with TestClient(checks.create_app()) as client:
            response = client.post(
                "/v1/farma/analytics/conferir", json=body, headers=headers
            )
            assert response.status_code == 200 and "private" not in response.text
            return response.json()

    first = run()
    assert first["estado"] == "parcial" and first["http_origem"] == 500
    assert first["proxima_pagina"] == 1 and len(source.calls) == 1
    second = run()
    assert second["estado"] == "parcial" and second["proxima_pagina"] == 2
    assert not (tmp_path / "analytics-ultima-leitura.json").exists()
    assert "http_origem" not in second
    final = run()
    assert final["estado"] == "leitura_concluida" and final["recebidos"] == 26
    assert not final["publicado"]
    assert [(c[2], c[3]) for c in source.calls] == [(500, 1), (25, 1), (25, 2), (25, 2)]
    assert source.calls[1][:2] == ("2020-11-30T00:00:00", "2020-12-01T23:59:59.999999")
    assert source.calls[1][:3] == source.calls[-1][:3]


def test_prod_sem_baixa_por_vazio_apos_falha(tmp_path, error):
    previous = tmp_path / "analytics-ultima-leitura.sqlite3"
    previous.write_bytes(b"ready")
    source = Source(error, 0, 1)
    assert checks.hourly_analytics(source, tmp_path, NOW)["http_origem"] == 500
    retry = checks.hourly_analytics(source, tmp_path, NOW)
    assert retry["estado"] == "parcial" and previous.read_bytes() == b"ready"
    assert "receita_valida_centavos" not in retry
    assert checks.hourly_analytics(source, tmp_path, NOW)["recebidos"] == 1
    assert [call[3] for call in source.calls] == [1, 1, 1]


def test_limite_nao_alterna_e_progresso_vence_falha(tmp_path, error):
    rate = type(error)("private", http_origem=429)
    source = Source(rate, 26, error, 26)
    assert checks.hourly_analytics(source, tmp_path, NOW)["http_origem"] == 429
    assert checks.hourly_analytics(source, tmp_path, NOW)["proxima_pagina"] == 2
    assert checks.hourly_analytics(source, tmp_path, NOW)["recebidos"] == 26
    assert [c[3] for c in source.calls] == [1, 1, 2, 2]
    assert len({c[:3] for c in source.calls}) == 1


def test_nao_recicla_uma_falha_de_autenticacao_como_erro_temporario(tmp_path, error):
    from farmalider_client import FarmaliderAuthError

    query = checks.HistoryQuery("FARMA", "2020-11-30", "2020-12-01", 25)
    source = Source(FarmaliderAuthError("private"), 1)
    with pytest.raises(FarmaliderAuthError):
        checks.read_analytics(query, source, tmp_path / "teste.sqlite3", NOW)
    report = checks.read_analytics(query, source, tmp_path / "teste.sqlite3", NOW)
    assert report["formato_periodo"] == "original"
    assert source.calls[0] == source.calls[1]


def test_cliente_real_timeout_nao_inventa_http(tmp_path, error, monkeypatch):
    from unittest.mock import Mock

    import requests

    import farmalider_client as api

    monkeypatch.setattr(api, "FARMALIDER_MAX_RETRIES", 1)
    session = Mock()
    session.get.side_effect = requests.ReadTimeout("private")
    client = api.FarmaliderClient("synthetic")
    monkeypatch.setattr(client, "_get_session", lambda: session)
    monkeypatch.setattr(
        client, "_request_route", lambda _: ("https://example.invalid", {})
    )
    try:
        result = checks.read_analytics(
            checks.HistoryQuery("FARMA", "2020-11-30", "2020-12-01", 25),
            client,
            tmp_path / "teste.sqlite3",
            NOW,
        )
    finally:
        client.close()
    assert result["estado"] == "parcial"
    assert "http_origem" not in result and result["tentativas_na_pagina"] == 1
    assert session.get.call_count == 1
