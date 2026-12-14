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


def test_503_depois_do_commit_reexporta_sem_repetir_fonte(api, monkeypatch, tmp_path):
    import json

    exportar = service.export_summary
    consultas = []

    def tarefa(path, weni, farm, now, **kw):
        consultas.append(kw["execution_id"])
        with closing(service.connect(path)) as db, db:
            return service.save_receipt(
                db, "incremental", now, {"estado": "conferido"},
                execution_id=kw["execution_id"],
            )

    def falhar(*args):
        raise OSError("privado")

    monkeypatch.setattr(service, "reconcile_incremental", tarefa)
    monkeypatch.setattr(service, "export_summary", falhar)
    rota = BASE + "/incremental"
    resposta = api.post(rota, headers=HEADERS)
    assert resposta.status_code == 503 and "privado" not in resposta.text
    assert not (tmp_path / "resumo.json").exists()
    [gravado] = api.get(BASE + "/recibos/120", headers=HEADERS).json()
    monkeypatch.setattr(service, "export_summary", exportar)
    # Reabrir o volume com outra instância da aplicação.
    with TestClient(service.create_app()) as nova:
        assert nova.post(rota, headers=HEADERS).json() == gravado
        assert nova.get(BASE + "/recibos/120", headers=HEADERS).json() == [gravado]
        resumo = json.loads((tmp_path / "resumo.json").read_text())
        assert resumo["rodadas"]["incremental"]["recibo"] == gravado["recibo"]
        assert consultas == ["120"]
        outra = nova.post(rota, headers={**HEADERS, "X-N8N-Execution-Id": "121"})
        assert outra.status_code == 200 and outra.json()["recibo"] != gravado["recibo"]
        assert consultas == ["120", "121"]


def test_log_estruturado_distingue_origem_commit_e_exportacao(api, monkeypatch, caplog):
    import json
    import sqlite3

    with caplog.at_level("INFO", logger="uvicorn.error.nexoflow.hibrido.incremental"):
        with monkeypatch.context() as m:
            def fonte(*args, **kwargs):
                raise ReadTimeout("privado")

            m.setattr(service, "reconcile_incremental", fonte)
            resposta = api.post(BASE + "/incremental", headers=HEADERS)
            assert resposta.status_code == 200
        headers = HEADERS | {"X-N8N-Execution-Id": "121"}
        with monkeypatch.context() as m:
            def persistencia(*args, **kwargs):
                raise sqlite3.OperationalError("privado")

            m.setattr(service, "save_receipt", persistencia)
            m.setattr(service, "reconcile_incremental", fonte)
            assert api.post(BASE + "/incremental", headers=headers).status_code == 503
            assert api.get(BASE + "/recibos/121", headers=headers).json() == []
        with monkeypatch.context() as m:
            def exportacao(*args, **kwargs):
                raise OSError("privado")

            m.setattr(service, "export_summary", exportacao)
            assert api.post(BASE + "/incremental", headers=HEADERS).status_code == 503

    eventos = [json.loads(r.getMessage()) for r in caplog.records]
    assert "privado" not in caplog.text
    falhas = {(e["execucao_n8n"], e["etapa"], e["classe_falha"], e["recibo_presente"])
              for e in eventos if e["classe_falha"]}
    assert ("120", "consulta_origem", "timeout", False) in falhas
    assert len([e for e in eventos if e["execucao_n8n"] == "120" and e["etapa"] == "consulta_origem"]) == 1
    assert ("121", "persistencia_recibo", "sqlite", False) in falhas
    assert ("120", "exportacao_resumo", "io", True) in falhas
    assert all(type(e["duracao_ms"]) is int and e["duracao_ms"] >= 0 for e in eventos)


def test_sqlite_desfaz_recibo_sem_correlacao(api, tmp_path, caplog):
    import sqlite3

    path = tmp_path / "conciliacao.sqlite3"
    with closing(service.connect(path)) as db, db:
        db.execute("""CREATE TRIGGER falha_antes_commit
                      BEFORE INSERT ON recibos_n8n
                      BEGIN SELECT RAISE(ABORT, 'privado'); END""")
    resposta = api.post(BASE + "/incremental", headers=HEADERS)
    assert resposta.status_code == 503 and "privado" not in resposta.text
    assert api.get(BASE + "/recibos/120", headers=HEADERS).json() == []
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM recibos").fetchone() == (0,)
    assert '"etapa": "persistencia_recibo"' in caplog.text
    assert '"recibo_presente": false' in caplog.text
    assert "privado" not in caplog.text


def test_producao_reentrega_recibo_e_nao_repete_coleta_apos_503(
    tmp_path, monkeypatch, caplog
):
    """A mesma garantia vale para o escritor produtivo, em SQLite descartável."""
    import json
    from contextlib import closing

    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    monkeypatch.setattr(service, "private_token", lambda _: TOKEN)
    consultas = []

    @contextmanager
    def fonte(**kwargs):
        assert kwargs["production"] is True
        consultas.append("fonte")
        yield None

    monkeypatch.setattr(service, "weni_client_from_worker", fonte)
    monkeypatch.setattr(service, "farmalider_client_from_worker", fonte)
    monkeypatch.setattr(
        service, "import_collected_tickets", lambda *_: consultas.append("coleta")
    )
    path = tmp_path / "conciliacao.sqlite3"
    resumo = tmp_path / "resumo.json"
    rota = BASE + "/incremental"
    gravar = service.export_summary

    def simular_fonte(path, *_args, **k):
        assert k["ambiente"] == "producao"
        with closing(service.connect(path)) as db, db:
            return service.save_receipt(
                db, "incremental", _args[-1], {"estado": "conferido"},
                execution_id=k["execution_id"], ambiente="producao",
            )

    def interromper_exportacao(*_):
        raise OSError("privado")

    monkeypatch.setattr(service, "reconcile_incremental", simular_fonte)
    monkeypatch.setattr(service, "export_summary", interromper_exportacao)
    with TestClient(service._create_app("producao", tmp_path, resumo, collector=path)) as api:
        assert api.post(rota, headers=HEADERS).status_code == 503
        [primeiro] = api.get(BASE + "/recibos/120", headers=HEADERS).json()
    monkeypatch.setattr(service, "export_summary", gravar)
    with TestClient(service._create_app("producao", tmp_path, resumo, collector=path)) as api:
        resposta = api.post(rota, headers=HEADERS)
        assert resposta.status_code == 200 and resposta.json() == primeiro
        assert api.get(BASE + "/recibos/120", headers=HEADERS).json() == [primeiro]
    assert consultas == ["coleta", "fonte", "fonte"]
    assert json.loads(resumo.read_text())["rodadas"]["incremental"]["recibo"] == primeiro["recibo"]
    assert '"evento": "farma_incremental_prod"' in caplog.text
    assert '"recibo_presente": true' in caplog.text
    assert "privado" not in caplog.text
