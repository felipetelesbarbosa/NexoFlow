import json
import os
from decimal import Decimal

import psycopg
import pytest

from ds_backend.contract import StorageError
from integrations.datastudio.admin import grants, update_farma_report
from integrations.datastudio.meta_destinations import PERIOD
from integrations.datastudio.reader import Reader
from tests.datastudio.test_contract import row
from tests.datastudio.test_ds_database import DSN, batch, begin, finish, store  # noqa: F401

pytestmark = pytest.mark.skipif(
    not os.getenv("NEXOFLOW_DATASTUDIO_TEST_DSN"), reason="PostgreSQL isolado"
)


def test_two_stage_population_shared_grain_and_lost_ack(store):  # noqa: F811
    with store.connect() as conn:
        grants(conn, "FARMA")
    rev = begin(store)
    b = []
    d = []
    for idx, (ad, day, impressions, cost, orders, revenue, ctwa) in enumerate(
        [
            ("001", 1, 5, 12, 0, 0, 1),
            ("001", 2, 0, 0, 2, 48, 1),
            ("002", 1, 0, 0, 10, 300, 0),
            ("001", 3, 5, 2, 0, 0, 0),
            ("002", 4, 5, 2, 0, 0, 0),
        ]
    ):
        key = str(idx)
        b.append(
            row(
                "BI_Meta_Resultados",
                chave=key,
                segmento="FARMA",
                classificacao="FARMA",
                conta_id="0001",
                anuncio_id=ad,
                data=f"2026-11-0{day}",
                moeda="BRL",
                moeda_receita="BRL",
                fuso="America/Belem",
                politica_atribuicao="A",
                impressoes=impressions,
                investimento_original=cost,
                investimento_atribuivel=cost,
                pedidos_confirmados=orders,
                receita_confirmada=revenue,
                eventos_ctwa=ctwa,
                conversas_iniciadas_meta={3: None, 4: 0}.get(day, 3),
            )
        )
        audit = dict(
            cobertura="COMPLETA",
            configurado="FARMA",
            eventos={"WA_1": ctwa},
            conversas_distintas_privadas=["same"] if ctwa else [],
        )
        payload = {"nf_destino_v1": audit}
        if ad == "001" and day in (1, 2):
            payload["nf_atribuicao_comercial_v1"] = dict(
                pedidos_conversa_anuncio=day - 1,
                receita_conversa_anuncio=48 * (day - 1),
                pedidos_apos_conversa_7d=day,
                receita_apos_conversa_7d=10 * day,
                novos_clientes_anuncio=day - 1,
                cobertura_comercial=True,
            )
        if ad == "001" and day == 2:
            payload["nf_pedidos_periodo_v1"] = {
                "coletado_em": "2026-11-15T00:00:00+00:00",
                "inicio": "2026-11-01",
                "fim": "2026-11-04",
                "cobertura": "conferida",
                "criterio": "clique_168h",
                "geracao": "7aa50f90-9b7b-4b38-89fe-bc07346ec756",
                "quantidade_pedidos": 1,
                "pedidos": [
                    {
                        "pedido": "p1",
                        "abertura": "2026-11-02",
                        "clique": "2026-11-02",
                        "comprador": "a",
                        "emissao": "2026-11-02",
                        "receita": "48",
                        "vinculo": "direto",
                        "compra_anterior": "2026-11-01",
                        "primeira_compra_desde": "2026-11-01",
                    }
                ],
            }
        d.append(
            row(
                "Meta_Ads_Diario",
                chave=key,
                segmento="FARMA",
                classificacao="FARMA",
                conta_id="0001",
                anuncio_id=ad,
                data=f"2026-11-0{day}",
                moeda="BRL",
                fuso="America/Belem",
                politica_atribuicao="A",
                campanha_nome={1: "Campanha anterior", 2: "Campanha atual"}.get(day),
                payload_api_json=json.dumps(payload),
            )
        )
    receipt = batch(store, rev, "BI_Meta_Resultados", b)
    assert store.batch(rev, receipt["id"], "BI_Meta_Resultados", b) == receipt
    batch(store, rev, "Meta_Ads_Diario", d)
    finish(store, rev)
    update_farma_report(store, rev, destinations=True)
    update_farma_report(store, rev, destinations=True)
    with store.connect() as conn:
        conn.execute("CREATE ROLE nf_test_aggregate_only NOLOGIN")
        conn.execute("GRANT USAGE ON SCHEMA farma TO nf_test_aggregate_only")
        conn.execute(
            "GRANT SELECT ON farma.ds_catalogo_destinos_meta TO nf_test_aggregate_only"
        )
        conn.execute(
            "GRANT EXECUTE ON FUNCTION farma.ds_veiculacao_meta_v1(date,date,boolean) TO nf_test_aggregate_only"
        )
        conn.execute("SET LOCAL ROLE nf_test_aggregate_only")
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM farma.ds_catalogo_destinos_meta"
            ).fetchone()["n"]
            > 0
        )
        assert (
            conn.execute(
                "SELECT sum(anuncios) AS n FROM farma.ds_veiculacao_meta_v1('2026-11-01','2026-11-02',true)"
            ).fetchone()["n"]
            == 1
        )
        assert not conn.execute(
            "SELECT has_table_privilege(current_user,'farma.nf_atuais','SELECT') AS raw"
        ).fetchone()["raw"]
        assert not conn.execute(
            "SELECT has_table_privilege(current_user,'farma.ds_destino_meta_base_v1','SELECT') AS raw"
        ).fetchone()["raw"]
        conn.rollback()
    reader = Reader(DSN, "homologacao", "FARMA")
    dynamic_fields = [
        "pedidos_atribuidos_periodo",
        "receita_atribuida_periodo",
        "cpa_periodo",
        "roas_periodo",
        "cac_periodo",
        "status_cac_periodo",
    ]
    for period_table in PERIOD:
        wide = reader.query(
            period_table, dynamic_fields, "2026-11-01", "2026-11-03", [], {}
        )["rows"][0]
        narrow = reader.query(
            period_table, dynamic_fields, "2026-11-02", "2026-11-03", [], {}
        )["rows"][0]
        assert [Decimal(str(x)) for x in wide[:3]] == [1, 48, 14]
        assert abs(Decimal(str(wide[3])) - Decimal(48) / 14) < Decimal("1e-12")
        assert Decimal(wide[4]) == 14
        assert wide[5] is None
        assert [Decimal(str(x)) for x in narrow[:5]] == [1, 48, 2, 24, 2]
        assert narrow[5] is None
        states = [
            "pedidos_atribuidos_periodo",
            "receita_atribuida_periodo",
            "roas_periodo",
            "status_cpa_periodo",
            "status_roas_periodo",
        ]
        zero = reader.query(
            period_table, states, "2026-11-03", "2026-11-03", [], {}
        )["rows"][0]
        assert [Decimal(v) for v in zero[:3]] == [0, 0, 0]
        assert zero[3:] == ["Sem pedido", None]
        partial = reader.query(
            period_table, states, "2026-11-01", "2026-11-04", [], {}
        )["rows"]
        assert any(row[3:] == ["Sem dados suficientes"] * 2 for row in partial) or (
            period_table == PERIOD[1]
            and partial[0][3:] == ["Dados parciais"] * 2
        )
    commercial_fields = [
        "pedidos_conversa_anuncio",
        "pedidos_apos_conversa_7d",
        "cac_novos_clientes",
        "cpa_conversa_anuncio",
        "roas_conversa_anuncio",
        "dias_comerciais_parciais",
    ]
    for period_table in PERIOD:
        for end, expected in (
            ("2026-11-02", [1, 3, 12, 12, 4, 0]),
            ("2026-11-03", [1, 3, None, None, None, 1]),
        ):
            actual = reader.query(
                period_table, commercial_fields, "2026-11-01", end, [], {}
            )["rows"][0]
            assert [None if x is None else Decimal(str(x)) for x in actual] == expected
    assert reader.query(
        PERIOD[0], ["anuncio_id", "campanha_nome"], "2026-11-01", "2026-11-03", [], {}
    )["rows"] == [["001", "Campanha atual"]]
    card_fields = [
        "data",
        "investimento_original",
        "pedidos_atribuidos_periodo",
        "cpa_periodo",
        "status_cpa_periodo",
        "status_roas_periodo",
        "status_cac_periodo",
    ]
    no_delivery = reader.query(
        PERIOD[1], card_fields, "2026-11-02", "2026-11-02", [], {}
    )
    assert no_delivery["complete"] is True
    assert no_delivery["rows"] == [
        ["2026-11-02", None, None, None] + ["Sem veiculação registrada no período"] * 3
    ]
    assert reader.query(
        PERIOD[0], card_fields, "2026-11-02", "2026-11-02", [], {}
    )["rows"] == []
    assert reader.query(
        PERIOD[1],
        card_fields,
        "2026-11-01",
        "2026-11-03",
        [{"field": "conta_id", "values": ["outra_conta"]}],
        {},
    )["rows"] == []
    fields = [
        "anuncios",
        "eventos_ctwa",
        "wa_1",
        "pendentes",
        "conversas_meta",
        "conversas_weni",
        "cpa",
        "roas",
    ]
    for name in PERIOD:
        r = reader.query(name, fields, "2026-11-01", "2026-11-02", [], {})
        assert [Decimal(str(x)) for x in r["rows"][0]] == [1, 2, 2, 0, 6, 1, 6, 4]
        assert (
            reader.query(name, fields, "2026-11-02", "2026-11-02", [], {})["rows"] == []
        )
        coverage_fields = [
            "conversas_meta",
            "conversas_meta_informadas",
            "fatos_sem_metrica_meta",
        ]
        for start, end, expected in [
            ("2026-11-01", "2026-11-03", [None, Decimal(6), 1]),
            ("2026-11-03", "2026-11-03", [None, None, 1]),
            ("2026-11-04", "2026-11-04", [Decimal(0), Decimal(0), 0]),
        ]:
            actual = reader.query(name, coverage_fields, start, end, [], {})["rows"][0]
            assert [None if v is None else Decimal(str(v)) for v in actual] == expected
    with pytest.raises(StorageError):
        reader.query(PERIOD[0], ["contact_uuid"], "2026-11-01", "2026-11-02", [], {})


