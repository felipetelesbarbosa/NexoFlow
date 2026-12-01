import sys
from datetime import date

import pytest
import synthetic_settings
from nexoflow_hub.meta_commercial_replay import replay


def test_replay_pins_closed_scope_and_reuses_coverage(monkeypatch):
    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    source = {
        "ambiente": "homologacao",
        "segmento": "FARMA",
        "revisao_ready_hml": "728ad93c-2333-4a59-bc03-1ebfa47755a4",
        "corte": "2026-11-26T14:00:00Z",
        "inicio": "2026-11-01",
        "fim": "2026-11-25",
        "tabelas": {
            "Meta_Ads_Diario": [
                {
                    "anuncio_id": "1",
                    "chave": "sintetica",
                    "data": "2026-11-02",
                    "segmento": "FARMA",
                    "classificacao": "FARMA",
                    "payload_api_json": "{}",
                },
            ],
            "BI_Meta_Resultados": [
                {
                    "anuncio_id": "1",
                    "data": "2026-11-02",
                    "segmento": "FARMA",
                    "classificacao": "FARMA",
                    "moeda": "BRL",
                    "conversas_iniciadas_meta": "1",
                    "investimento_atribuivel": "25",
                },
            ],
        },
        "conversas": {},
        "conversas_com_falha": [],
        "eventos_ctwa": [],
        "contatos_operacionais": [],
        "pedidos_operacionais": [],
        "historico": [],
        "pedidos_brutos": [],
        "cobertura_historica": [],
        "contatos_weni": [],
        "cadastros_farma": [],
    }
    start, end = date(2026, 11, 1), date(2026, 11, 24)
    result = replay(source, start, end)
    assert result["corte_belem"] == "2026-11-26T11:00:00-03:00"
    assert result["pacotes_no_recorte"] == 1
    assert result["indicadores"]["status"] == "dados_parciais"
    assert result["indicadores"]["investimento_brl"] == "25"
    assert result["indicadores"]["cac_sobre_clientes_comprovados"] is None
    assert result["publicado"] is False
    assert source["tabelas"]["Meta_Ads_Diario"][0]["payload_api_json"] == "{}"
    source["conversas_com_falha"] = ["whatsapp:sintetico"]
    assert replay(source, start, end)["pacotes_no_recorte"] == 0
    source["ambiente"] = "producao"
    with pytest.raises(ValueError, match="RECORTE_META_DIVERGENTE"):
        replay(source, start, end)


def test_commercial_acceptance_requires_media_coverage_and_historical_cac(monkeypatch):
    from nexoflow_hub import meta_commercial_replay
    from nexoflow_hub.real_read_transport import ProbePending

    revision = "728ad93c-2333-4a59-bc03-1ebfa47755a4"
    start, end = date(2026, 11, 1), date(2026, 11, 24)
    manifest = "b" * 64
    indicators = {
        "status": "conferida", "pedidos_atribuidos_no_periodo": 3,
        "receita_atribuida_anuncios_com_investimento": "125.70", "investimento_brl": "100.00",
        "novos_clientes_historicos_comprovados": 3, "cac_novos_clientes_historicos": "33.33333",
    }
    report = {"revisao_de_referencia": revision, "indicadores": indicators, "pacotes_no_recorte": 2}
    reference = {
        "ambiente": "homologacao", "segmento": "FARMA", "inicio": start.isoformat(), "fim": end.isoformat(),
        "manifesto": manifest, "recibo": {"revision": revision, "version": 20, "state": "READY", "manifest_hash": manifest},
        "indicadores": indicators | {"cac_novos_clientes_historicos": "33.33"},
    }
    monkeypatch.setattr(meta_commercial_replay, "replay", lambda *_: report)
    validate = meta_commercial_replay.validate_commercial_replay
    assert validate({}, reference, start, end)["atribuicao_farma_confirmada"]
    indicators["novos_clientes_historicos_comprovados"] = None
    indicators["cac_novos_clientes_historicos"] = None
    reference["indicadores"].update(novos_clientes_historicos_comprovados=None, cac_novos_clientes_historicos=None)
    assert validate({}, reference, start, end)["estado"] == "parcial"
    with pytest.raises(ProbePending, match="REFERENCIA_COMERCIAL_META_DIVERGENTE"):
        validate({}, reference | {"manifesto": "c" * 64}, start, end)
