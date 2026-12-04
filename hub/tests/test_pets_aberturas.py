"""Cruzamento em dados fictícios. Nenhum acesso à Weni."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from operacao.pets import conferir_aberturas
from operacao.pets.conferir_aberturas import conferir

ORG = UUID("30000000-0000-4000-8000-000000000001")
INICIO = datetime(2026, 11, 1, tzinfo=UTC)
FIM = datetime(2026, 11, 2, tzinfo=UTC)
URN = "whatsapp:55000000000"
CLIQUE = {
    "event_name": "ctwa",
    "contact_urn": URN,
    "date": "2026-11-01T10:00:00Z",
    "metadata": {
        "campaign_source": "101",
        "ctwa_id": "clique-ficticio",
        "external_msg_id": "mensagem-ficticia",
    },
}
ABERTURA = {
    "event_name": "conversion_conversation_started",
    "key": "capi",
    "contact_urn": URN,
    "date": "2026-11-01T10:00:02Z",
    "metadata": {
        "ctwa_id": "clique-ficticio",
        "message_id": "mensagem-ficticia",
        "source_id": "101",
        "source_type": "ad",
        "referral_source_id": "101",
        "referral_source_type": "ad",
    },
}


def fonte(cliques, aberturas, *, nome="Delivery Pets Líder", uuid=ORG):
    def ler(rota, params):
        if rota == "org":
            return {"name": nome, "uuid": str(uuid)}
        assert rota == "events"
        if params.get("event_name") == "ctwa":
            lines = cliques
        else:
            assert "event_name" not in params and "key" not in params
            assert params["contact_urn"] == URN
            lines = aberturas
        pos = params["offset"]
        # Uma página curta com próxima posição válida não encerra a leitura.
        return lines[pos : pos + 1]

    return ler


def test_corroborar_sem_duplicar_uma_abertura_ou_inferir_venda():
    outra = deepcopy(ABERTURA)
    outra["date"] = "2026-11-01T10:00:03Z"
    outro_anuncio = deepcopy(CLIQUE)
    outro_anuncio["metadata"].update(campaign_source="102", ctwa_id="outro")
    recibo = conferir(
        fonte([CLIQUE, outro_anuncio], [ABERTURA, outra]), ORG, {"101"}, INICIO, FIM
    )
    assert recibo == {
        "paginacao_completa": True,
        "cliques_catalogo": 1,
        "aberturas_confirmadas": 1,
        "abertura_pendente": 0,
        "em_revisao": 0,
    }


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("date", "2026-11-01T09:59:59Z"),
        ("message_id", "outra"),
        ("source_id", "102"),
        ("referral_source_type", "post"),
    ],
)
def test_identificadores_ou_cronologia_divergentes(campo, valor):
    abertura = deepcopy(ABERTURA)
    if campo in abertura:
        abertura[campo] = valor
    else:
        abertura["metadata"][campo] = valor
    recibo = conferir(fonte([CLIQUE], [abertura]), ORG, {"101"}, INICIO, FIM)
    assert recibo["aberturas_confirmadas"] == 0
    assert recibo["em_revisao"] == 1


def test_fim_exclusivo_e_ausencia_de_abertura():
    posterior = deepcopy(ABERTURA)
    posterior["date"] = FIM.isoformat()
    recibo = conferir(fonte([CLIQUE], [posterior]), ORG, {"101"}, INICIO, FIM)
    assert recibo["abertura_pendente"] == 1


def test_erro_de_paginação_nao_confirma_zero():
    ler = fonte([CLIQUE], [ABERTURA])

    def repetida(rota, params):
        if rota == "events":
            params = dict(params, offset=0)
        return ler(rota, params)

    assert conferir(repetida, ORG, {"101"}, INICIO, FIM) == {
        "paginacao_completa": False,
        "motivo": "PAGINA_REPETIDA",
    }


@pytest.mark.parametrize(
    "nome,uuid", [("Outro projeto", ORG), ("Delivery Pets Líder", UUID(int=11))]
)
def test_projeto_divergente(nome, uuid):
    recibo = conferir(fonte([], [], nome=nome, uuid=uuid), ORG, {"101"}, INICIO, FIM)
    assert recibo == {"paginacao_completa": False, "motivo": "PROJETO_DIVERGENTE"}


def test_filtro_de_contato_ignorado_pela_fonte_e_leitura_parcial():
    abertura = dict(ABERTURA, contact_urn="whatsapp:55000000001")
    assert conferir(fonte([CLIQUE], [abertura]), ORG, {"101"}, INICIO, FIM) == {
        "paginacao_completa": False,
        "motivo": "CONTATO_DE_ABERTURA_DIVERGENTE",
    }


def test_abertura_depois_do_fim_dos_cliques():
    fechamento = FIM - timedelta(seconds=1)
    posterior = FIM + timedelta(seconds=2)
    clique = dict(CLIQUE, date=fechamento.isoformat())
    abertura = dict(ABERTURA, date=posterior.isoformat())
    ler = fonte([clique], [abertura])
    assert conferir(ler, ORG, {"101"}, INICIO, FIM)["abertura_pendente"] == 1
    assert (
        conferir(
            ler,
            ORG,
            {"101"},
            INICIO,
            FIM,
            aberturas_ate=posterior + timedelta(seconds=1),
        )["aberturas_confirmadas"]
        == 1
    )


def test_limite_tecnico_retem_credito(monkeypatch):
    monkeypatch.setattr(conferir_aberturas, "MAX_PAGINAS", 1)
    assert conferir(fonte([CLIQUE], [ABERTURA]), ORG, {"101"}, INICIO, FIM) == {
        "paginacao_completa": False,
        "motivo": "LIMITE_DE_PAGINAS",
    }


def test_eventos_auxiliares_do_contato_nao_comprovam_abertura():
    outro = dict(ABERTURA, event_name="weni_nexus_data", key="tool_result")
    outra_chave = dict(ABERTURA, key="outro")
    recibo = conferir(fonte([CLIQUE], [outro, outra_chave]), ORG, {"101"}, INICIO, FIM)
    assert recibo["abertura_pendente"] == 1
    assert recibo["aberturas_confirmadas"] == 0