def test_native_postgres_with_lost_batch_response(store, tmp_path, monkeypatch):  # noqa: F811
    import requests
    from fastapi.testclient import TestClient

    import meta_ads_sheets
    from ds_backend.adapter import PostgresStore
    from ds_backend.client import Client
    from integrations.datastudio.api import create_app
    from meta_ads_native import sync_native_meta
    from tests.test_meta_ads_destinations import PROJECT, config
    from tests.test_meta_ads_native import NOW
    from tests.test_meta_ads_native import Client as Graph

    cfg = dict(
        endpoint="https://test.invalid",
        segment="FARMA",
        environment="homologacao",
        api_token="synthetic-homologation-token-123456789",
        access_client_id="test",
        access_client_secret="test",
        protocol="nexoflow_datastudio_1",
    )
    web = TestClient(create_app(store, cfg["api_token"]))

    class Session:
        headers = {}
        lost = False

        def request(self, method, url, **kwargs):
            path = url.removeprefix(cfg["endpoint"])
            r = web.request(method, path, headers=self.headers, json=kwargs.get("json"))
            if path == "/v1/lotes" and r.status_code == 200 and not self.lost:
                self.lost = True
                raise requests.ConnectionError()
            return r

    monkeypatch.setattr(meta_ads_sheets, "PRIVATE_ROOT", tmp_path)
    p = tmp_path / "destinos.json"
    p.write_text(json.dumps(config()))
    session = Session()
    client = Client(cfg, session=session)
    graph = Graph()
    graph.destination_adsets = graph.adsets
    original_insights = graph.daily_insights
    values = {f"2026-11-0{day}": str(day) for day in range(1, 5)}

    def insights(*args, **kwargs):
        response = original_insights(*args, **kwargs)
        response["dados"] = [
            dict(
                row,
                actions=[
                    {
                        "action_type": "messaging_conversation_started_7d",
                        "value": values[row["date_start"]],
                    }
                ],
            )
            for row in response["dados"]
            if row["date_start"] in values
        ]
        return response

    graph.daily_insights = insights
    event = dict(
        date=NOW.isoformat(),
        segment="FARMA",
        ad_id="123",
        event_id="event",
        channel_uuid="channel",
    )

    def collect(*args, **kwargs):
        return [event], dict(segments=dict(FARMA=True, PET=True), channel_addresses={})

    def collect_metrics(target, apply):
        return sync_native_meta(
            target,
            dict(
                META_ADS_ENABLED=True,
                META_ADS_DESTINOS_FILE=str(p),
                WENI_INSIGHTS_PROJECT_UUID=PROJECT,
            ),
            "FARMA",
            [],
            [],
            [],
            now=NOW,
            apply=apply,
            state_dir=tmp_path,
            client_factory=lambda: graph,
            evidence_collector=collect,
        )

    def evidence_packets(revision=None):
        return [
            payload["nf_pedidos_periodo_v1"]
            for row in store.rows("Meta_Ads_Diario", revision=revision)["rows"]
            if "nf_pedidos_periodo_v1" in (payload := json.loads(row["payload_api_json"]))
        ]

    finish(store, begin(store))
    previous_packets = []
    for apply in [False, True, True]:
        target = PostgresStore(client, readonly=not apply)
        report = collect_metrics(target, apply)
        assert not report["partial"], report
        if apply:
            staged_packets = evidence_packets(target.revision)
            assert len(staged_packets) == 1
            assert evidence_packets() == previous_packets
            assert target.finish(complete=True)["state"] == "READY"
            assert evidence_packets() == staged_packets
            if previous_packets:
                assert staged_packets == previous_packets
            previous_packets = staged_packets
        else:
            assert store.info()["version"] == 1
            assert evidence_packets() == []
    assert session.lost
    assert len(store.rows("BI_Meta_Resultados")["rows"]) == 4
    assert len(store.rows("Controle")["rows"]) == 1
    assert report["summary"]["updated"] == 0

    ready = store.info()["version"]
    with store.connect() as conn:
        grants(conn, "FARMA")
        revision = str(
            conn.execute(
                "SELECT execucao FROM controle.nf_publicacoes WHERE segmento='FARMA'"
            ).fetchone()["execucao"]
        )
    update_farma_report(store, revision, destinations=True)
    reader = Reader(DSN, "homologacao", "FARMA")

    def published():
        rows = reader.query(
            PERIOD[1], ["conversas_meta"], "2026-11-01", "2026-11-04", [], {}
        )["rows"]
        return Decimal(rows[0][0])

    assert published() == 10
    del values["2026-11-02"]
    pending = PostgresStore(client, purpose="meta")
    rejected = collect_metrics(pending, True)
    assert rejected["status"] == "conversas_meta_pendentes"
    assert not rejected["applied"]
    assert store.info()["version"] == ready
    assert published() == 10
    assert store.abort(pending.revision)["state"] == "ABORTADA"

    values["2026-11-02"] = "0"
    recovered = PostgresStore(client, purpose="meta")
    corrected = collect_metrics(recovered, True)
    assert corrected["applied"], corrected
    assert recovered.finish(complete=True)["state"] == "READY"
    assert published() == 8


