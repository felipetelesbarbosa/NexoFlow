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
