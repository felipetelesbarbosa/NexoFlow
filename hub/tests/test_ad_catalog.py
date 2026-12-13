"""Pesquisa da Central contra um produtor sintético que também devolve dados inválidos."""

import os
from pathlib import Path

import psycopg
import pytest
from psycopg.types.json import Jsonb


@pytest.mark.parametrize("ad", ["", " ", "12-3", "0", "0" * 25, "1" * 26, None, "102"])
def test_search_requires_ad_identity_even_for_campaign_and_group(ad):
    path = os.environ.get("HUB_TEST_DSN_FILE")
    if not path:
        pytest.skip("Exige PostgreSQL descartável do Hub")
    script = (Path(__file__).parents[1] / "provisionar-metricas-farma.sql").read_text()
    start = script.index(
        "CREATE OR REPLACE FUNCTION farma.ds_metricas_pedidos_anuncios_v3("
    )
    function = script[start : script.index("REVOKE ALL", start)].replace(
        "farma.", "pg_temp."
    )
    with (
        psycopg.connect(Path(path).read_text().strip()) as db,
        db.transaction(force_rollback=True),
    ):
        assert db.execute(
            "SELECT current_setting('nexoflow.test_instance',true)"
        ).fetchone() == ("isolated_synthetic_only",)
        db.execute("CREATE TEMP TABLE nf_atuais(tabela text,registro jsonb)")
        db.execute("""
            CREATE FUNCTION pg_temp.ds_atribuicao_linhas_v2(date,date)
            RETURNS TABLE(conta_id text, moeda text, fuso text, politica_atribuicao text,
                          anuncio_id text, presente boolean, completa boolean, pedido jsonb)
            LANGUAGE sql AS $$
                SELECT '1','BRL','America/Belem','teste',registro->>'anuncio_id', true, true,
                       '{"comprador":"a","emissao":"2026-11-03","receita":123}'::jsonb
                FROM pg_temp.nf_atuais
            $$
        """)
        db.execute(function)
        for identifier in ("101", ad):
            data = dict(
                conta_id="1",
                moeda="BRL",
                fuso="America/Belem",
                politica_atribuicao="teste",
                data="2026-11-02",
                segmento="FARMA",
                classificacao="FARMA",
                campanha_id="555",
                conjunto_id="888",
                anuncio_id=identifier,
            )
            db.execute(
                "INSERT INTO pg_temp.nf_atuais VALUES ('Meta_Ads_Diario', %s)",
                (Jsonb(data),),
            )
        for kind, value in [("campanha", "555"), ("grupo", "888"), ("anuncio", "101")]:
            rows = db.execute(
                """SELECT anuncio, completa FROM pg_temp.ds_metricas_pedidos_anuncios_v3(
                       '2026-11-01','2026-11-30',%s,%s) ORDER BY anuncio""",
                (kind, value),
            ).fetchall()
            expected = [("101", ad == "102")]
            if ad == "102" and kind != "anuncio":
                expected.append((ad, True))
            assert rows == expected