def test_cac_counts_distinct_buyers_across_ads_by_click_date(store):  # noqa: F811
    with store.connect() as conn:
        grants(conn, "FARMA")
    rev = begin(store)
    facts, daily = [], []
    for account in ("same", "different", "legacy", "unknown"):
        for ad in ("1", "2"):
            for day in ("2026-11-30", "2026-12-01"):
                base = dict(
                    chave=f"{account}-{ad}-{day}",
                    segmento="FARMA",
                    classificacao="FARMA",
                    conta_id=account,
                    anuncio_id=ad,
                    data=day,
                    moeda="BRL",
                    fuso="America/Belem",
                    politica_atribuicao="A",
                )
                facts.append(
                    row(
                        "BI_Meta_Resultados",
                        **base,
                        impressoes=1,
                        investimento_original="250.00",
                        investimento_atribuivel="216.93",
                        eventos_ctwa=1,
                    )
                )
                payload = {
                    "nf_destino_v1": dict(configurado="FARMA", eventos={"WA_1": 1})
                }
                if day == "2026-12-01":
                    purchase = dict(
                        abertura=day,
                        emissao=day,
                        receita="156.10",
                        vinculo="direto",
                        compra_anterior="2026-11-01",
                    )
                    packet = payload["nf_pedidos_periodo_v1"] = dict(
                        coletado_em="2026-12-10T00:00:00+00:00",
                        inicio="2026-11-01",
                        fim=day,
                        cobertura="conferida",
                        pedidos=[purchase],
                    )
                    if account != "legacy":
                        packet["criterio"] = "clique_168h"
                        packet["geracao"] = "7aa50f90-9b7b-4b38-89fe-bc07346ec756"
                        packet["quantidade_pedidos"] = 1
                        purchase["pedido"] = f"{account}-{ad}"
                        purchase["clique"] = "2026-11-30"
                        if account != "unknown":
                            purchase["comprador"] = (
                                ad if account == "different" else "x"
                            )
                daily.append(
                    row("Meta_Ads_Diario", **base, payload_api_json=json.dumps(payload))
                )
    batch(store, rev, "BI_Meta_Resultados", facts)
    batch(store, rev, "Meta_Ads_Diario", daily)
    finish(store, rev)
    update_farma_report(store, rev, destinations=True)
    reader = Reader(DSN, "homologacao", "FARMA")
    fields = [
        "conta_id",
        "pedidos_atribuidos_periodo",
        "receita_atribuida_periodo",
        "cpa_periodo",
        "roas_periodo",
        "primeiros_clientes_periodo",
        "clientes_atribuidos_no_periodo",
        "cac_periodo",
        "status_cac_periodo",
    ]

    def summary(day):
        rows = reader.query(PERIOD[1], fields, day, day, [], {})["rows"]
        return {account: values for account, *values in rows}

    november = summary("2026-11-30")
    for account, customers, cac in (("same", 1, "433.86"), ("different", 2, "216.93")):
        values = november[account]
        numbers = [Decimal(str(x)) for x in values[:-1]]
        assert numbers[:3] == [2, Decimal("312.20"), Decimal("216.93")]
        assert numbers[3].quantize(Decimal("0.01")) == Decimal("0.72")
        assert numbers[4:] == [0, customers, Decimal(cac)]
        assert values[-1] is None
    assert november["legacy"] == [None] * 7 + ["Sem dados suficientes"]
    assert [Decimal(str(x)) for x in november["unknown"][:3]] == [
        2, Decimal("312.20"), Decimal("216.93")
    ]
    assert november["unknown"][-3:] == [None, None, "Sem dados suficientes"]
    december = summary("2026-12-01")
    assert Decimal(december["same"][0]) == 0
    assert Decimal(december["same"][5]) == 0
    assert december["same"][-2:] == [None, "Sem comprador atribuído"]
    assert december["legacy"] == [None] * 7 + ["Sem dados suficientes"]
    with pytest.raises(StorageError):
        reader.query(PERIOD[0], ["comprador"], "2026-11-30", "2026-11-30", [], {})
    with store.connect() as conn:
        conn.execute("SET LOCAL ROLE nf_ds_farma_read")
        legacy = conn.execute(
            "SELECT * FROM farma.ds_atribuicao_periodo_v1('2026-11-30','2026-11-30',true) "
            "WHERE conta_id='same'"
        ).fetchone()
        assert legacy["pedidos"] == 2
        assert "compradores" not in legacy
        assert conn.execute(
            "SELECT compradores FROM farma.ds_atribuicao_periodo_v2('2026-11-30','2026-11-30',true) "
            "WHERE conta_id='same'"
        ).fetchone()["compradores"] == 1


