"""A taxa diária mede confirmações sem converter pendências em vendas."""

import json
import unittest

from analytics import BI_SALES_COLUMNS, build_bi_sales_rows, parse_ultimo_pedido

DAY = "2026-12-12"
NOW = f"{DAY}T15:00:00-03:00"


def order(oid: int, *, confirmed: bool = False):
    payload = {
        "pedido_id": str(oid),
        "data_hora": NOW,
        "farmalider_status_pedido": 2,
        "valor_total_compra": "105.00",
        "produtos": [
            {
                "nome": "Produto",
                "quantidade": 1,
                "valor_unitario": "105.00",
                "valor_total": "105.00",
            }
        ],
    }
    if confirmed:
        payload["status_confirmacao"] = "CONFIRMADO_API"
    record, items = parse_ultimo_pedido(
        {"uuid": f"cliente-{oid}", "fields": {"ultimo_pedido": json.dumps(payload)}},
        NOW,
    )
    assert record is not None and record["status_validacao"] == "OK"
    return record, items


def daily(orders, items=()):
    rows = build_bi_sales_rows(orders, list(items), snapshot_date=DAY, updated_at=NOW)
    return {r[0]: dict(zip(BI_SALES_COLUMNS, r, strict=True)) for r in rows}


class SalesConfirmationTests(unittest.TestCase):
    def test_no_confirmation_base_is_distinct_from_zero_confirmations(self):
        pending, _ = order(1)
        self.assertEqual(daily([])[DAY]["taxa_confirmacao_pct"], "")
        self.assertEqual(daily([pending])[DAY]["taxa_confirmacao_pct"], 0)

    def test_pending_candidate_affects_only_confirmation_rate(self):
        confirmed, sold = order(1, confirmed=True)
        pending, awaiting = order(2)
        self.assertEqual(pending["status_confirmacao"], "NAO_CONFIRMADO_API")
        baseline = daily([confirmed], sold)[DAY]
        self.assertEqual(baseline["taxa_confirmacao_pct"], 100)
        self.assertEqual(baseline["ticket_medio"], 105)
        self.assertEqual(baseline["unidades_vendidas"], 1)
        result = daily([confirmed, pending], sold + awaiting)[DAY]
        self.assertEqual(result, dict(baseline, taxa_confirmacao_pct=50))

    def test_candidates_count_once_per_order_and_day(self):
        a, _ = order(1, confirmed=True)
        b, _ = order(2, confirmed=True)
        c, _ = order(3)
        yesterday = "2026-12-11"
        d, _ = order(4)
        d["data"] = yesterday
        result = daily([a, b, c, dict(c), d])
        self.assertEqual(result[DAY]["taxa_confirmacao_pct"], 66.67)
        self.assertEqual(result[yesterday]["taxa_confirmacao_pct"], 0)
        self.assertEqual(result[yesterday]["pedidos"], 0)
        self.assertEqual(result[yesterday]["faturamento_total"], 0)

    def test_ineligible_records_do_not_lower_confirmation_rate(self):
        confirmed, _ = order(1, confirmed=True)
        pending, _ = order(2)
        for change in (
            {"farmalider_status_pedido": "3"},
            {"farmalider_status_pedido": "99"},
            {"farmalider_forma_pagamento": "0"},
            {"farmalider_cancelamento": NOW},
            {"status_confirmacao": "CANCELADO_API"},
            {"status_confirmacao": "NAO_CONFIRMADO_SEM_PEDIDO_ID"},
            {"status_confirmacao": "PEDIDO_CLIENTE_DIVERGENTE_API"},
            {"status_validacao": "ERRO"},
            {"cpf_normalizado": "00000000000"},
            {"pedido_chave": ""},
        ):
            with self.subTest(change=change):
                result = daily([confirmed, dict(pending, **change)])
                self.assertEqual(result[DAY]["taxa_confirmacao_pct"], 100)
