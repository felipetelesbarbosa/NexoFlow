"""READY isolada e respostas CTWA sintéticas para os dois recortes aceitos."""

import json
import sys
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from psycopg.types.json import Jsonb

from tests.datastudio.test_ds_database import DSN, begin, finish, store  # noqa: F401

pytestmark = pytest.mark.skipif(not DSN, reason="PostgreSQL isolado")


def test_two_periods_on_same_published_snapshot(store, tmp_path, monkeypatch):  # noqa: F811
    from hub import synthetic_settings
    from hub.nexoflow_hub import commercial_feed as feed
    from hub.nexoflow_hub.real_read_probe import ACCOUNT

    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    monkeypatch.setenv("HUB_AMBIENTE", "homologacao")
    revision = begin(store)
    finish(store, revision)
    month = "2026-11-"
    sales = [(1, "149.00"), (6, "200.00"), (8, "112.20")]
    events = []
    classifications = {}

    with psycopg.connect(DSN) as conn:

        def insert(table, key, **fields):
            conn.execute(
                "INSERT INTO farma.nf_atuais VALUES (%s,%s,%s)",
                (table, key, Jsonb(fields)),
            )

        if not conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname='nf_fontes_farma_leitor'"
        ).fetchone():
            conn.execute("CREATE ROLE nf_fontes_farma_leitor LOGIN")
        conn.execute(
            Path("hub/fontes-atribuicao-farma.sql")
            .read_text()
            .replace(r"\set ON_ERROR_STOP on", "")
        )
        conn.execute(
            "UPDATE controle.nf_execucoes SET confirmado='2026-11-30T12:00Z' WHERE id=%s",
            (revision,),
        )
        package = []
        for day, spend, chats in [(1, "238.06", "61"), (6, "12.96", "9")]:
            insert(
                "BI_Meta_Resultados",
                str(day),
                data=month + f"{day:02}",
                segmento="FARMA",
                classificacao="FARMA",
                conta_id=ACCOUNT,
                moeda="BRL",
                fuso="America/Belem",
                politica_atribuicao="teste",
                anuncio_id="123",
                conversas_iniciadas_meta=chats,
                investimento_atribuivel=spend,
            )
        for i, (day, revenue) in enumerate(sales, 1):
            opening = month + f"{day:02}"
            order_day = month + f"{day + 1:02}"
            uid, conv = str(UUID(int=i)), str(UUID(int=i + 10))
            urn = "whatsapp:" + str(100000 + i)
            stamp = opening + "T15:00:00Z"
            events.append(
                dict(
                    date=stamp,
                    event_name="ctwa",
                    contact_urn=urn,
                    metadata=dict(
                        channel="test",
                        external_msg_id=str(i),
                        ctwa_id="click",
                        campaign_source="123",
                        conversation_id=conv,
                    ),
                )
            )
            classifications[urn] = [
                dict(
                    contact_urn=urn,
                    key="conversation_classification",
                    event_name="weni_nexus_data",
                    metadata=dict(
                        conversation_uuid=conv,
                        conversation_start_date=stamp,
                        conversation_end_date=opening + "T16:00:00Z",
                        human_support=True,
                    ),
                )
            ]
            insert(
                "Base_Contatos",
                uid,
                contact_uuid=uid,
                farmalider_cliente_id=str(i),
                farmalider_cliente_status="CPF_CONFIRMADO",
                contact_urn=urn,
            )
            for oid, when, value in [(str(i), order_day, revenue)] + (
                [("previous", "2025-10-30", "10.00")] if i == 3 else []
            ):
                insert(
                    "Historico_Pedidos",
                    oid,
                    segmento="FARMA",
                    estado="valido",
                    vigente="Sim",
                    data=when,
                    cliente_id=str(i),
                    pedido_id=oid,
                    contato_weni=uid,
                    faturamento=value,
                )
                record = dict(
                    segment="FARMA",
                    id=oid,
                    owner=str(i),
                    state="valido",
                    date=when + "T15:00:00Z",
                    revenue_cents=int(Decimal(value) * 100),
                )
                insert(
                    "Cache_history_orders",
                    oid,
                    segment="FARMA",
                    id=oid,
                    owner=str(i),
                    record=json.dumps(record),
                )
            package.append(
                dict(
                    abertura=opening,
                    emissao=order_day,
                    receita=revenue,
                    vinculo="posterior",
                )
            )
        insert(
            "Meta_Ads_Diario",
            "package",
            conta_id=ACCOUNT,
            moeda="BRL",
            fuso="America/Belem",
            politica_atribuicao="teste",
            anuncio_id="123",
            segmento="FARMA",
            classificacao="FARMA",
            data="2026-11-24",
            payload_api_json=json.dumps(
                dict(
                    nf_pedidos_periodo_v1=dict(
                        inicio="2026-11-01", fim="2026-11-24", pedidos=package
                    )
                )
            ),
        )
        insert(
            "BI_Cobertura_Historica",
            "window",
            segmento="FARMA",
            vigente="Sim",
            extracao="extraida",
            pendencias="0",
            atualizado="2026-11-30T10:00:00Z",
            inicio="2020-01-01",
            fim="2026-11-30",
        )
    secret = tmp_path / "dsn"
    secret.write_text(
        psycopg.conninfo.make_conninfo(DSN, options="-c role=nf_fontes_farma_leitor")
    )
    monkeypatch.setenv("HUB_ATRIBUICAO_DSN_FILE", str(secret))

    class Flows:
        def list_ctwa_events(self, *, after, before):
            return [
                r
                for r in events * 2
                if after
                <= datetime.fromisoformat(r["date"].replace("Z", "+00:00"))
                < before
            ]

        def list_conversation_classifications(self, urn, **kw):
            return classifications[urn]

    @contextmanager
    def source(_deadline):
        yield Flows()

    monkeypatch.setattr(feed, "weni_source", source)
    for day, expected in [
        (1, ("251.02", "70", 3, "461.20", "83.67", "1.84", 2, "125.51")),
        (6, ("12.96", "9", 2, "312.20", "6.48", "24.09", 1, "12.96")),
    ]:
        result = feed.commercial_period(
            date(2026, 11, day), date(2026, 11, 24), {"linhas_observadas": 2}, 999
        )
        keys = (
            "investimento_brl",
            "conversas",
            "pedidos",
            "receita",
            "cpa",
            "roas",
            "novos_clientes",
            "cac",
        )
        assert result["revisao"] == revision and result["pacotes_conciliados"]
        for key, target in zip(keys, expected, strict=True):
            assert Decimal(str(result[key])).quantize(Decimal(".01")) == Decimal(target)
    for count, state in [(0, "sem_veiculacao"), (1, "cobertura_incompleta")]:
        result = feed.commercial_period(
            date(2026, 12, 1), date(2026, 12, 1), {"linhas_observadas": count}, 999
        )
        assert result["situacao"] == state and result["cac"] is None
