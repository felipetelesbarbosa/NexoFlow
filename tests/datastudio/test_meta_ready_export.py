"""Contrato do extrato privado de mídia com o publicador e as visões oficiais."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from integrations.datastudio.admin import grants, update_farma_report
from meta_ads_client import MetaAdsClient
from meta_ads_settings import MetaSettings
from tests.datastudio.test_contract import row
from tests.datastudio.test_ds_database import DSN, batch, begin, finish
from tests.datastudio.test_ds_database import store as store
from tests.test_meta_ads_client import FakeResponse, FakeSession

CONTAINER = os.getenv("NEXOFLOW_DATASTUDIO_TEST_CONTAINER")
pytestmark = pytest.mark.skipif(
    not DSN or not CONTAINER, reason="PostgreSQL descartável com psql"
)


def test_classified_media_reference_pinned_to_official_receipt(store):
    account = "123456789"
    day = "2026-11-07"
    meta = MetaAdsClient(
        MetaSettings("fixture", "v26.0", (account,)), FakeSession([FakeResponse()])
    )
    response = meta.daily_insights(account, day, day)
    policy = json.dumps(
        {
            key: response[key]
            for key in ("api_version", "attribution", "time_increment")
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    with store.connect() as conn:
        grants(conn, "FARMA")
    rev = begin(store)
    batch(
        store,
        rev,
        "BI_Meta_Resultados",
        [
            row(
                "BI_Meta_Resultados",
                chave=str(number),
                segmento="FARMA",
                classificacao=scope,
                conta_id=account,
                anuncio_id=str(number),
                data=day,
                moeda="BRL",
                fuso="America/Belem",
                politica_atribuicao=policy,
                investimento_original="12.00",
                conversas_iniciadas_meta="1",
            )
            for number, scope in [(11, "FARMA"), (22, "NAO_CLASSIFICADO")]
        ],
    )
    receipt = finish(store, rev)
    update_farma_report(store, rev, destinations=True)

    def query(manifest):
        with Path("hub/exportar-meta-ready-hml.sql").open(encoding="utf-8") as sql:
            return subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    CONTAINER,
                    "psql",
                    "-XqAt",
                    "-U",
                    "postgres",
                    "-d",
                    "nexoflow_datastudio_homologacao",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-v",
                    "conta=" + account,
                    "-v",
                    "inicio=" + day,
                    "-v",
                    "fim=" + day,
                    "-v",
                    "revisao=" + rev,
                    "-v",
                    "manifesto=" + manifest,
                ],
                stdin=sql,
                capture_output=True,
                text=True,
            )

    extracted = query(receipt["manifest_hash"])
    assert extracted.returncode == 0, extracted.stderr
    doc = json.loads(extracted.stdout)
    assert doc["recibo"] == {
        k: receipt[k] for k in ("revision", "state", "version", "manifest_hash")
    }
    assert [r["anuncio_id"] for r in doc["linhas"]] == ["11"]
    assert doc["linhas"][0]["politica_atribuicao"] == policy
    assert doc["linhas"][0]["investimento_original"] == "12.00"
    assert query("a" * 64).returncode != 0
