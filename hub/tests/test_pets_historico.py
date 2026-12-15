import importlib
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from test_pets_executor import pet as pet_fixture

pet = pet_fixture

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
    db.info.backend_pid = 17
    db.closed = False
    db.execute.return_value.fetchone.side_effect = [(17,), (True,), (None,), (0,)]
    db.execute.return_value.fetchall.return_value = []
    checar_ancora = MagicMock(side_effect=[("", 0), historico.OrigemIndisponivel(500)])
    monkeypatch.setattr(historico, "ancora", checar_ancora)

    recibo = historico.conferir("2026-11-01", "2026-11-01", 30)

    assert recibo["total_api"] == 0
    assert not recibo["cobertura_completa"]
    assert recibo["ancora_final"] == "origem_indisponivel"
    assert "pg_advisory_unlock" in db.execute.call_args.args[0]
    sql, args = db.execute.call_args_list[-2].args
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


def pedido(oid, titular=12):
    from test_pets_executor import response

    linha = response(
        {"dataInicio": "2026-11-01", "pagina": 1, "limite": 16}, oid=oid
    ).json()["pedidos"][0]
    linha["capa"]["codCliente"] = titular
    return linha


@pytest.fixture
def banco(pet, historico, monkeypatch):
    monkeypatch.setattr(historico, "segredo", lambda _: "temporario")
    monkeypatch.setattr(historico, "sessao", lambda: pet.session)
    return pet.observer


def rodada(historico):
    return historico.conferir("2026-11-01", "2026-11-01", 30)


def test_rele_geracao_sobreposta_com_mesmo_total_e_ancora(
    banco, historico, monkeypatch
):
    consultas = []
    monkeypatch.setattr(historico, "ancora", lambda *_: ("1", 18))

    def ler(sess, q, numero):
        consultas.append(numero)
        ids = range(1, 17) if numero == 1 else [16 if len(consultas) == 2 else 17, 18]
        return [pedido(i) for i in ids], 18

    monkeypatch.setattr(historico, "consultar", ler)
    parcial = rodada(historico)
    assert not parcial["cobertura_completa"]
    originais = banco.execute(
        "SELECT execucao,resultado FROM recibos WHERE rotina='historico-pagina'"
    ).fetchall()
    completo = rodada(historico)
    assert completo["cobertura_completa"]
    assert completo["distintos_lidos"] == completo["persistidos"] == 18
    assert consultas == [1, 2, 1, 2]
    assert parcial["motivo"] == "PAGINAS_SOBREPOSTAS"
    assert completo["geracao"] == parcial["geracao"] + 1
    assert rodada(historico)["cobertura_completa"]
    assert consultas == [1, 2, 1, 2]
    paginas = banco.execute(
        "SELECT execucao,resultado FROM recibos WHERE rotina='historico-pagina'"
    ).fetchall()
    assert originais and all(original in paginas for original in originais)


def test_aguarda_429_da_ancora_entre_processos(banco, historico, pet, monkeypatch):
    import json
    from datetime import datetime, timedelta

    retorno = pet.session.get.return_value.__enter__.return_value
    retorno.status_code = 429
    retorno.headers = {"Retry-After": "90"}
    antes = datetime.now(historico.ZONE)
    primeiro = rodada(historico)
    assert primeiro["http"] == 429 and primeiro["total_api"] is None
    assert datetime.fromisoformat(primeiro["retomar_em"]) >= antes + timedelta(
        seconds=90
    )
    espera = rodada(historico)
    assert espera["http"] is None and espera["motivo"] == "AGUARDANDO_ORIGEM"
    assert pet.session.get.call_count == 1
    assert "teste" not in json.dumps(primeiro)
    assert (
        banco.execute(
            "SELECT count(*) FROM recibos WHERE rotina='historico'"
        ).fetchone()[0]
        == 2
    )


@pytest.mark.parametrize("tipo", ["timeout", "json"])
def test_sem_resposta_na_ancora_nao_vira_http_zero_ou_dia_vazio(
    banco, historico, pet, tipo
):
    from requests import ReadTimeout

    if tipo == "timeout":
        pet.session.get.side_effect = ReadTimeout("privado")
    else:
        resposta = pet.session.get.return_value.__enter__.return_value
        resposta.status_code = 200
        resposta.json.side_effect = ValueError("privado")
    recibo = rodada(historico)
    assert recibo["motivo"] == (
        "FALHA_TRANSPORTE" if tipo == "timeout" else "RESPOSTA_INVALIDA"
    )
    assert recibo["http"] is None and recibo["total_api"] is None
    assert not recibo["cobertura_completa"]
    assert "privado" not in str(recibo)


