from datetime import date
from pathlib import Path

import pytest
from nexoflow_hub.cloud_source_checks import analytics, meta_observation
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
