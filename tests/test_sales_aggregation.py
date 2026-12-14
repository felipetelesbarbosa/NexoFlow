"""Regressões do cálculo financeiro do Analytics com dados sintéticos."""

import unittest
from unittest.mock import patch

import analytics

DAY = "2026-12-01"
SNAPSHOT = {"snapshot_date": DAY, "updated_at": "2026-12-01T15:00:00-03:00"}


def order(number=1, **fields):
    return {
        "pedido_id": str(number),
        "pedido_chave": f"FARMALIDER:{number}",
        "data": DAY,
        "data_hora": DAY + "T10:00:00-03:00",
        "contact_uuid": "contato-sintetico",
        "farmalider_cliente_id": "1234",
        "status_confirmacao": "CONFIRMADO_API",
        "status_validacao": "OK",
        "farmalider_status_pedido": "2",
        "farmalider_forma_pagamento": "3",
        "valor_total_compra": "100.00",
        "farmalider_frete": "5.00",
        "primeiro_anuncio_id": "anuncio-sintetico",
        **fields,
    }


def item(position=1, **fields):
    return {
        "pedido_chave": "FARMALIDER:1",
        "item_chave": f"item-{position}",
        "produto_ordem": str(position),
        "produto_nome": "Produto",
        "data": DAY,
        "quantidade": "2",
        **fields,
    }


def summary(orders, items=()):
    return analytics.build_bi_summary_record([], orders, list(items), **SNAPSHOT)