def test_period_validates_links_and_generation_before_filtering_ads(store):  # noqa: F811
    with store.connect() as conn:
        grants(conn, "FARMA")
    revision = begin(store)
    facts, daily = [], []
    day = "2026-11-02"
    generation = "7aa50f90-9b7b-4b38-89fe-bc07346ec756"

    def ad(account, orders, *, number="1", date=day, zone="America/Belem", **changes):
        base = dict(
            chave=account + number,
            conta_id=account,
            anuncio_id=number,
            segmento="FARMA",
            classificacao="FARMA",
            data=date,
            moeda="BRL",
            fuso=zone,
            politica_atribuicao="A",
        )
        facts.append(
            row(
                "BI_Meta_Resultados",
                **base,
                impressoes=1,
                investimento_original="10.00",
                investimento_atribuivel="10.00",
                eventos_ctwa=0,
            )
        )
        packet = dict(
            criterio="clique_168h",
            geracao=generation,
            coletado_em="2026-12-15T00:00:00+00:00",
            inicio="2026-11-01",
            fim="2026-12-05",
            cobertura="conferida",
            quantidade_pedidos=len({item["pedido"] for item in orders}),
            pedidos=orders,
        )
        packet.update(changes)
        payload = json.dumps({"nf_pedidos_periodo_v1": packet})
        if account == "broken":
            payload = "{"
        daily.append(row("Meta_Ads_Diario", **base, payload_api_json=payload))

    def purchase(key, **changes):
        item = dict(
            pedido=key,
            comprador="b1",
            clique=day,
            abertura=day,
            emissao=day,
            receita="156.10",
            vinculo="direto",
        )
        return item | changes

    ad("duplicate", [purchase("one"), purchase("one")])
    ad("nobuyer", [purchase("known"), purchase("anonymous", comprador="")])
    ad("short", [purchase("remaining")], quantidade_pedidos=2)
    ad("truncated", [], quantidade_pedidos=1)
    ad("nocount", [], quantidade_pedidos=None)
    ad("missing", [purchase("no1", vinculo=None), purchase("no2", vinculo="outro")])
    ad("partial", [purchase("good"), purchase("missing", pedido=None)])
    ad("amount", [purchase("conflict"), purchase("conflict", receita="42.50")])
    ad("otherad", [purchase("twice")])
    ad("otherad", [purchase("twice")], number="2", date="2026-11-01")
    ad("generation", [purchase("first")])
    ad(
        "generation",
        [purchase("second")],
        number="2",
        geracao="ed9d15c8-8c20-4a74-a493-602076c5afdd",
    )
    ad("mixed", [purchase("before")])
    ad("mixed", [purchase("after")], number="2", coletado_em="2026-12-16T00:00:00Z")
    ad("legacy", [purchase("legacy")], geracao=None)
    ad("broken", [])
    ad("days", [purchase("late", emissao="2026-12-02")])
    ad("dates", [purchase("invalid", clique="2026-11-31")])
    ad("badmoney", [purchase("nan", receita="NaN")])
    ad(
        "zone",
        [purchase("early", abertura="2026-11-01", emissao="2026-11-01")],
        zone="America/Noronha",
    )
    ad("belem", [purchase("early2", abertura="2026-11-01", emissao="2026-11-01")])
    for account, opening in (("previous", "2026-11-01"), ("year", "2025-11-02")):
        ad(account, [purchase(account + "-valid")])
        ad(account, [purchase(account + "-invalid", abertura=opening)], number="2")
    ad("overlap", [purchase("midnight", abertura="2026-11-01")], zone="America/Noronha")
    ad(
        "split",
        [purchase("no-common-click", abertura="2026-11-01", emissao="2026-11-09")],
        zone="America/Noronha",
    )
    ad("empty", [])
    batch(store, revision, "BI_Meta_Resultados", facts)
    batch(store, revision, "Meta_Ads_Diario", daily)
    finish(store, revision)
    update_farma_report(store, revision, destinations=True)
    with store.connect() as conn:
        totals = conn.execute(
            "SELECT * FROM farma.ds_atribuicao_periodo_v2(%s,%s,true)", (day, day)
        ).fetchall()
        details = conn.execute(
            """SELECT conta_id, count(pedido) n, sum((pedido->>'receita')::numeric) valor,
                      bool_and(completa) completa
               FROM farma.ds_atribuicao_linhas_v2(%s,%s) GROUP BY 1""",
            (day, day),
        ).fetchall()
        by_account = {r["conta_id"]: r for r in details}
        assert set(by_account) == {r["conta_id"] for r in facts}
        assert {r["conta_id"] for r in totals} == set(by_account)
        for r in totals:
            account = r["conta_id"]
            detail = by_account[account]
            complete = account in {"duplicate", "zone", "empty", "nobuyer", "overlap"}
            assert detail["completa"] is complete
            assert (r["parciais"] == 0) is (complete and account != "nobuyer")
            if account == "nobuyer":
                assert detail["n"] == r["pedidos"] == 2
                assert detail["valor"] == r["receita"] == Decimal("312.20")
                assert r["compradores"] is None
                assert r["primeiros"] is None
            elif account in {"duplicate", "zone", "partial", "short", "overlap", "previous", "year"}:
                assert detail["n"] == r["pedidos"] == r["compradores"] == 1
                assert detail["valor"] == r["receita"] == Decimal("156.10")
            elif account == "empty":
                assert (
                    detail["n"] == r["pedidos"] == r["compradores"] == r["receita"] == 0
                )
            else:
                assert detail["n"] == 0
                assert r["pedidos"] is r["compradores"] is r["receita"] is None
        conn.execute("SET LOCAL ROLE nf_ds_farma_read")
        assert not conn.execute(
            "SELECT has_function_privilege(current_user,"
            "'farma.ds_atribuicao_linhas_v2(date,date)','EXECUTE') AS permitido"
        ).fetchone()["permitido"]


