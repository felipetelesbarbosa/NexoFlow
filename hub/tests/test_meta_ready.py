import hashlib
import json
from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from nexoflow_hub import cloud_source_checks as service
from nexoflow_hub import meta_ready
from nexoflow_hub.real_read_probe import ACCOUNT
from nexoflow_hub.real_read_transport import ProbePending

from meta_ads_recovery import MetaReadError

AD = "29"
ATTR = {
    "mode": "explicit_windows",
    "action_report_time": "impression",
    "action_attribution_windows": ["7d_click", "1d_view"],
    "use_account_attribution_setting": False,
}
FIRST, LAST = date(2026, 11, 6), date(2026, 11, 9)
DAYS = ["2026-11-06", "2026-11-07", "2026-11-09"]


def official_row(day):
    return {
        "conta_id": ACCOUNT,
        "anuncio_id": AD,
        "data": day,
        "segmento": "FARMA",
        "classificacao": "FARMA",
        "impressoes": "100",
        "investimento_original": "2",
        "conversas_iniciadas_meta": "1",
        "moeda": "BRL",
        "fuso": "America/Noronha",
        "politica_atribuicao": json.dumps(
            {"api_version": "v26.0", "time_increment": 1, "attribution": ATTR}
        ),
    }


def extract_file():
    return {
        "fonte": "farma.ds_destino_meta_base_v1",
        "ambiente": "homologacao",
        "conta": ACCOUNT,
        "recibo": {
            "state": "READY",
            "version": 20,
            "revision": str(uuid4()),
            "manifest_hash": "a" * 64,
        },
        "inicio": FIRST.isoformat(),
        "fim": LAST.isoformat(),
        "linhas": [official_row(day) for day in DAYS],
    }


class Meta:
    def __init__(self):
        self.direct = []
        self.fail = False

    def account_details(self, account):
        return {
            "account_id": account,
            "currency": "BRL",
            "timezone_name": "America/Noronha",
        }

    def ads(self, account, *, limit, pages):
        assert account == ACCOUNT and limit == 100 and pages is None
        return {"parcial": False, "dados": [{"id": AD}]}

    def daily_insights(self, account, start, end, *, pages, ad_id=None):
        row = {
            "account_id": account,
            "ad_id": AD,
            "date_start": start,
            "date_stop": start,
            "spend": "2.00",
            "actions": [
                {
                    "action_type": "onsite_conversion.messaging_conversation_started_7d",
                    "value": "1",
                }
            ],
        }
        if ad_id:
            self.direct.append((ad_id, start))
            assert ad_id == AD and start == end and pages == 1
            if self.fail:
                raise MetaReadError("FALHA_TRANSITORIA", retryable=True)
            rows = [row]
        else:
            assert pages is None
            # Inclusive outro dia do mesmo anúncio: o segmento não se extrapola por ID.
            rows = [
                row,
                dict(row, ad_id="44", spend="100000"),
                dict(
                    row, date_start="2026-11-08", date_stop="2026-11-08", spend="10000"
                ),
            ]
        return {
            "dados": rows,
            "parcial": False,
            "time_increment": 1,
            "api_version": "v26.0",
            "attribution": ATTR,
        }

    def metrics_snapshot(self):
        return {"GET": 4, "seconds": 1, "network_errors": 0}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def test_scope_recovery_and_incomplete_metrics():
    source = Meta()
    doc = extract_file()

    def run():
        return service.meta_observation(source, FIRST, LAST, ready=doc)

    report = run()
    assert source.direct == [(AD, DAYS[1]), (AD, DAYS[2])]
    assert report["graos_da_conta_fora_da_referencia"] == 2
    assert (
        report["metricas_de_midia"]["investimento_original"][
            "total_no_recorte_classificado"
        ]
        == "6.00"
    )
    assert (
        report["metricas_de_midia"]["conversas_iniciadas_meta"][
            "total_no_recorte_classificado"
        ]
        == "3.00"
    )
    assert report["recuperacao_direta"]["recuperadas"] == 2 and not report["publicado"]
    assert all(
        report[k] is None
        for k in ("roas", "cac", "cpa", "receita_atribuida", "pedidos_atribuidos")
    )
    assert report["paridade_com_ready"] == "confirmada"
    assert report["investimento_exclusivo_farma"] is None
    # Divergências que se cancelam na soma ainda exigem revisão.
    doc["linhas"][0]["investimento_original"] = "1.50"
    doc["linhas"][1]["investimento_original"] = "2.50"
    report = run()
    assert report["cobertura_dos_graos_classificados"] == "completa"
    assert report["paridade_com_ready"] == "divergente"
    assert (
        report["metricas_de_midia"]["investimento_original"]["graos_divergentes"] == 2
    )
    source.fail = True
    report = run()
    assert (
        report["graos_classificados_sem_linha"] == 2
        and report["cobertura_dos_graos_classificados"] == "parcial"
    )
    assert report["metricas_de_midia"]["conversas_iniciadas_meta"] == {
        "subtotal_observado": "1.00",
        "total_no_recorte_classificado": None,
        "graos_sem_metrica": 2,
        "graos_sem_comparacao": 2,
        "graos_divergentes": 0,
        "total_na_ready": "3",
    }
    doc["linhas"] = []
    report = run()
    assert (
        report["metricas_de_midia"]["investimento_original"][
            "total_no_recorte_classificado"
        ]
        is None
    )
    assert report["cobertura_dos_graos_classificados"] == "parcial"


