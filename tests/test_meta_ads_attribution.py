"""Regressões comerciais FARMA sem clientes ou credenciais reais."""

import json
import os
import tempfile
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from meta_ads_attribution import (
    FLOWS_SOURCE,
    PAYLOAD_KEY,
    PERIOD_KEY,
    Conversation,
    Room,
    apply_attribution,
    attach_period_evidence,
    audit_conversations,
    load_conversations,
    optional_room_export,
)
from tests.test_delivery_spreadsheets import ROOM_HEADERS


def moment(day, hour=10, minute=0, second=0):
    return datetime(2026, 11, day, hour, minute, second, tzinfo=UTC)


def facts():
    return {
        "Meta_Ads_Diario": [
            dict(
                conta_id="account",
                anuncio_id=ad,
                data=moment(day).date().isoformat(),
                fuso="America/Belem",
                segmento="FARMA",
                classificacao="FARMA",
                payload_api_json="{}",
            )
            for ad, day in (("a", 1), ("b", 2), ("c", 4))
        ]
    }


def event(ad, uid, at, *, conversation_id=None):
    return dict(
        segment="FARMA",
        event_id=ad + uid + at.isoformat(),
        contact_uuid=uid,
        contact_urn=f"whatsapp:{uid}",
        link_status="unique",
        conversation_id=conversation_id,
        ad_id=ad,
        date=at.isoformat(),
    )


def order(oid, owner, uid, at):
    return dict(
        pedido_id=oid,
        pedido_chave=f"FARMA:{oid}",
        status_confirmacao="CONFIRMADO_API",
        status_validacao="OK",
        farmalider_status_pedido="2",
        farmalider_forma_pagamento="1",
        farmalider_cliente_id=owner,
        contact_uuid=uid,
        farmalider_emissao=at.isoformat(),
    )


def historical(oid, owner, uid, day, value="19.50", state="valido"):
    return dict(
        pedido_id=oid,
        segmento="FARMA",
        vigente="Sim",
        cliente_id=owner,
        contato_weni=uid,
        data=day.isoformat(),
        faturamento=value,
        estado=state,
    )


def apply(
    tables, touches, orders, history, rooms, conversations, *, start="2020-01-01"
):
    return apply_attribution(
        tables,
        touches,
        orders,
        history,
        [
            dict(
                segmento="FARMA",
                vigente="Sim",
                inicio=start,
                fim="2026-11-30",
                extracao="extraida",
                pendencias="0",
            )
        ],
        rooms,
        date(2026, 11, 1),
        date(2026, 11, 19),
        moment(20),
        lambda urns: {urn: conversations[urn] for urn in urns},
    )


def audit(tables, position):
    return json.loads(tables["Meta_Ads_Diario"][position]["payload_api_json"])[
        PAYLOAD_KEY
    ]


