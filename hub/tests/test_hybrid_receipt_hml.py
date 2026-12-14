"""Recepção técnica HML sem credenciais, chamadas ou banco persistente."""

import sys
from contextlib import closing, contextmanager

import pytest
import synthetic_settings
from fastapi.testclient import TestClient
from nexoflow_hub import hybrid_service as service
from nexoflow_hub.real_read_transport import ProbePending
from requests.exceptions import ReadTimeout

from farmalider_client import FarmaliderError

BASE = "/v1/farma/hibrido"
TOKEN = "sintetico" * 5
HEADERS = {"Authorization": "Bearer " + TOKEN, "X-N8N-Execution-Id": "120"}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    monkeypatch.setattr(service, "STATE", tmp_path)
    monkeypatch.setattr(service, "REPORT", tmp_path / "resumo.json")
    monkeypatch.setattr(service, "require_scope", lambda: None)
    monkeypatch.setattr(service, "private_token", lambda _: TOKEN)

    @contextmanager
    def fonte(**kw):
        yield None

    monkeypatch.setattr(service, "weni_client_from_worker", fonte)
    monkeypatch.setattr(service, "farmalider_client_from_worker", fonte)
    with TestClient(service.create_app()) as client:
        yield client


@pytest.mark.parametrize(
    "erro,motivo",
    [
        (ProbePending("privado"), "FONTE_INCREMENTAL_NAO_CONFIRMADA"),
        (ReadTimeout("privado"), "FONTE_INCREMENTAL_SEM_RESPOSTA"),
        (FarmaliderError("privado"), "FARMALIDER_CONSULTA_INDISPONIVEL"),
        (ProbePending("FARMALIDER_RETRY_AFTER"), "FARMALIDER_RETRY_AFTER"),
    ],
)
def test_reentrega_sem_nova_consulta(api, monkeypatch, erro, motivo):
    chamadas = []

    def falha(*args, **kw):
        chamadas.append(1)
        raise erro

    monkeypatch.setattr(service, "reconcile_incremental", falha)
    r = api.post(BASE + "/incremental", headers=HEADERS)
    assert r.status_code == 200 and "privado" not in r.text
    parcial = r.json()
    assert parcial["pendencias"] == {motivo: 1}
    assert parcial["estado"] == "parcial" and parcial["publicado"] is False
    assert parcial["ambiente"] == "homologacao" and parcial["execucao_n8n"] == "120"
    assert api.post(BASE + "/incremental", headers=HEADERS).json() == parcial
    assert chamadas == [1]
    assert api.get(BASE + "/recibos/120", headers=HEADERS).json() == [parcial]


def test_recibo_ja_gravado_prevalece_apos_timeout(api, monkeypatch):
    def resposta_perdida(path, weni, farm, now, **kw):
        with closing(service.connect(path)) as db, db:
            service.save_receipt(
                db, "incremental", now, {"estado": "conferido"}, execution_id="120"
            )
        raise ReadTimeout("privado")

    monkeypatch.setattr(service, "reconcile_incremental", resposta_perdida)
    r = api.post(BASE + "/incremental", headers=HEADERS)
    assert r.status_code == 200 and r.json()["estado"] == "conferido"
    assert api.get(BASE + "/recibos/120", headers=HEADERS).json() == [r.json()]


def test_erro_de_integridade_nao_vira_sucesso(api, monkeypatch):
    def invalido(*args, **kw):
        raise ValueError("privado")

    monkeypatch.setattr(service, "reconcile_incremental", invalido)
    r = api.post(BASE + "/incremental", headers=HEADERS)
    assert r.status_code == 503 and "privado" not in r.text
    assert api.get(BASE + "/recibos/120", headers=HEADERS).json() == []


@pytest.mark.parametrize("falha", [ReadTimeout("privado"), ProbePending("privado")])
def test_interrupcao_real_do_iterador_preserva_ticket(
    api, tmp_path, monkeypatch, falha
):
    class Fonte:
        def iter_clientes_segmento(self, segmento):
            assert segmento == "FARMA"
            raise falha

        def metrics_snapshot(self):
            return {"total_requests": 1}

    @contextmanager
    def diretorio(**kwargs):
        yield Fonte()

    monkeypatch.setattr(service, "farmalider_client_from_worker", diretorio)
    with closing(service.connect(tmp_path / "conciliacao.sqlite3")) as db, db:
        db.execute("""INSERT INTO tickets(id,contato,abertura,encerramento) VALUES(
           'teste','sintetico','2020-01-01T10:00:00+00:00','2020-01-01T11:00:00+00:00')""")
    r = api.post(BASE + "/incremental", headers=HEADERS)
    assert r.status_code == 200 and r.json()["estado"] == "parcial"
    assert "privado" not in r.text
    with closing(service.connect(tmp_path / "conciliacao.sqlite3")) as db:
        assert db.execute("SELECT motivo,pedido FROM tickets").fetchall() == [
            ("AGUARDANDO", None)
        ]
        assert db.execute("SELECT count(*) FROM recibos").fetchone() == (1,)