@pytest.mark.parametrize(
    "problem", ["policy", "timezone", "duplicate", "wrong_segment"]
)
def test_incompatible_reference_fails_before_direct_calls(problem):
    source, doc = Meta(), extract_file()
    row = doc["linhas"][0]
    if problem == "duplicate":
        doc["linhas"].append(row)
    elif problem == "policy":
        row["politica_atribuicao"] = "{}"
    elif problem == "timezone":
        row["fuso"] = "UTC"
    else:
        row["segmento"] = "PET"
    with pytest.raises(ProbePending):
        service.meta_observation(source, FIRST, LAST, ready=doc)
    assert source.direct == []


def test_hml_entrypoint_validates_pinned_reference_and_preserves_last_receipt(
    tmp_path, monkeypatch
):
    doc = extract_file()
    ref = tmp_path / "privado.json"
    ref.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(meta_ready, "REFERENCE_FILE", ref)
    monkeypatch.setenv(
        "HUB_META_READY_SHA256", hashlib.sha256(ref.read_bytes()).hexdigest()
    )
    monkeypatch.setenv("HUB_META_READY_UUID", doc["recibo"]["revision"])
    monkeypatch.setenv("HUB_META_READY_MANIFEST", doc["recibo"]["manifest_hash"])
    monkeypatch.setattr(service, "STATE", tmp_path)
    monkeypatch.setattr(service, "private_token", lambda name: name * 2)
    monkeypatch.setattr(service, "require_scope", lambda: None)
    meta = Meta()
    monkeypatch.setattr(service, "meta_client_from_worker", lambda: meta)
    http = TestClient(service.create_app())
    headers = {"Authorization": "Bearer " + "HUB_META_HML_TRIGGER_FILE" * 2}

    def post():
        return http.post(
            "/v1/farma/meta/conferir",
            json={"inicio": str(FIRST), "fim": str(LAST)},
            headers=headers,
        )

    assert post().json()["estado"] == "leitura_concluida"
    saved = (tmp_path / "meta-ready-ultima-leitura.json").read_bytes()
    assert not (tmp_path / "meta-ultima-leitura.json").exists()
    meta.fail = True
    assert post().json()["estado"] == "parcial"
    ref.write_text("{}", encoding="utf-8")
    assert post().status_code == 503
    assert (tmp_path / "meta-ready-ultima-leitura.json").read_bytes() == saved