def test_preserva_titular_e_bloqueia_a_pagina_inteira(banco, historico, monkeypatch):
    janela = historico.HistoryQuery("PET", "2026-11-01", "2026-11-01", 16)
    with banco.transaction():
        historico.guardar(banco, [pedido(2)], janela, set(), {})
    monkeypatch.setattr(historico, "ancora", lambda *_: ("1", 2))
    monkeypatch.setattr(
        historico, "consultar", lambda *_: ([pedido(1), pedido(2, 14)], 2)
    )
    conflitante = rodada(historico)
    assert (
        conflitante["motivo"] == "PEDIDO_DIVERGENTE"
        and not conflitante["cobertura_completa"]
    )
    assert banco.execute(
        "SELECT pedido,registro->>'owner' FROM pedidos"
    ).fetchall() == [("2", "12")]
    monkeypatch.setattr(historico, "consultar", lambda *_: ([pedido(1), pedido(2)], 2))
    assert rodada(historico)["cobertura_completa"]


def test_detecta_deriva_de_total_e_ancora_e_preserva_recibos(
    banco, historico, monkeypatch
):
    monkeypatch.setattr(
        historico,
        "ancora",
        MagicMock(side_effect=[("1", 1), ("1", 1), ("2", 1), ("1", 1), ("1", 1)]),
    )
    monkeypatch.setattr(
        historico,
        "consultar",
        MagicMock(side_effect=[([pedido(1)], 2), ([pedido(1)], 1), ([pedido(1)], 1)]),
    )
    assert rodada(historico)["motivo"] == "TOTAL_ALTERADO"
    assert rodada(historico)["motivo"] == "ANCORA_ALTERADA"
    ok = rodada(historico)
    assert ok["geracao"] == 2 and ok["cobertura_completa"]
    assert (
        banco.execute(
            "SELECT count(*) FROM recibos WHERE rotina='historico-pagina'"
        ).fetchone()[0]
        == 2
    )


def test_insercao_durante_http_exige_nova_leitura(banco, historico, monkeypatch):
    janela = historico.HistoryQuery("PET", "2026-11-01", "2026-11-01", 16)
    monkeypatch.setattr(historico, "ancora", lambda *_: ("1", 1))

    def concorrente(*_):
        with banco.transaction():
            # Só uma escrita fora do protocolo consegue alterar o recorte.
            assert not banco.execute(
                "SELECT pg_try_advisory_xact_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
            ).fetchone()[0]
            historico.guardar(banco, [pedido(1)], janela, set(), {})
        return [pedido(1)], 1

    monkeypatch.setattr(historico, "consultar", concorrente)
    r = rodada(historico)
    assert (
        not r["cobertura_completa"]
        and r["motivo"] == "PEDIDO_ATUALIZADO_DURANTE_LEITURA"
    )
    monkeypatch.setattr(historico, "consultar", lambda *_: ([pedido(1)], 1))
    assert rodada(historico)["cobertura_completa"]


def test_retomada_apos_divisao_le_somente_a_filha_pendente(
    banco, historico, monkeypatch
):
    monkeypatch.setattr(historico, "ancora", lambda *_: ("1", 3))
    vistos = []

    def consultar(sess, q, n):
        vistos.append((q.limit, n))
        if q.limit == 16 or (n == 2 and len(vistos) == 3):
            raise historico.OrigemIndisponivel(500)
        return [pedido(n)], 3

    monkeypatch.setattr(historico, "consultar", consultar)
    primeiro = rodada(historico)
    assert not primeiro["cobertura_completa"]
    assert primeiro["pendencias_http"] == 1 and primeiro["distintos_lidos"] == 2
    assert rodada(historico)["cobertura_completa"]
    assert vistos == [(16, 1), (1, 1), (1, 2), (1, 3), (1, 2)]