def test_cac_requires_identifiable_ad_and_collection_after_facts(store):  # noqa: F811
    """Duas vendas da mesma geração. A mídia sobrevive a falhas da atribuição."""
    with store.connect() as conn:
        grants(conn, "FARMA")
    revision = begin(store)
    facts, daily = [], []
    day = "2026-11-02"
    collected = "2026-11-10T00:00:00-05:00"
    click = "2026-11-02T15:00:00+00:00"
    # conta, segundo ID, coleta, prova dos instantes, vendas comprovadas, integral
    cases = [
        ("empty", "", collected, False, 1, False),
        ("invalid", "12x", collected, False, 1, False),
        ("zeros", "000", collected, False, 1, False),
        ("long", "1" * 26, collected, False, 1, False),
        ("future", "2", "2026-10-01T00:00:00Z", False, None, False),
        ("before-click-day", "2", "2026-11-02T04:59:59Z", False, None, False),
        ("early", "2", "2026-11-03T00:00:00Z", False, 2, False),
        ("zone", "2", "2026-11-10T04:59:59Z", False, 2, False),
        ("closed", "2", collected, False, 2, True),
        ("before-sale", "2", "2026-11-02T15:00:04Z", True, None, False),
        ("before-limit", "2", "2026-11-09T14:59:59Z", True, 2, False),
        ("at-limit", "2", "2026-11-09T10:00:00-05:00", True, 2, True),
        ("before-opening", "2", collected, True, None, False),
        ("on-time", "2", collected, True, 2, True),
        ("late", "2", collected, True, None, False),
        ("invalid-time", "2", collected, True, None, False),
        ("invalid-end", "2", collected, True, 2, False),
    ]
    for account, second, cutoff, precise, _, _ in cases:
        for index, ad in enumerate(("001", second)):
            base = dict(
                chave=f"{account}-{index}", conta_id=account, anuncio_id=ad,
                segmento="FARMA", classificacao="FARMA", data=day, moeda="BRL",
                fuso="America/Bogota", politica_atribuicao="A",
            )
            facts.append(
                row(
                    "BI_Meta_Resultados", **base, impressoes=1, eventos_ctwa=0,
                    investimento_original="216.93", investimento_atribuivel="216.93",
                )
            )
            purchase = dict(
                pedido=f"{account}-{index}", comprador="b1", clique=day, abertura=day,
                emissao=day, receita="156.10", vinculo="direto",
            )
            packet = dict(
                criterio="clique_168h", geracao="7aa50f90-9b7b-4b38-89fe-bc07346ec756",
                coletado_em=cutoff, inicio=day, fim=day, cobertura="conferida",
                quantidade_pedidos=1, pedidos=[purchase],
            )
            if precise:
                packet["ultimo_clique_em"] = click
                purchase.update(
                    clique_em=click, abertura_em="2026-11-02T15:00:04+00:00",
                    emissao_em="2026-11-02T15:00:05+00:00",
                )
                if account == "before-opening":
                    purchase["emissao_em"] = "2026-11-02T15:00:03Z"
                elif account in {"on-time", "late"}:
                    purchase["emissao"] = "2026-11-09"
                    purchase["emissao_em"] = (
                        "2026-11-09T15:00:00Z" if account == "on-time" else "2026-11-09T15:00:01Z"
                    )
                elif account == "invalid-time":
                    purchase["emissao_em"] = "2026-11-31T15:00:05Z"
                elif account == "invalid-end":
                    packet["fim"] = "2026-11-11"
            payload = {
                "nf_pedidos_periodo_v1": packet,
                "nf_destino_v1": {"configurado": "FARMA", "eventos": {}},
            }
            daily.append(row("Meta_Ads_Diario", **base, payload_api_json=json.dumps(payload)))
    batch(store, revision, "BI_Meta_Resultados", facts)
    batch(store, revision, "Meta_Ads_Diario", daily)
    finish(store, revision)
    update_farma_report(store, revision, destinations=True)
    with store.connect() as conn:
        rows = conn.execute(
            """SELECT conta_id, investimento_comprovado, pedidos, receita, compradores,
                      parciais, n, completa
               FROM farma.ds_veiculacao_meta_v4(%s,%s,true)
               JOIN farma.ds_atribuicao_periodo_v2(%s,%s,true) USING(conta_id)
               JOIN (SELECT conta_id, count(pedido) n, bool_and(completa) completa
                     FROM farma.ds_atribuicao_linhas_v2(%s,%s) GROUP BY 1) d USING(conta_id)""",
            (day, day) * 3,
        ).fetchall()
    totals = {r["conta_id"]: r for r in rows}
    for account, _, _, _, count, complete in cases:
        r = totals[account]
        assert r["investimento_comprovado"] == Decimal("433.86"), account
        assert r["pedidos"] == count and r["n"] == (count or 0), account
        assert r["receita"] == (Decimal("156.10") * count if count else None), account
        assert r["compradores"] == (1 if count else None), account
        assert r["completa"] is complete and (r["parciais"] == 0) is complete, account


