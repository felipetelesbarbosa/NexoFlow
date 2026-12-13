"""Variações de valores/evidências; decisões reais, sem espelhar fixtures."""

from dataclasses import fields, replace
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from nexoflow_hub.orders import Item, OrderEvidence, evaluate_order

from pedido_utils import BUSINESS_TIMEZONE, is_order_sale


@pytest.fixture
def order():
    return OrderEvidence(
        "FARMA",
        "o1",
        "c1",
        "c1",
        "52998224725",
        "52998224725",
        "Nome Sintético",
        "Nome Sintético",
        "",
        "",
        datetime(2026, 1, 1, 13, tzinfo=BUSINESS_TIMEZONE),
        2,
        5,
        Decimal("7.25"),
        Decimal("55.75"),
        (
            Item("i1", "Produto", Decimal(2), Decimal("48.50")),
            Item("0", "", Decimal(1), Decimal("7.25")),
        ),
        confirmed=True,
        identity_matches=1,
    )


def at_day(order, day=25):
    return order.date + timedelta(days=day, hours=-1)


def test_values_shipping_units_and_no_double_freight(order):
    out = evaluate_order(order, "FARMA", at_day(order))
    assert (
        out["produtos"] == "48.50"
        and out["frete"] == "7.25"
        and out["faturamento"] == "55.75"
    )
    assert not out["alerta_total_divergente"]
    divergent = evaluate_order(
        replace(order, billed=Decimal("54.00")), "FARMA", at_day(order)
    )
    assert divergent["faturamento"] == "54.00" and divergent["alerta_total_divergente"]


def test_source_confirmation_is_explicit_and_not_assumed(order):
    without_proof = {
        f.name: getattr(order, f.name)
        for f in fields(OrderEvidence)
        if f.name != "confirmed"
    }
    unconfirmed = OrderEvidence(**without_proof)
    result = evaluate_order(unconfirmed, "FARMA", at_day(order))
    assert result["estado"] == "pendente" and result["venda"] is False


def test_unique_contact_is_not_assumed_without_match_count(order):
    without_count = OrderEvidence(
        **{
            f.name: getattr(order, f.name)
            for f in fields(OrderEvidence)
            if f.name != "identity_matches"
        }
    )
    result = evaluate_order(without_count, "FARMA", at_day(order))
    assert result["estado"] == "pendente" and result["venda"]
    assert not result["vinculo_weni"] and not result["recompra"]


@pytest.mark.parametrize("status", [-2, -1, 0, 4, 1, 2, 3, 999])
def test_shared_windows_statuses(order, status):
    result = evaluate_order(replace(order, status=status), "FARMA", at_day(order))
    assert result["venda"] == is_order_sale(
        {
            "farmalider_status_pedido": status,
            "farmalider_forma_pagamento": order.payment,
        }
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("owner_id", "other"),
        ("date", None),
        ("items", None),
        ("confirmed", False),
        ("freight", Decimal("NaN")),
    ],
)
def test_insufficient_evidence_never_becomes_confirmed_sale(order, field, value):
    result = evaluate_order(replace(order, **{field: value}), "FARMA", at_day(order))
    assert result["estado"] == "pendente" and not result["venda"]


@pytest.mark.parametrize(
    "changes",
    [
        {"identity_matches": 0},
        {"identity_matches": 2},
        {"contact_cpf": "11144477735"},
        {"contact_cpf": "00000000000"},
        {"contact_cpf": "malformado"},
    ],
)
def test_unproven_contact_blocks_recompra_without_dropping_official_sale(
    order, changes
):
    result = evaluate_order(replace(order, **changes), "FARMA", at_day(order))
    assert result["estado"] == "pendente" and result["motivo"]
    assert result["venda"] and result["faturamento"] == "55.75"
    assert not result["vinculo_weni"] and not result["recompra"]
    assert not result["venda_atribuida"]


@pytest.mark.parametrize("segment,days", [("FARMA", 25), ("PET", 30)])
def test_invalid_cpf_requires_full_name_and_independent_channel(order, segment, days):
    invalid = replace(
        order,
        segment=segment,
        cpf="12345678901",
        contact_cpf="12345678901",
        customer_name="Márcia da Silva",
        contact_name="MARCIA   DA SILVA",
        customer_phone="+55 91 99900-0001",
        contact_phone="(91) 99900-0001",
    )
    now = at_day(order, days)
    for changes in (
        {"customer_name": "Márcia", "contact_name": "Márcia"},
        {"contact_name": "Márcia Santos"},
        {"contact_name": ""},
        {"contact_phone": ""},
        {"contact_phone": "+55 11 99900-0001"},
        {"contact_phone": "99900-0001"},
        {"identity_matches": 2},
    ):
        result = evaluate_order(replace(invalid, **changes), segment, now)
        assert result["estado"] == "pendente", changes
        assert result["venda"] and not result["recompra"], changes
        assert not result["vinculo_weni"], changes
    email = replace(
        invalid,
        contact_phone="",
        customer_email="marcia@example.invalid",
        contact_email="Marcia@Example.Invalid",
    )
    for verified in (invalid, email):
        result = evaluate_order(verified, segment, now)
        assert result["vinculo_weni"] and result["recompra"]
    for unverified in (
        replace(email, customer_name="Márcia", contact_name="Márcia"),
        replace(email, customer_email="m@", contact_email="m@"),
    ):
        assert not evaluate_order(unverified, segment, now)["vinculo_weni"]


@pytest.mark.parametrize("segment,days", [("FARMA", 25), ("PET", 30)])
def test_marketing_recency_and_segment_product_scope(order, segment, days):
    current = replace(order, segment=segment)
    assert evaluate_order(current, segment, at_day(order, days))["recompra"]
    assert not evaluate_order(current, segment, at_day(order, days + 1))["recompra"]
    assert not evaluate_order(
        replace(current, opt_out=True, refusal_fields={"marketing_opt_in": "Sim"}),
        segment,
        at_day(order, days),
    )["recompra"]
    veterinary = replace(
        current, items=(Item("v1", "Ração para gatos", Decimal(1), Decimal("48.50")),)
    )
    assert evaluate_order(veterinary, segment, at_day(order, days))["recompra"] == (
        segment == "PET"
    )
