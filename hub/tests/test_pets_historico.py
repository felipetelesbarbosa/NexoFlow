import importlib
from pathlib import Path
from unittest.mock import MagicMock

import pytest

HUB = Path(__file__).resolve().parents[1]


@pytest.fixture
def historico(monkeypatch):
    monkeypatch.setenv("AMBIENTE", "homologacao")
    monkeypatch.syspath_prepend(str(HUB / "operacao" / "pedidos"))
    monkeypatch.syspath_prepend(str(HUB / "operacao" / "pets"))
    return importlib.import_module("historico")


def test_retem_recibo_se_a_fonte_falha_na_conferencia_final(historico, monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(historico, "sessao", MagicMock())
    monkeypatch.setattr(historico, "segredo", lambda _: "teste")
    connect = MagicMock()
    connect.return_value.__enter__.return_value = db
    monkeypatch.setattr(historico.psycopg, "connect", connect)
    db.execute.return_value.fetchone.side_effect = [(True,), (0,)]
    db.execute.return_value.fetchall.return_value = []
    checar_ancora = MagicMock(
        side_effect=[("", 0), historico.OrigemIndisponivel(500)]
    )
    monkeypatch.setattr(historico, "ancora", checar_ancora)

    recibo = historico.conferir("2026-11-01", "2026-11-01", 30)

    assert recibo["total_api"] == 0
    assert not recibo["cobertura_completa"]
    assert recibo["ancora_final"] == "origem_indisponivel"
    sql, args = db.execute.call_args.args
    assert "INSERT INTO recibos" in sql
    assert args[1].obj == recibo


def test_pagina_200_incompleta_vira_pendencia(historico, monkeypatch):
    monkeypatch.setattr(historico, "fonte", lambda: {"FARMALIDER_API_TOKEN": "teste"})
    sessao = MagicMock()
    resposta = sessao.get.return_value.__enter__.return_value
    resposta.status_code = 200
    resposta.json.return_value = {
        "pagina": 1,
        "limite": 16,
        "totalRegistros": 3,
        "totalPaginas": 1,
        "pedidos": [{"capa": {"id": "1"}}],
    }
    consulta = historico.HistoryQuery("PET", "2026-11-01", "2026-11-01", 16)
    with pytest.raises(historico.OrigemIndisponivel):
        historico.consultar(sessao, consulta, 1)