def publish_ambiguous_media(store):  # noqa: F811
    """Dados de contas independentes da mesma READY, incluindo mídia sem anúncio."""
    with store.connect() as conn:
        grants(conn, "FARMA")
    revision = begin(store)
    facts, daily = [], []
    day = "2026-11-02"
    for account, campaign, group, ads in (
        ("mixed", "555", "222", ("101", "", "")),
        ("unknown", "556", "223", ("", "")),
        ("clean", "557", "224", ("201",)),
        ("zeros", "558", "225", ("301", "00", "0")),
    ):
        for index, ad in enumerate(ads):
            base = dict(
                chave=f"{account}-{index}", conta_id=account, anuncio_id=ad,
                segmento="FARMA", classificacao="FARMA", data=day, moeda="BRL",
                fuso="America/Belem", politica_atribuicao="A",
            )
            identified = ad in {"101", "201", "301"}
            facts.append(
                row(
                    "BI_Meta_Resultados", **base, impressoes=1, eventos_ctwa=0,
                    investimento_original="216.93", investimento_atribuivel="216.93",
                    conversas_iniciadas_meta=1, pedidos_confirmados=1,
                    receita_confirmada="156.10", moeda_receita="BRL",
                )
            )
            orders = [
                dict(
                    pedido=f"p-{account}", comprador="b1", clique=day, abertura=day,
                    emissao=day, receita="156.10", vinculo="direto",
                )
            ] if identified else []
            payload = {
                "nf_pedidos_periodo_v1": dict(
                    criterio="clique_168h", geracao="7aa50f90-9b7b-4b38-89fe-bc07346ec756",
                    coletado_em="2026-11-11T00:00:00Z", inicio=day, fim=day,
                    cobertura="conferida" if identified else "dados_parciais",
                    quantidade_pedidos=len(orders), pedidos=orders,
                ),
                "nf_destino_v1": {"configurado": "FARMA", "eventos": {}, "cobertura": "COMPLETA"},
                "nf_atribuicao_comercial_v1": {
                    "pedidos_conversa_anuncio": 1, "receita_conversa_anuncio": "156.10",
                    "cobertura_comercial": True,
                },
            }
            daily.append(
                row(
                    "Meta_Ads_Diario", **base, campanha_id=campaign, conjunto_id=group,
                    payload_api_json=json.dumps(payload),
                )
            )
    batch(store, revision, "BI_Meta_Resultados", facts)
    batch(store, revision, "Meta_Ads_Diario", daily)
    finish(store, revision)
    update_farma_report(store, revision, destinations=True)
    return revision