class ConversationAuditTests(unittest.TestCase):
    def setUp(self):
        self.conversations = {}
        self.events = []
        self.contacts = []
        self.media = [
            dict(
                segmento="FARMA",
                classificacao="FARMA",
                data="2026-11-02",
                conta_id="account",
                fuso="America/Belem",
                anuncio_id=ad,
                conversas_iniciadas_meta=count,
                investimento_atribuivel="25",
                moeda="BRL",
            )
            for ad, count in zip("1234", "2111", strict=True)
        ]
        self.coverage = [
            dict(
                segmento="FARMA",
                vigente="Sim",
                inicio="2026-11-01",
                fim="2026-11-15",
                extracao="extraida",
                pendencias="0",
                atualizado=moment(15, 9).isoformat(),
            )
        ]

    def add_conversation(self, ad, uid, owner, opening, *, human=True):
        urn = f"whatsapp:{uid}"
        conversation = Conversation(
            f"chat-{ad}-{uid}", opening, opening + timedelta(hours=1), human
        )
        self.events.append(event(ad, uid, opening))
        self.conversations.setdefault(urn, []).append(conversation)
        if owner:
            self.contacts.append(
                dict(
                    contact_uuid=uid,
                    farmalider_cliente_id=owner,
                    farmalider_cliente_status="CPF_CONFIRMADO",
                )
            )
        return conversation

    def run_audit(self, history=(), orders=(), raw=(), *, start=1, end=4, clock=None, **kwargs):
        return audit_conversations(
            {"BI_Meta_Resultados": self.media},
            self.events,
            self.contacts,
            orders,
            history,
            raw,
            self.coverage,
            self.conversations,
            None,
            date(2026, 11, start),
            date(2026, 11, end),
            clock or moment(15),
            **kwargs,
        )

    def test_checks_each_conversation_and_deduplicates_purchases_across_channels(self):
        self.add_conversation("1", "1", "77", moment(1))
        self.add_conversation("2", "1", "77", moment(1, 14))
        self.add_conversation("3", "2", "88", moment(2))
        self.add_conversation("4", "3", None, moment(3))
        self.add_conversation("pet", "7", "22", moment(2))
        self.events[-1]["segment"] = "PET"
        self.events.append(self.events[0])
        self.events.append(event("no-opening", "missing", moment(2)))
        history = [
            historical("direct", "77", "1", moment(1).date(), "25"),
            historical("cross-channel", "77", "", moment(8).date(), "50"),
            historical("too-late", "77", "", moment(8).date(), "75"),
            historical("cancelled", "88", "2", moment(3).date(), state="cancelado"),
        ]
        orders = [order("direct", "77", "1", moment(1, 10, 30))]
        raw = [
            dict(
                segment="FARMA",
                id=oid,
                owner="77",
                record=json.dumps(
                    dict(
                        segment="FARMA",
                        id=oid,
                        owner="77",
                        state="valido",
                        date=at.isoformat(),
                        revenue_cents=cents,
                    )
                ),
            )
            for oid, at, cents in (
                ("cross-channel", moment(8, 14), 5000),
                ("too-late", moment(8, 14, 0, 1), 7500),
            )
        ]
        result = self.run_audit(history, orders, raw, failed_urns={"whatsapp:missing"})
        self.assertEqual(
            result["situacoes"],
            dict(
                com_pedido=2,
                sem_pedido_apos_7d=1,
                em_acompanhamento=0,
                pendente_de_conferencia=1,
            ),
        )
        self.assertEqual(result["conversas_weni_identificadas"], 4)
        self.assertEqual(result["diferenca_meta_weni"], "1")
        self.assertEqual(result["eventos_sem_conversa_comprovada"], 1)
        self.assertEqual(result["eventos_com_falha_na_leitura_weni"], 1)
        self.assertEqual(result["pedidos_comprovados_distintos"], 2)
        self.assertEqual(result["pedidos_na_conversa_original"], 1)
        self.assertEqual(result["pedidos_apos_conversa_original_7d"], 1)
        self.assertEqual(result["pedidos_atribuidos_fora_do_periodo"], 1)
        self.assertEqual(result["pedidos_atribuidos_no_periodo"], 2)
        self.assertEqual(result["cpa_sobre_pedidos_comprovados"], "50")
        self.assertEqual(result["receita_atribuida_comprovada"], "75")
        self.assertEqual(result["roas_sobre_receita_comprovada"], "0.75")
        self.assertEqual(result["roas_na_conversa_original"], "0.25")
        self.assertEqual(result["cac_sobre_clientes_comprovados"], "100")

    def test_does_not_report_no_purchase_when_coverage_or_time_is_missing(self):
        self.add_conversation("1", "1", "77", moment(1))
        self.add_conversation("2", "2", "88", moment(9))
        history = [historical("sem-hora", "77", "1", moment(2).date())]
        result = self.run_audit(history, end=10)
        self.assertEqual(result["situacoes"]["em_acompanhamento"], 1)
        self.assertEqual(result["situacoes"]["pendente_de_conferencia"], 1)
        self.assertEqual(
            result["pendencias_por_motivo"], {"PEDIDO_SEM_EMISSAO_CONCILIADA": 1}
        )
        self.assertIsNone(result["roas_sobre_receita_comprovada"])
        self.assertIsNone(result["pedidos_atribuidos_no_periodo"])
        self.assertIsNone(result["cpa_sobre_pedidos_comprovados"])
        self.coverage[0]["atualizado"] = moment(8, 9, 59).isoformat()
        result = self.run_audit(end=10)
        self.assertEqual(result["situacoes"]["sem_pedido_apos_7d"], 0)
        self.assertEqual(
            result["pendencias_por_motivo"], {"COBERTURA_DE_PEDIDOS_INCOMPLETA": 1}
        )

    def test_overlapping_conversations_share_order_but_each_is_checked(self):
        self.add_conversation("1", "1", "77", moment(1))
        self.add_conversation("2", "1", "77", moment(2))
        sale = historical("sale", "77", "1", moment(3).date(), "50")
        orders = [order("sale", "77", "1", moment(3))]
        result = self.run_audit([sale], orders)
        self.assertEqual(result["situacoes"]["com_pedido"], 2)
        self.assertEqual(result["pedidos_comprovados_distintos"], 1)
        self.assertEqual(result["receita_atribuida_comprovada"], "50")

    def test_period_cac_is_independent_of_first_purchase_in_the_period(self):
        self.add_conversation("1", "1", "77", moment(2))
        history = [
            historical("previous", "77", "1", moment(1).date()),
            historical("attributed", "77", "1", moment(2).date()),
        ]
        orders = [
            order("previous", "77", "1", moment(1)),
            order("attributed", "77", "1", moment(2, 10, 30)),
        ]
        wide = self.run_audit(history, orders)
        self.assertEqual(wide["clientes_com_primeira_compra_atribuida_comprovada"], 0)
        self.assertEqual(wide["clientes_atribuidos_no_periodo"], 1)
        self.assertEqual(wide["cac_sobre_clientes_comprovados"], "100")
        evidence = {"1": []}
        narrow = self.run_audit(history, orders, start=2, period_evidence=evidence)
        self.assertEqual(len(evidence["1"]), 1)
        self.assertEqual(evidence["1"][0]["emissao"], "2026-11-02")
        self.assertEqual(evidence["1"][0]["compra_anterior"], "2026-11-01")
        self.assertNotIn("cliente_id", evidence["1"][0])
        self.assertNotIn("pedido_id", evidence["1"][0])
        self.assertEqual(narrow["clientes_com_primeira_compra_atribuida_comprovada"], 1)
        self.assertEqual(narrow["cac_sobre_clientes_comprovados"], "100")

    def test_period_cac_counts_distinct_official_buyers_across_ads(self):
        self.media = [
            dict(row, investimento_atribuivel="216.93", conversas_iniciadas_meta="1")
            for row in self.media[:2]
        ]
        for buyers in (1, 2):
            for recurring in (False, True):
                with self.subTest(buyers=buyers, recurring=recurring):
                    self.events, self.contacts, self.conversations = [], [], {}
                    history, orders = [], []
                    for i, ad in enumerate("12"):
                        uid = str(i % buyers + 1)
                        owner = f"owner-{uid}"
                        self.add_conversation(ad, uid, owner, moment(2, 10 + i * 3))
                        at = moment(2, 10 + i * 3, 15)
                        history.append(historical(ad, owner, uid, at.date(), "156.10"))
                        orders.append(order(ad, owner, uid, at))
                        if recurring and i < buyers:
                            oid = f"organic-{uid}"
                            history.append(
                                historical(oid, owner, uid, moment(1).date())
                            )
                            orders.append(order(oid, owner, uid, moment(1)))
                    evidence = {"1": [], "2": []}
                    result = self.run_audit(
                        history * 2, orders * 2, period_evidence=evidence
                    )
                    self.assertEqual(result["clientes_atribuidos_no_periodo"], buyers)
                    self.assertEqual(result["pedidos_atribuidos_no_periodo"], 2)
                    self.assertEqual(
                        result["receita_atribuida_anuncios_com_investimento"], "312.20"
                    )
                    self.assertEqual(result["cpa_sobre_pedidos_comprovados"], "216.93")
                    self.assertEqual(
                        result["cac_sobre_clientes_comprovados"],
                        "433.86" if buyers == 1 else "216.93",
                    )
                    self.assertEqual(
                        Decimal(result["roas_sobre_receita_comprovada"]),
                        Decimal("312.20") / Decimal("433.86"),
                    )
                    packets = evidence["1"] + evidence["2"]
                    self.assertEqual(len(packets), 2)
                    self.assertEqual(len({p["comprador"] for p in packets}), buyers)
                    self.assertEqual({p["pedido"] for p in packets}, {"p1", "p2"})
                    self.assertNotIn("owner-", json.dumps(packets))

    def test_generation_is_reused_or_replaced_for_all_ads_together(self):
        original = facts()
        for i, row in enumerate(original["Meta_Ads_Diario"], start=1):
            row.update(chave=str(i), anuncio_id=str(i), moeda="BRL", politica_atribuicao="A")
        evidence = {
            ad: [dict(pedido=f"p{i}", comprador="b1", receita="156.10")]
            for i, ad in enumerate("12", start=1)
        }
        report = dict(inicio="2026-11-01", fim="2026-11-04", status="conferida")

        def publish(previous, clock):
            current = deepcopy(original)
            attach_period_evidence(current, previous, report, evidence, clock)
            packets = [
                json.loads(row["payload_api_json"])[PERIOD_KEY]
                for row in current["Meta_Ads_Diario"]
            ]
            self.assertEqual(len({p["geracao"] for p in packets}), 1)
            self.assertEqual(len({p["coletado_em"] for p in packets}), 1)
            self.assertEqual([p["quantidade_pedidos"] for p in packets], [1, 1, 0])
            return current, packets[0]["geracao"]

        early, pending = publish({}, moment(12, 2, 59, 59))
        snapshot, generation = publish(early, moment(12, 3))
        self.assertNotEqual(generation, pending)
        self.assertEqual(publish(snapshot, moment(16)), (snapshot, generation))
        evidence["2"][0]["receita"] = "120.00"
        _, changed = publish(snapshot, moment(17))
        self.assertNotEqual(changed, generation)

    def test_account_click_day_controls_filter_even_if_emission_is_next_month(self):
        # 23h59min58 no fuso Meta, já no dia seguinte em Belém.
        click = moment(1, 4, 59, 58)
        self.media = [dict(self.media[0], data="2026-10-31", fuso="America/Bogota")]
        self.add_conversation("1", "1", "77", click + timedelta(seconds=4))
        self.events[0]["date"] = click.isoformat()
        at = moment(1, 5, 15)
        history = [historical("1", "77", "1", at.date())]
        orders = [order("1", "77", "1", at)]
        evidence = {"1": []}
        result = audit_conversations(
            {"BI_Meta_Resultados": self.media},
            self.events,
            self.contacts,
            orders,
            history,
            [],
            self.coverage,
            self.conversations,
            None,
            date(2026, 10, 31),
            date(2026, 10, 31),
            moment(15),
            period_evidence=evidence,
        )
        self.assertEqual(result["clientes_atribuidos_no_periodo"], 1)
        self.assertEqual(result["pedidos_atribuidos_fora_do_periodo"], 1)
        self.assertEqual(result["cac_sobre_clientes_comprovados"], "25")
        self.assertEqual(evidence["1"][0]["clique"], "2026-10-31")
        self.assertEqual(evidence["1"][0]["abertura"], "2026-11-01")
        self.assertEqual(evidence["1"][0]["emissao"], "2026-11-01")
        self.assertEqual(
            self.run_audit(history, orders)["conversas_weni_identificadas"], 0
        )

    def test_unidentified_ad_preserves_spend_but_does_not_confirm_a_sale(self):
        for invalid in ("", "000", "1x", "1" * 26):
            with self.subTest(invalid=invalid):
                self.events, self.contacts, self.conversations = [], [], {}
                self.media = [dict(self.media[0], anuncio_id=invalid, conversas_iniciadas_meta="1")]
                self.add_conversation(invalid, "1", "77", moment(2))
                result = self.run_audit(
                    [historical("p", "77", "1", moment(2).date())],
                    [order("p", "77", "1", moment(2, 10, 30))],
                )
                self.assertEqual(result["status"], "dados_parciais")
                self.assertEqual(result["investimento_brl"], "25")
                self.assertIsNone(result["pedidos_atribuidos_no_periodo"])
                self.assertIsNone(result["cac_sobre_clientes_comprovados"])

    def test_ambiguous_spend_keeps_only_identifiable_subtotal_and_suppresses_ratios(self):
        ad = dict(self.media[0], conversas_iniciadas_meta="1", investimento_atribuivel="216.93")
        self.add_conversation("1", "1", "77", moment(2))
        for first, second in (("", ""), (None, ""), ("00", "0"), ("X", "00")):
            with self.subTest(first=first, second=second):
                self.media = [ad, dict(ad, anuncio_id=first), dict(ad, anuncio_id=second)]
                report = self.run_audit(
                    [historical("p", "77", "1", moment(2).date(), "156.10")],
                    [order("p", "77", "1", moment(2, 10, 30))],
                )
                self.assertEqual(report["investimento_brl"], "216.93")
                self.assertEqual(report["pedidos_atribuidos_no_periodo"], 1)
                self.assertEqual(report["receita_atribuida_comprovada"], "156.10")
                self.assertEqual(report["status"], "dados_parciais")
                self.assertIsNone(report["cpa_sobre_pedidos_comprovados"])
                self.assertIsNone(report["cac_sobre_clientes_comprovados"])
                self.assertIsNone(report["roas_sobre_receita_comprovada"])
                self.assertIsNone(report["roas_na_conversa_original"])
        self.media = self.media[1:]
        self.assertIsNone(self.run_audit()["investimento_brl"])

    def test_audit_includes_exact_deadline_but_not_the_opening_delay(self):
        click = moment(2)
        self.add_conversation("1", "1", "77", click + timedelta(seconds=4))
        self.events[0]["date"] = click.isoformat()
        self.media = [dict(self.media[0], conversas_iniciadas_meta="1")]
        for seconds, count in ((0, 1), (1, 0)):
            at = click + timedelta(hours=168, seconds=seconds)
            result = self.run_audit(
                [historical("1", "77", "1", at.date())], [order("1", "77", "1", at)]
            )
            self.assertEqual(result["clientes_atribuidos_no_periodo"], count)
            self.assertEqual(result["pedidos_atribuidos_no_periodo"], count)
            self.assertEqual(result["situacoes"]["sem_pedido_apos_7d"], 1 - count)
        self.coverage.clear()
        result = self.run_audit()
        self.assertIsNone(result["clientes_atribuidos_no_periodo"])
        self.assertIsNone(result["receita_atribuida_comprovada"])
        self.assertIsNone(result["receita_atribuida_anuncios_com_investimento"])
        self.assertIsNone(result["cac_sobre_clientes_comprovados"])

    def test_collection_uses_exact_click_even_when_last_conversation_has_no_order(self):
        self.media = [
            dict(self.media[0], anuncio_id="101", conversas_iniciadas_meta="2")
        ]
        first, last = moment(2, 10), moment(2, 13)
        self.add_conversation("101", "1", "77", first + timedelta(seconds=4))
        self.events[0]["date"] = first.isoformat()
        self.add_conversation("101", "2", "88", last)
        sale = first + timedelta(seconds=5)
        history = [historical("p", "77", "1", sale.date())]
        orders = [order("p", "77", "1", sale)]
        for delta, count, status in [
            (sale - last - timedelta(seconds=1), None, "dados_parciais"),
            (sale - last, 1, "dados_parciais"),
            (timedelta(hours=168, seconds=-1), 1, "dados_parciais"),
            (timedelta(hours=168), 1, "conferida"),
        ]:
            with self.subTest(delta=delta):
                cutoff = last + delta
                self.coverage[0]["atualizado"] = cutoff.isoformat()
                evidence = {"101": []}
                report = self.run_audit(history, orders, clock=cutoff, period_evidence=evidence)
                self.assertEqual(report["status"], status)
                self.assertEqual(report["pedidos_atribuidos_no_periodo"], count)
                if count:
                    item = evidence["101"][0]
                    self.assertEqual(item["clique_em"], first.isoformat())
                    self.assertEqual(item["abertura_em"], (first + timedelta(seconds=4)).isoformat())
                    self.assertEqual(item["emissao_em"], sale.isoformat())
        self.assertEqual(report["ultimo_clique_em"], last.isoformat())

    def test_generation_does_not_reuse_a_collection_before_the_deadline_or_in_the_future(self):
        original = facts()
        original["Meta_Ads_Diario"] = [
            dict(row, anuncio_id=str(i), chave=str(i), moeda="BRL", politica_atribuicao="A")
            for i, row in enumerate(original["Meta_Ads_Diario"], start=1)
        ]
        report = dict(inicio="2026-11-01", fim="2026-11-04", status="conferida",
                      ultimo_clique_em=moment(2).isoformat())
        old = deepcopy(original)
        attach_period_evidence(old, {}, report, {}, moment(15))
        for observed in (moment(9, 9, 59, 59).isoformat(), moment(17).isoformat(), "inválida"):
            with self.subTest(observed=observed):
                for row in old["Meta_Ads_Diario"]:
                    payload = json.loads(row["payload_api_json"])
                    previous = payload[PERIOD_KEY]["geracao"]
                    payload[PERIOD_KEY]["coletado_em"] = observed
                    row["payload_api_json"] = json.dumps(payload)
                current = deepcopy(original)
                attach_period_evidence(current, old, report, {}, moment(16))
                packets = [
                    json.loads(row["payload_api_json"])[PERIOD_KEY]
                    for row in current["Meta_Ads_Diario"]
                ]
                self.assertEqual({p["coletado_em"] for p in packets}, {moment(16).isoformat()})
                self.assertEqual(len({p["geracao"] for p in packets}), 1)
                self.assertNotEqual(packets[0]["geracao"], previous)
                self.assertEqual({p["ultimo_clique_em"] for p in packets}, {moment(2).isoformat()})

    def test_missing_history_keeps_proven_cac_partial_and_missing_zone_blocks_it(self):
        self.add_conversation("1", "1", "77", moment(2))
        self.coverage.clear()
        history = [historical("1", "77", "1", moment(2).date())]
        orders = [order("1", "77", "1", moment(2, 10, 15))]
        partial = self.run_audit(history, orders)
        self.assertEqual(partial["status"], "dados_parciais")
        self.assertEqual(partial["cac_sobre_clientes_comprovados"], "100")
        self.assertIsNone(partial["clientes_com_primeira_compra_atribuida_comprovada"])
        self.media[0].pop("fuso")
        missing = self.run_audit(history, orders)
        self.assertEqual(missing["eventos_sem_conversa_comprovada"], 1)
        self.assertIsNone(missing["cac_sobre_clientes_comprovados"])

    def test_official_directory_can_confirm_identity_without_a_prior_purchase(self):
        from farmalider_customers import CustomerDirectory

        self.add_conversation("1", "1", None, moment(1))
        cpf = "52998224725"
        directory = CustomerDirectory(
            [{"id": "77", "cpf": cpf, "nome": "Pessoa de teste"}]
        )
        weni = [dict(uuid="1", fields={"cpf": cpf})]
        result = self.run_audit(weni_contacts=weni, directory=directory)
        self.assertEqual(result["situacoes"]["sem_pedido_apos_7d"], 1)
        weni.append(dict(uuid="2", fields={"cpf": cpf}))
        result = self.run_audit(weni_contacts=weni, directory=directory)
        self.assertEqual(result["situacoes"]["sem_pedido_apos_7d"], 0)
        self.assertEqual(
            result["pendencias_por_motivo"], {"CLIENTE_OFICIAL_NAO_CONFIRMADO": 1}
        )

    def test_a_failed_contact_read_does_not_skip_other_contacts(self):
        with patch("meta_ads_attribution.ReadOnlyEvidenceClient") as client:
            client.return_value.get_org.return_value = dict(
                name="Delivery FarmaLíder",
                timezone="America/Belem",
                uuid="11111111-1111-4111-8111-111111111111",
            )
            client.return_value.list_conversation_classifications.side_effect = [
                ValueError(),
                [],
            ]
            conversations, failed = load_conversations(
                "test", {"a", "b"}, moment(1), moment(15)
            )
            self.assertEqual(failed, {"a"})
            self.assertEqual(conversations, {"b": ()})
            client.return_value.close.assert_called_once()