def test_recibos_legados_sobrepostos_ficam_preservados(banco, historico, monkeypatch):
    from hashlib import sha256

    from psycopg.types.json import Jsonb

    raiz = sha256(b"pet-v1|2026-11-01|2026-11-01|1|18").hexdigest()
    for pagina, ids in [(1, range(1, 17)), (2, [16, 18])]:
        banco.execute(
            "INSERT INTO recibos VALUES ('historico-pagina',%s,%s)",
            (f"{raiz}.16.{pagina}", Jsonb({"pedidos": list(map(str, ids))})),
        )
    monkeypatch.setattr(historico, "ancora", lambda *_: ("1", 18))
    ler = MagicMock(
        side_effect=[
            ([pedido(i) for i in range(1, 17)], 18),
            ([pedido(17), pedido(18)], 18),
        ]
    )
    monkeypatch.setattr(historico, "consultar", ler)
    assert rodada(historico)["motivo"] == "PAGINAS_SOBREPOSTAS"
    ler.assert_not_called()
    assert rodada(historico)["cobertura_completa"]
    assert ler.call_count == 2
    assert (
        banco.execute(
            "SELECT count(*) FROM recibos WHERE rotina='historico-pagina'"
        ).fetchone()[0]
        == 4
    )


def test_historico_recusa_escritor_e_usa_sessao_ociosa_no_http(
    banco, historico, pet, monkeypatch
):
    from psycopg.pq import TransactionStatus

    def conferir(*_):
        assert pet.connections[-1].info.transaction_status == TransactionStatus.IDLE
        assert not banco.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
        ).fetchone()[0]
        return "", 0

    ancora = MagicMock(side_effect=conferir)
    monkeypatch.setattr(historico, "ancora", ancora)
    with banco.transaction():
        banco.execute(
            "SELECT pg_advisory_xact_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
        )
        with pytest.raises(RuntimeError, match="historico_em_execucao"):
            rodada(historico)
    ancora.assert_not_called()
    assert rodada(historico)["cobertura_completa"]
    assert ancora.call_count == 2
    assert banco.execute(
        "SELECT pg_try_advisory_xact_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
    ).fetchone()[0]


def test_primeira_posicao_errada_preserva_recibo_e_isola_geracao(
    banco, historico, monkeypatch
):
    from hashlib import sha256

    from psycopg.types.json import Jsonb

    raiz = sha256(b"pet-v1|2026-11-01|2026-11-01|1|2").hexdigest()
    antigo = {"pedidos": ["99", "2"]}
    banco.execute(
        "INSERT INTO recibos VALUES ('historico-pagina',%s,%s)",
        (raiz + ".16.1", Jsonb(antigo)),
    )
    monkeypatch.setattr(historico, "ancora", lambda *_: ("1", 2))
    ler = MagicMock(return_value=([pedido(1), pedido(2)], 2))
    monkeypatch.setattr(historico, "consultar", ler)
    parcial = rodada(historico)
    assert (
        not parcial["cobertura_completa"] and parcial["motivo"] == "RECIBO_INCOMPATIVEL"
    )
    ler.assert_not_called()
    completo = rodada(historico)
    assert (
        completo["geracao"] == parcial["geracao"] + 1 and completo["cobertura_completa"]
    )
    assert banco.execute("SELECT pedido FROM pedidos ORDER BY pedido").fetchall() == [
        ("1",),
        ("2",),
    ]
    assert banco.execute(
        "SELECT resultado FROM recibos WHERE rotina='historico-pagina' AND execucao=%s",
        (raiz + ".16.1",),
    ).fetchone() == (antigo,)
    ler.assert_called_once()


@pytest.mark.parametrize("status", [502, 503, 504, None])
def test_indisponibilidade_nao_multiplica_consultas(banco, historico, monkeypatch, status):
    monkeypatch.setattr(historico, "ancora", lambda *_: ("1", 3))
    chamadas = []

    def consultar(sess, consulta, numero):
        chamadas.append((consulta.limit, numero))
        if len(chamadas) == 1:
            raise historico.OrigemIndisponivel(status, "FALHA_TRANSPORTE" if status is None else "ORIGEM_HTTP")
        return [pedido(i) for i in range(1, 4)], 3

    monkeypatch.setattr(historico, "consultar", consultar)
    inicial = rodada(historico)
    assert chamadas == [(16, 1)]
    assert not inicial["cobertura_completa"]
    assert inicial["paginas_na_fila"] == 1
    assert rodada(historico)["cobertura_completa"]
    assert chamadas == [(16, 1), (16, 1)]