def test_ambiguous_unidentified_grains_preserve_other_sales_and_accounts(store):  # noqa: F811
    publish_ambiguous_media(store)
    day = "2026-11-02"
    query = "SELECT * FROM farma.ds_veiculacao_meta_v4(%s,%s,%s)"

    def check_summary(conn):
        totals = {
            r["conta_id"]: r for r in conn.execute(query, (day, day, True)).fetchall()
        }
        assert set(totals) == {"mixed", "unknown", "clean", "zeros"}
        for account in ("mixed", "zeros"):
            summary = totals[account]
            assert summary["anuncios"] == 1
            assert summary["investimento_original"] is None
            assert summary["investimento_comprovado"] == Decimal("216.93")
            assert summary["dias_parciais"] > 0
            assert summary["conversas_meta_informadas"] == 1
            assert summary["pedidos_confirmados"] == summary["pedidos_conversa_anuncio"] == 1
            assert summary["cpa"] is summary["roas"] is None
        assert totals["unknown"]["investimento_comprovado"] is None
        assert totals["unknown"]["dias_parciais"] > 0
        assert totals["clean"]["investimento_original"] == Decimal("216.93")
        assert totals["clean"]["dias_parciais"] == 0
        details = conn.execute(query, (day, day, False)).fetchall()
        assert any(
            r["anuncio_id"] == "101" and r["investimento_comprovado"] == Decimal("216.93")
            for r in details
        )

    with store.connect() as conn:
        check_summary(conn)
        # O contrato dos lotes normaliza None para ''. Simule também JSON nulo
        # de uma origem legada, apenas durante a transação de teste.
        conn.execute("""UPDATE farma.nf_atuais
                        SET registro=jsonb_set(registro,'{anuncio_id}','null'::jsonb)
                        WHERE registro->>'anuncio_id'=''""")
        check_summary(conn)
        conn.rollback()
    fields = [
        "conta_id", "pedidos_atribuidos_periodo", "receita_atribuida_periodo",
        "cac_periodo", "cpa_periodo", "roas_periodo", "status_cac_periodo",
    ]
    rows = Reader(DSN, "homologacao", "FARMA").query(PERIOD[1], fields, day, day, [], {})["rows"]
    by_account = {account: values for account, *values in rows}
    for account in ("mixed", "zeros"):
        assert [Decimal(x) for x in by_account[account][:2]] == [1, Decimal("156.10")]
        assert by_account[account][2:] == [None, None, None, "Dados parciais"]
    assert by_account["unknown"][:5] == [None] * 5
    assert Decimal(by_account["clean"][2]) == Decimal("216.93")
    assert by_account["clean"][-1] is None
    with store.connect() as conn:
        conn.execute("""UPDATE farma.nf_atuais
                        SET registro=jsonb_set(registro,'{anuncio_id}','"101"'::jsonb)
                        WHERE registro->>'conta_id'='mixed'""")
        with pytest.raises(psycopg.errors.RaiseException, match="DS_ANUNCIOS_GRAO_AMBIGUO"):
            conn.execute(query, (day, day, True))
        conn.rollback()