class SalesAggregationTests(unittest.TestCase):
    def test_invalid_amount_cannot_turn_freight_into_a_sale(self):
        for field, value in (
            ("valor_total_compra", "produto-ilegível"),
            ("valor_total_compra", ""),
            ("valor_total_compra", "-1"),
            ("valor_total_compra", "0.001"),
            ("farmalider_frete", "NaN"),
            ("valor_total_faturamento", "Infinity"),
        ):
            record = order(**{field: value})
            with self.subTest(field=field, value=value):
                with self.assertRaisesRegex(ValueError, field) as error:
                    summary([record])
                self.assertNotIn("produto-ilegível", str(error.exception))
                with self.assertRaisesRegex(ValueError, field):
                    analytics.build_bi_order_rows([], [record], [], updated_at=DAY)

    def test_explicit_total_difference_preserves_source_and_is_logged_once(self):
        for field, expected in (("valor_total_faturamento", 106), ("total_api", 105)):
            with self.subTest(field=field):
                with self.assertLogs(level="WARNING") as log:
                    record = order(**{field: "106.00"})
                    result = summary([record, dict(record)])
                self.assertEqual(result["faturamento_total"], expected)
                self.assertEqual(len(log.output), 1)
                self.assertIn(field, log.output[0])
                self.assertIn("diferença=1.00", log.output[0])
                self.assertNotIn("FARMALIDER:1", log.output[0])
                self.assertNotIn("contato-sintetico", log.output[0])

    def test_closing_uses_issue_day_and_never_infers_settlement(self):
        completed = order(farmalider_confirmado_em="2026-12-02T10:00:00-03:00")
        pending = order(2, farmalider_status_pedido="-1", valor_total_compra="10.25")
        orders = [
            completed,
            dict(completed),
            pending,
            order(3, farmalider_status_pedido="0"),
            order(4, farmalider_status_pedido="3"),
            order(5, farmalider_forma_pagamento="0"),
            order(
                6, data="2026-11-30", farmalider_confirmado_em=SNAPSHOT["updated_at"]
            ),
            order(7, status_confirmacao="NAO_CONFIRMADO_API"),
        ]
        closing = {}
        result = analytics.build_bi_summary_record(
            [], orders, [], closing=closing, **SNAPSHOT
        )
        self.assertEqual(set(result), set(analytics.BI_SUMMARY_COLUMNS))
        self.assertEqual(result["pedidos_dia"], 3)
        self.assertEqual(result["faturamento_dia"], 225.25)
        self.assertEqual(result["faturamento_confirmado_api_dia"], 225.25)
        self.assertEqual(closing["data_emissao"], DAY)
        self.assertEqual(closing["candidatos_confirmacao"], 4)
        self.assertEqual(closing["valor_emitido"], "225.25")
        self.assertEqual(closing["valor_concluido"], "105.00")
        self.assertEqual(closing["valor_pendente_pagamento"], "15.25")
        self.assertIsNone(closing["valor_pago"])

    def test_replay_counts_one_order_and_one_copy_of_each_item_in_all_views(self):
        orders = [order(), order()]
        items = [item(), item(2), item(), item(2)]
        self.assertEqual(
            analytics.build_sales_metrics(orders, items),
            [[DAY, 1, 1, 1, "4", "100.00", "5.00", "105.00", "105.00"]],
        )
        sales = analytics.build_bi_sales_rows(orders, items, **SNAPSHOT)
        self.assertEqual(sales[0][1:12], [1, 1, 1, 4, 100, 5, 105, 105, 105, 105, 100])
        result = summary(orders, items)
        for key, expected in {
            "pedidos_total": 1,
            "pedidos_dia": 1,
            "clientes_compradores_total": 1,
            "faturamento_produtos_total": 100,
            "faturamento_frete_total": 5,
            "faturamento_total": 105,
            "faturamento_dia": 105,
            "faturamento_confirmado_api_dia": 105,
            "ticket_medio_dia": 105,
            "unidades_vendidas_dia": 4,
        }.items():
            self.assertEqual(result[key], expected, key)
        details = analytics.build_bi_order_rows(
            [], orders, items, updated_at=SNAPSHOT["updated_at"]
        )
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0][8], "2, 2")
        ads = analytics.build_bi_ads_rows([], orders, **SNAPSHOT)
        self.assertEqual(ads[0][9:12], [1, 1, 105])

    def test_order_id_aliases_and_legacy_keys_keep_their_items(self):
        alias = order(pedido_id="0001", pedido_chave="alias")
        legacy = order(2, pedido_id="", pedido_chave="legado")
        items = [
            item(),
            item(pedido_chave="alias", item_chave="chave-antiga"),
            item(2, pedido_chave="legado", quantidade="0.5"),
        ]
        for orders in ([order(), alias, legacy, legacy], [alias, legacy, order()]):
            self.assertEqual(
                analytics.build_sales_metrics(orders, items),
                [[DAY, 2, 2, 1, "2.5", "200.00", "10.00", "210.00", "210.00"]],
            )

            details = analytics.build_bi_order_rows([], orders, items, updated_at=DAY)
            self.assertEqual(len(details), 1)
            self.assertEqual(details[0][:2], ["FARMALIDER:1", "1"])
            self.assertEqual(details[0][8], "2")

    def test_order_conflicts_block_in_both_directions_without_personal_data(self):
        for changes in (
            {"valor_total_compra": "101.00"},
            {"valor_total_faturamento": "109"},
            {"farmalider_frete": "9"},
            {"farmalider_cliente_id": "5432"},
            {"data": "2026-12-02"},
            {"status_confirmacao": "CANCELADO_API"},
            {"farmalider_forma_pagamento": "0"},
            {"pedido_id": "123"},
            {"pedido_chave": "alias", "farmalider_status_pedido": "3"},
        ):
            for orders in ([order(), order(**changes)], [order(**changes), order()]):
                with self.subTest(changes=changes):
                    with self.assertRaisesRegex(ValueError, "conflitante") as failure:
                        summary(orders)
                    self.assertNotIn("contato-sintetico", str(failure.exception))
                    self.assertNotIn("FARMALIDER:1", str(failure.exception))

    def test_item_conflict_blocks_both_summary_and_details(self):
        items = [item(), item(quantidade="99")]
        with self.assertRaisesRegex(ValueError, "conflitante"):
            summary([order()], items)
        with self.assertRaisesRegex(ValueError, "conflitante"):
            analytics.build_bi_order_rows([], [order()], items, updated_at=DAY)

    def test_reused_item_id_with_another_order_or_position_blocks(self):
        for changed in (
            item(pedido_chave="FARMALIDER:2"),
            item(produto_ordem="2"),
            item(pedido_id="2"),
        ):
            with (
                self.subTest(changed=changed),
                self.assertRaisesRegex(ValueError, "conflitante"),
            ):
                summary([order(), order(2)], [item(), changed])

    def test_unkeyed_legacy_items_are_not_merged_by_product_or_quantity(self):
        line = item(item_chave="", produto_ordem="")
        self.assertEqual(summary([order()], [line, line])["unidades_vendidas_dia"], 4)

    def test_total_and_daily_preserve_explicit_revenue_and_exclude_cancellations(self):
        orders = [
            order(valor_total_faturamento="104.99"),
            order(2, data="2026-11-30"),
            order(3, farmalider_forma_pagamento="0"),
        ]
        result = summary(orders * 2, [item(pedido_chave="FARMALIDER:3")])
        self.assertEqual(result["pedidos_total"], 2)
        self.assertEqual(result["pedidos_dia"], 1)
        self.assertEqual(result["faturamento_total"], 209.99)
        self.assertEqual(result["ticket_medio_dia"], 104.99)
        self.assertEqual(result["unidades_vendidas_dia"], 0)

    def test_summary_validates_and_splits_the_amount_once_per_unique_order(self):
        orders = [order(number) for number in range(1, 1001)]
        with (
            patch.object(
                analytics, "_order_revenue_parts", wraps=analytics._order_revenue_parts
            ) as split,
            patch.object(
                analytics,
                "_sales_order_is_valid",
                wraps=analytics._sales_order_is_valid,
            ) as validate,
        ):
            result = summary(orders)
        self.assertEqual(result["faturamento_total"], 105000)
        self.assertEqual((split.call_count, validate.call_count), (1000, 1000))
