"""READY isolada e respostas CTWA sintéticas para conferir os dois recortes."""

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


@pytest.mark.parametrize(
    ("replay_parcial", "cobertura_publicada"),
    [(False, "dados_parciais"), (True, "dados_parciais"), (True, "conferida")],
)
def test_two_periods_on_same_published_snapshot(store, tmp_path, monkeypatch, replay_parcial, cobertura_publicada):  # noqa: F811
    from hub import synthetic_settings
    from hub.nexoflow_hub import commercial_feed as feed
    from hub.nexoflow_hub.real_read_probe import ACCOUNT

    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    monkeypatch.setenv("HUB_AMBIENTE", "homologacao")
    revision = begin(store)
    finish(store, revision)
    month = "2026-11-"
    sales = [(2, "149.00"), (6, "200.00"), (8, "112.20")]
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
            order_day = opening if i == 1 else month + f"{day + 1:02}"
            owner = 2 if replay_parcial and i == 3 else i
            uid, conv = str(UUID(int=owner)), str(UUID(int=i + 10))
            urn = "whatsapp:" + str(100000 + owner)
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
            classifications.setdefault(urn, []).append(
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
            )
            if owner == i:
                insert(
                    "Base_Contatos",
                    uid,
                    contact_uuid=uid,
                    farmalider_cliente_id=str(owner),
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
                    cliente_id=str(owner),
                    pedido_id=oid,
                    contato_weni=uid,
                    faturamento=value,
                )
                record = dict(
                    segment="FARMA",
                    id=oid,
                    owner=str(owner),
                    state="valido",
                    date=when + "T15:30:00Z",
                    revenue_cents=int(Decimal(value) * 100),
                )
                insert(
                    "Cache_history_orders",
                    oid,
                    segment="FARMA",
                    id=oid,
                    owner=str(owner),
                    record=json.dumps(record),
                )
            package.append(
                dict(
                    abertura=opening,
                    emissao=order_day,
                    receita=revenue,
                    vinculo="direto" if i == 1 else "posterior",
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
                        inicio="2026-11-01", fim="2026-11-24", pedidos=package, cobertura=cobertura_publicada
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
    if replay_parcial:
        events.pop(0)  # A READY mantém a venda, mas o replay não observa seu CTWA.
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
        assert result["revisao"] == revision
        diff = result["conferencia_pedidos"]
        if replay_parcial:
            assert result["pacotes_conciliados"] == (day == 6)
            missing = int(day == 1)
            assert diff["somente_ready"] == {"quantidade": missing, "receita_centavos": 14900 * missing}
            assert diff["etapa_observada_na_coorte_das_ausencias"] == ({"sem_ctwa_no_dia": 1} if missing else {})
            assert result["compradores_por_evidencia_historica"] == {
                "primeira_compra_comprovada": 0, "compra_anterior_comprovada": 1, "indeterminados": 0
            }
            if missing:
                assert diff["por_vinculo"]["ready"]["direto"] == {"quantidade": 1, "receita_centavos": 14900}
                assert "direto" not in diff["por_vinculo"]["replay"]
            assert result["pedidos"] == 2 and Decimal(result["receita"]) == Decimal("312.20")
            no_new = day == 6 and cobertura_publicada == "conferida"
            assert result["cac"] is None
            assert result["novos_clientes"] == (0 if no_new else None)
            assert result["situacao_cac"] == ("sem_novos_clientes" if no_new else "historico_incompleto")
            assert result["situacao"] == "cobertura_incompleta"
            continue
        assert result["pacotes_conciliados"] and diff["somente_ready"]["quantidade"] == 0
        for key, target in zip(keys, expected, strict=True):
            assert Decimal(str(result[key])).quantize(Decimal(".01")) == Decimal(target)
    if not replay_parcial:
        from hub.nexoflow_hub.classification_checkpoint import ClassificationPending
        from hub.nexoflow_hub.real_read_transport import ProbePending

        calls = []
        ordered = sorted(classifications)
        fail_at = ordered[1]

        def interrupted(self, urn, **_kwargs):
            calls.append(urn)
            yield from classifications[urn]
            if urn == fail_at:
                raise ProbePending("LIMITE_AMOSTRA_EXCEDIDO")

        def run_cached():
            return feed.commercial_period(
                date(2026, 11, 1), date(2026, 11, 24), {"linhas_observadas": 2}, 999,
                checkpoint_dir=tmp_path,
            )

        with monkeypatch.context() as patch:
            patch.setattr(Flows, "list_conversation_classifications", interrupted)
            with pytest.raises(ClassificationPending) as err:
                run_cached()
            counters = ("total", "confirmadas", "reaproveitadas")
            assert tuple(err.value.progress[k] for k in counters) == (3, 1, 0)
            assert err.value.progress["revisao"] == revision
            assert calls == ordered[:2]
            data = (tmp_path / "classificacoes-weni.sqlite3").read_bytes()
            assert not any(u.encode() in data for u in ordered)
            assert not any(e["metadata"]["conversation_id"].encode() in data for e in events)
            events.reverse()
            fail_at = None
            calls.clear()
            resumed = run_cached()
            assert calls == ordered[1:]
            assert tuple(resumed["classificacoes_weni"][k] for k in counters) == (3, 3, 1)
            assert resumed["pedidos"] == 3 and Decimal(resumed["receita"]) == Decimal("461.20")
            assert Decimal(resumed["cac"]) == Decimal("125.51") and resumed["pacotes_conciliados"]
            calls.clear()
            assert run_cached()["classificacoes_weni"]["reaproveitadas"] == 0
            assert calls == ordered
            events.reverse()
    if not replay_parcial:
        # Uma classificação registrada depois das 168 horas ainda pode comprovar
        # a abertura original. A emissão continua limitada pelo horário da compra.
        late_classification = datetime.fromisoformat("2026-11-25T10:00:00+00:00")
        original = Flows.list_conversation_classifications

        def after_registration(self, urn, *, after, before):
            return original(self, urn) if after <= late_classification < before else []

        monkeypatch.setattr(Flows, "list_conversation_classifications", after_registration)
        short = feed.commercial_period(
            date(2026, 11, 1), date(2026, 11, 2), {"linhas_observadas": 1}, 999
        )
        assert short["pedidos"] == 1 and Decimal(short["receita"]) == Decimal("149.00")
        # Outro anúncio abriu a mesma conversa antes do toque do anúncio pago.
        opening = events[0]
        events.append(dict(opening, date="2026-11-02T14:59:59Z",
                           metadata=dict(opening["metadata"], campaign_source="999", external_msg_id="other")))
        rival = feed.commercial_period(
            date(2026, 11, 1), date(2026, 11, 24), {"linhas_observadas": 2}, 999
        )
        assert rival["pedidos"] == 2 and Decimal(rival["receita"]) == Decimal("312.20")
        assert rival["conferencia_pedidos"]["somente_ready"]["receita_centavos"] == 14900
        assert rival["conferencia_pedidos"]["somente_replay"]["quantidade"] == 0
        assert rival["situacao"] == "cobertura_incompleta" and rival["cac"] is None

    for count, state in [(0, "sem_veiculacao"), (1, "cobertura_incompleta")]:
        result = feed.commercial_period(
            date(2026, 12, 1), date(2026, 12, 1), {"linhas_observadas": count}, 999
        )
        assert result["situacao"] == state and result["cac"] is None
