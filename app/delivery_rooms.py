"""Critérios de seleção e chave estável das salas do Delivery (Chats e XLSX)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from runtime_profile import segment

FARMA_ORDER_TAGS = {"pedido", "pedido finalizado", "pedido is deleted"}


def is_order_tag(value):
    """Select candidates by project. FARMA also accepts its historical aliases."""
    if not isinstance(value, str):
        return False
    raw = value.strip()
    label = " ".join(raw.casefold().split())
    if segment() == "PET":
        return label == "pedido"
    if label in FARMA_ORDER_TAGS:
        return True
    prefix = "pedido_is_deleted_"
    if not raw.casefold().startswith(prefix):
        return False
    timestamp = raw[len(prefix) :]
    if not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})",
        timestamp,
    ):
        return False
    return aware_datetime(timestamp) is not None


def aware_datetime(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result if result.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def delivery_ticket_key(chat_contact_uuid, opened, ended, *, fallback=""):
    """Stable local key shared by XLSX and API, independent of mutable tags."""
    try:
        contact_id = str(UUID(str(chat_contact_uuid)))
    except ValueError:
        return fallback
    dates = [aware_datetime(opened), aware_datetime(ended)]
    if any(value is None for value in dates):
        return fallback
    natural = [
        contact_id,
        *(value.astimezone(UTC).isoformat() for value in dates if value is not None),
    ]
    return str(uuid5(NAMESPACE_URL, "nexoflow:delivery:" + json.dumps(natural)))


def order_tag_status(names):
    if not any(is_order_tag(name) for name in names):
        return None
    if segment() == "PET" and any(
        " ".join(name.casefold().split()) in {"cancelamento", "pedido não concluído"}
        for name in names if isinstance(name, str)
    ):
        return "TAGS_PEDIDO_CONFLITANTES"
    return "CANDIDATO"