class CommercialMetaTests(unittest.TestCase):
    def test_auto_discovers_download_and_reads_dates_from_finalized_rooms(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            downloads = root / "Downloads"
            downloads.mkdir()
            imports = root / "importacoes"
            imports.mkdir()
            book = Workbook()
            self.addCleanup(book.close)
            sheet = book.active
            sheet.title = "rooms"
            sheet.append(ROOM_HEADERS)
            sheet.append([
                "10000000-0000-4000-8000-000000000001", "Teste", "whatsapp:1",
                "2026-11-01 10:00:00", "2026-11-01 11:00:00", False,
                "['Pedido Finalizado']", "agent@example.test", "Delivery FarmaLíder", "",
            ])
            previous = imports / "Conversas_Delivery.xlsx"
            book.save(previous)
            sheet.append([
                "10000000-0000-4000-8000-000000000002", "Teste", "whatsapp:2",
                "2026-11-03 10:00:00", "2026-11-03 11:00:00", False,
                "['Pedido Finalizado']", "agent@example.test", "Delivery FarmaLíder", "",
            ])
            latest_valid = downloads / "Conversas_Delivery (1).xlsx"
            book.save(latest_valid)
            malformed = downloads / "Conversas_Delivery(2).xlsx"
            malformed.write_bytes(b"not an xlsx")
            for timestamp, path in enumerate((previous, latest_valid, malformed), 1_700_000_000):
                os.utime(path, (timestamp, timestamp))

            with patch.object(Path, "home", return_value=root):
                export, status = optional_room_export(
                    root,
                    {"inicio": "2026-10-01", "fim": "2026-10-31"},
                    date(2026, 11, 1),
                    date(2026, 11, 4),
                    moment(5),
                )

        self.assertEqual(status, "utilizado")
        start, end, rooms = export
        self.assertEqual((start, end), (date(2026, 11, 1), date(2026, 11, 3)))
        self.assertEqual(set(rooms), {"whatsapp:1", "whatsapp:2"})

    def test_flows_and_official_orders_attribute_without_an_export(self):
        tables = facts()
        direct = moment(1, 12)
        later = moment(4, 12)
        apply(
            tables,
            [event("a", "1", moment(1), conversation_id="11111111-1111-4111-8111-111111111111")],
            [order("10", "77", "1", direct), order("11", "77", "1", later)],
            [
                historical("10", "77", "1", direct.date(), "19.50"),
                historical("11", "77", "1", later.date(), "45.00"),
            ],
            None,
            {"whatsapp:1": (
                Conversation("11111111-1111-4111-8111-111111111111", moment(1), moment(1, 14), True),
                Conversation("later", moment(4, 11), moment(4, 13), True),
            )},
        )
        result = audit(tables, 0)
        self.assertEqual(result["origem_evidencia"], FLOWS_SOURCE)
        self.assertEqual(result["pedidos_conversa_anuncio"], 1)
        self.assertEqual(result["receita_conversa_anuncio"], "19.50")
        self.assertEqual(result["pedidos_apos_conversa_7d"], 1)
        self.assertEqual(result["receita_apos_conversa_7d"], "45.00")
        self.assertEqual(result["novos_clientes_anuncio"], 1)
        self.assertTrue(result["cobertura_comercial"])

    def test_flows_end_of_day_requires_actual_room_for_attribution(self):
        opened = moment(1, 21, 17)
        room = Room(moment(1, 21, 20), moment(1, 21, 47))
        day_end = moment(2, 2, 59, 59).replace(microsecond=999999)
        conversations = {"whatsapp:1": (Conversation("room", opened, day_end, True),)}
        for export, purchase, expected in (
            (None, moment(1, 22), None),
            ({"whatsapp:1": [room]}, moment(1, 21, 30), 1),
        ):
            with self.subTest(export=export is not None):
                tables = facts()
                apply(
                    tables,
                    [event("a", "1", opened)],
                    [order("10", "77", "1", purchase)],
                    [historical("10", "77", "1", purchase.date())],
                    export,
                    conversations,
                )
                result = audit(tables, 0)
                self.assertEqual(result["pedidos_conversa_anuncio"], expected)
                self.assertEqual(result["cobertura_comercial"], expected is not None)
                if export is None:
                    self.assertIsNone(result["receita_conversa_anuncio"])

    def test_partial_xlsx_counts_confirmed_sales_without_assuming_coverage(self):
        tables = facts()
        purchase = moment(1, 12)
        rooms = {"whatsapp:1": [Room(moment(1, 11), moment(1, 13))]}
        summary = apply(
            tables,
            [event("a", "1", moment(1)), event("a", "2", moment(1))],
            [order("10", "77", "1", purchase), order("11", "88", "2", purchase)],
            [
                historical("10", "77", "1", purchase.date()),
                historical("11", "88", "2", purchase.date()),
            ],
            rooms,
            {"whatsapp:1": (Conversation("a", moment(1), moment(1, 14), True),)},
        )
        result = audit(tables, 0)
        self.assertEqual(result["pedidos_conversa_anuncio"], 1)
        self.assertEqual(result["receita_conversa_anuncio"], "19.50")
        self.assertIsNone(result["pedidos_apos_conversa_7d"])
        self.assertFalse(result["cobertura_comercial"])
        self.assertEqual(summary["direto"], 1)
        self.assertEqual(summary["pedidos_pendentes_por_motivo"], {"SEM_ATENDIMENTO_COMPROVADO": 1})

    def test_flows_missing_human_or_unique_conversation_leaves_pending(self):
        purchase = moment(1, 12)
        for conversations in (
            (),
            (Conversation("bot", moment(1), moment(1, 14), False),),
            (
                Conversation("first", moment(1), moment(1, 14), True),
                Conversation("second", moment(1, 11), moment(1, 14), True),
            ),
        ):
            with self.subTest(conversations=len(conversations)):
                tables = facts()
                apply(
                    tables,
                    [event("a", "1", moment(1))],
                    [order("10", "77", "1", purchase)],
                    [historical("10", "77", "1", purchase.date())],
                    None,
                    {"whatsapp:1": conversations},
                )
                result = audit(tables, 0)
                self.assertIsNone(result["pedidos_conversa_anuncio"])
                self.assertIsNone(result["receita_conversa_anuncio"])
                self.assertFalse(result["cobertura_comercial"])

    def test_direct_beats_later_touch_and_duplicate_order_does_not_count_twice(self):
        tables = facts()
        original = "1f95f280-5b4c-42dd-9761-c6800ae8eabe"
        later = "1f95f280-5b4c-42dd-9761-c6800ae8eabf"
        purchase = moment(2, 11, 30)
        rooms = {"whatsapp:1": [Room(moment(2, 11), moment(2, 12))]}
        conversations = {
            "whatsapp:1": (
                Conversation(original, moment(1, 10, 0, 4), moment(2, 13), True),
                Conversation(later, moment(2, 12, 59), moment(3), False),
            )
        }
        touches = [event("a", "1", moment(1)), event("b", "1", moment(2, 10))]
        live = order("10", "77", "1", purchase)
        canonical = historical("10", "77", "1", purchase.date())
        summary = apply(
            tables, touches, [live, live], [canonical, canonical], rooms, conversations
        )
        self.assertEqual(summary["direto"], 1)
        self.assertEqual(summary["posterior"], 0)
        self.assertEqual(audit(tables, 0)["novos_clientes_anuncio"], 1)
        self.assertEqual(audit(tables, 0)["receita_conversa_anuncio"], "19.50")
        self.assertTrue(audit(tables, 0)["cobertura_comercial"])

    def test_other_conversation_uses_last_click_and_does_not_count_as_acquisition(self):
        tables = facts()
        purchase = moment(4, 12)
        rooms = {"whatsapp:1": [Room(moment(4, 11), moment(4, 13))]}
        conversations = {
            "whatsapp:1": (
                Conversation("a", moment(1, second=4), moment(1, 18), False),
                Conversation("b", moment(2, second=4), moment(2, 18), False),
                Conversation("c", moment(4), moment(4, 18), True),
            )
        }
        apply(
            tables,
            [event("a", "1", moment(1)), event("b", "1", moment(2))],
            [order("10", "77", "1", purchase)],
            [historical("10", "77", "1", purchase.date(), "82.40")],
            rooms,
            conversations,
        )
        self.assertEqual(audit(tables, 0)["pedidos_apos_conversa_7d"], 0)
        self.assertEqual(audit(tables, 1)["pedidos_apos_conversa_7d"], 1)
        self.assertEqual(audit(tables, 1)["receita_apos_conversa_7d"], "82.40")
        self.assertEqual(audit(tables, 1)["novos_clientes_anuncio"], 0)

    def test_first_purchase_uses_full_owner_history_and_incomplete_history_has_no_cac(
        self,
    ):
        purchase = moment(1, 12)
        rooms = {"whatsapp:1": [Room(moment(1, 11), moment(1, 13))]}
        conversations = {
            "whatsapp:1": (Conversation("a", moment(1, second=4), moment(1, 19), True),)
        }
        orders = [order("10", "77", "1", purchase)]
        history = [
            historical("03", "77", "other", date(2020, 4, 2)),
            historical("10", "77", "1", purchase.date()),
        ]
        for start, expected in [("2020-01-01", 0), ("2025-01-01", None)]:
            tables = facts()
            apply(
                tables,
                [event("a", "1", moment(1))],
                orders,
                history,
                rooms,
                conversations,
                start=start,
            )
            self.assertEqual(audit(tables, 0)["pedidos_conversa_anuncio"], 1)
            self.assertEqual(audit(tables, 0)["novos_clientes_anuncio"], expected)

    def test_tag_does_not_allocate_two_orders_in_the_same_unidentified_room(self):
        tables = facts()
        first, second = moment(1, 12), moment(1, 12, 30)
        rooms = {"whatsapp:1": [Room(moment(1, 11), moment(1, 13))]}
        conversations = {
            "whatsapp:1": (Conversation("a", moment(1, second=4), moment(1, 19), True),)
        }
        apply(
            tables,
            [event("a", "1", moment(1))],
            [order("1", "77", "1", first), order("2", "77", "1", second)],
            [
                historical("1", "77", "1", first.date()),
                historical("2", "77", "1", second.date()),
            ],
            rooms,
            conversations,
        )
        self.assertIsNone(audit(tables, 0)["pedidos_conversa_anuncio"])
        self.assertIsNone(audit(tables, 0)["pedidos_apos_conversa_7d"])
        self.assertIsNone(audit(tables, 0)["receita_conversa_anuncio"])
        self.assertFalse(audit(tables, 0)["cobertura_comercial"])

    def test_direct_purchase_is_limited_to_168_hours_even_with_long_open_room(self):
        click = moment(1)
        for delta, expected in (
            (timedelta(hours=168), 1),
            (timedelta(hours=168, seconds=1), 0),
            (timedelta(days=8, minutes=30), 0),
        ):
            with self.subTest(delta=delta):
                tables = facts()
                purchase = click + delta
                conversation = Conversation("chat", moment(1, second=4), moment(10), True)
                summary = apply(
                    tables, [event("a", "1", click)],
                    [order("1", "77", "1", purchase)],
                    [historical("1", "77", "1", purchase.date())],
                    None, {"whatsapp:1": [conversation]},
                )
                self.assertEqual(audit(tables, 0)["pedidos_conversa_anuncio"], expected)
                self.assertEqual(summary["pedidos_pendentes_por_motivo"], {})

    def test_daily_attribution_keeps_click_day_in_account_zone(self):
        tables = facts()
        first, second = tables["Meta_Ads_Diario"][:2]
        first.update(fuso="America/Bogota")
        second.update(fuso="America/Bogota", anuncio_id="a")
        click = moment(2, 4, 59, 58)
        purchase = moment(2, 5, 15)
        conversation = Conversation("chat", moment(2, 5, 0, 2), moment(2, 6), True)
        apply(
            tables, [event("a", "1", click)],
            [order("1", "77", "1", purchase)],
            [historical("1", "77", "1", purchase.date())],
            None, {"whatsapp:1": [conversation]},
        )
        self.assertEqual(audit(tables, 0)["pedidos_conversa_anuncio"], 1)
        self.assertEqual(audit(tables, 1)["pedidos_conversa_anuncio"], 0)

    def test_post_window_uses_click_and_is_inclusive(self):
        for extra, expected in ((0, 1), (1, 0)):
            tables = facts()
            opening = moment(1, second=4)
            purchase = moment(1) + timedelta(days=7, seconds=extra)
            rooms = {
                "whatsapp:1": [
                    Room(
                        purchase - timedelta(minutes=5), purchase + timedelta(minutes=5)
                    )
                ]
            }
            conversations = {
                "whatsapp:1": (
                    Conversation("a", opening, moment(1, 18), False),
                    Conversation(
                        "b",
                        purchase - timedelta(minutes=10),
                        purchase + timedelta(hours=1),
                        True,
                    ),
                )
            }
            apply(
                tables,
                [event("a", "1", moment(1))],
                [order("1", "77", "1", purchase)],
                [historical("1", "77", "1", purchase.date())],
                rooms,
                conversations,
            )
            self.assertEqual(audit(tables, 0)["pedidos_apos_conversa_7d"], expected)
