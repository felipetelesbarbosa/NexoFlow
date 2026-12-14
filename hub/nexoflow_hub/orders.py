"""Contrato interno normalizado. Não descreve uma rota histórica da FarmaLíder."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from business_identity import ContactIdentity, cpf_checksum_valid, cpf_for_link
from business_recompra import DAYS, refused_normalized, timing
from pedido_utils import (
    BUSINESS_TIMEZONE,
    is_order_sale,
    normalize_farmalider_payment_code,
)
from product_scope import is_animal_product


@dataclass(frozen=True)
class Item:
    code: str
    name: str
    quantity: Decimal
    total: Decimal


@dataclass(frozen=True)
class OrderEvidence:
    segment: str | None
    order_id: str
    customer_id: str
    owner_id: str
    cpf: str
    contact_cpf: str
    customer_name: str
    contact_name: str
    customer_phone: str
    contact_phone: str
    date: datetime | None
    status: int
    payment: int
    freight: Decimal
    billed: Decimal
    items: tuple[Item, ...] | None
    confirmed: bool = False
    identity_matches: int = 0
    refusal_fields: dict[str, str] = field(default_factory=dict)
    opt_out: bool = False
    customer_email: str = ""
    contact_email: str = ""


def normalized(value):
    return " ".join(
        "".join(
            c
            for c in unicodedata.normalize("NFKD", str(value))
            if not unicodedata.combining(c)
        )
        .casefold()
        .split()
    )


def _contact_issue(order: OrderEvidence) -> str:
    if type(order.identity_matches) is not int or order.identity_matches != 1:
        return "IDENTIDADE_NAO_COMPROVADA"
    source = cpf_for_link(order.cpf)
    target = cpf_for_link(order.contact_cpf)
    if not source or not target:
        return "CPF_MALFORMADO"
    if source != target:
        return "CPF_NAO_COMPROVADO"
    if not cpf_checksum_valid(source):
        customer = ContactIdentity.from_values(
            order.customer_name, [order.customer_phone], order.customer_email
        )
        contact = ContactIdentity.from_values(
            order.contact_name, [order.contact_phone], order.contact_email
        )
        if not customer.matches(contact):
            return "IDENTIDADE_INDEPENDENTE_AUSENTE"
    return ""


def evaluate_order(order: OrderEvidence | None, segment: str, now: datetime):
    def decision(state, reason):
        return {"estado": state, "motivo": reason, "venda": False, "recompra": False}

    if segment not in DAYS:
        raise ValueError("SEGMENTO_INVALIDO")
    if order is None:
        return decision("ignorado", "SEM_PEDIDO")
    if not order.confirmed:
        return decision("pendente", "FONTE_NAO_CONFIRMADA")
    if order.segment != segment:
        return decision("ignorado", "SEGMENTO_NAO_COMPROVADO")
    if (
        not order.order_id
        or not order.customer_id
        or order.owner_id != order.customer_id
    ):
        return decision("pendente", "IDENTIDADE_NAO_COMPROVADA")
    if (
        order.date is None
        or order.date.tzinfo is None
        or now.tzinfo is None
        or order.date > now
    ):
        return decision("pendente", "DATA_NAO_COMPROVADA")
    if order.items is None:
        return decision("pendente", "ITENS_AUSENTES")
    if not order.items:
        return decision("ignorado", "CANCELADO_SEM_ITENS")
    official = {
        "farmalider_status_pedido": order.status,
        "farmalider_forma_pagamento": order.payment,
    }
    if not is_order_sale(official):
        return decision("ignorado", "CANCELADO_OU_STATUS_INVALIDO")
    if normalize_farmalider_payment_code(order.payment) not in {
        str(i) for i in range(1, 7)
    }:
        return decision("pendente", "PAGAMENTO_NAO_COMPROVADO")
    amounts = [
        order.freight,
        order.billed,
        *(i.total for i in order.items),
        *(i.quantity for i in order.items),
    ]
    if any(not x.is_finite() or x < 0 for x in amounts) or any(
        i.quantity <= 0 for i in order.items
    ):
        return decision("pendente", "VALORES_INVALIDOS")
    shipping = [i for i in order.items if i.code == "0" and not i.name.strip()]
    if shipping and sum((i.total for i in shipping), Decimal(0)) != order.freight:
        return decision("pendente", "FRETE_NAO_COMPROVADO")
    products = [i for i in order.items if i not in shipping]
    if not products:
        return decision("pendente", "PRODUTOS_AUSENTES")
    eligible = (
        products
        if segment == "PET"
        else [
            i
            for i in products
            if not is_animal_product({"produto_nome": i.name, "produto_codigo": i.code})
        ]
    )
    clock = timing(
        order.date.astimezone(BUSINESS_TIMEZONE),
        now.astimezone(BUSINESS_TIMEZONE),
        DAYS[segment],
    )
    blocked = order.opt_out or refused_normalized(
        {k: normalized(v) for k, v in order.refusal_fields.items()}, segment
    )
    value = sum((i.total for i in products), Decimal(0))
    # Uma venda oficial do proprietário comprovado independe do contato Weni.
    issue = _contact_issue(order)
    return {
        "estado": "pendente" if issue else "validado",
        **({"motivo": issue} if issue else {}),
        "vinculo_weni": not issue,
        "venda": True,
        "produtos": str(value.quantize(Decimal("0.01"))),
        "frete": str(order.freight.quantize(Decimal("0.01"))),
        "faturamento": str(order.billed.quantize(Decimal("0.01"))),
        "alerta_total_divergente": value + order.freight != order.billed,
        "dias_recompra": DAYS[segment],
        "evento": clock["event_at"],
        "recompra": not issue
        and bool(eligible)
        and clock["due_today"]
        and clock["scheduled_future"]
        and not blocked,
        "bloqueio_marketing": blocked,
        "maioridade_exigida": segment == "FARMA",
        "venda_atribuida": False,
        "cobertura_historica": "nao_comprovada",
    }
