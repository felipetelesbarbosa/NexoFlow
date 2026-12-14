"""CPF e vínculo de pedidos oficiais a contatos, sem configuração ou transporte."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass


def cpf_checksum_valid(cpf: str) -> bool:
    if len(cpf) != 11 or not cpf.isascii() or not cpf.isdecimal() or cpf == cpf[0] * 11:
        return False

    def digit(base: str, factor: int) -> str:
        total = sum(
            int(n) * weight
            for n, weight in zip(base, range(factor, 1, -1), strict=False)
        )
        result = (total * 10) % 11
        return "0" if result == 10 else str(result)

    return cpf[9] == digit(cpf[:9], 10) and cpf[10] == digit(cpf[:10], 11)


def cpf_for_link(value: object) -> str:
    """Mantém os dígitos informados e só repõe zeros com verificadores válidos."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    text = re.sub(r"[.\-\s]", "", str(value or ""))
    if not re.fullmatch(r"[0-9]{1,11}", text) or not text.strip("0"):
        return ""
    padded = text.zfill(11)
    return padded if cpf_checksum_valid(padded) else text


def _full_name(value: object) -> str:
    if not isinstance(value, str) or any(c.isdigit() or c == "@" for c in value):
        return ""
    text = unicodedata.normalize("NFKD", value.casefold())
    parts = ["".join(c for c in token if c.isalpha()) for token in text.split()]
    parts = [part for part in parts if part]
    # Iniciais e preposições não comprovam um sobrenome.
    words = [
        p for p in parts if len(p) > 1 and p not in {"da", "de", "do", "das", "dos"}
    ]
    return " ".join(parts) if len(words) >= 2 else ""


def _phone_with_ddd(value: object) -> str:
    text = re.sub(r"^(?:tel|whatsapp):", "", str(value or "").strip())
    if not re.fullmatch(r"\+?[0-9 ()-]+", text):
        return ""
    digits = re.sub(r"\D", "", text)
    if len(digits) in (12, 13) and digits.startswith("55"):
        digits = digits[2:]
    elif text.startswith("+"):
        return ""
    if not re.fullmatch(r"[1-9][1-9][0-9]{8,9}", digits) or len(set(digits[2:])) == 1:
        return ""
    return digits


@dataclass(frozen=True, slots=True)
class ContactIdentity:
    """Evidência independente para o vínculo histórico com CPF inválido."""

    name: str
    phones: frozenset[str]
    email: str

    @classmethod
    def from_values(cls, name: object, phones: Iterable[object], email: object):
        address = email.strip().casefold() if isinstance(email, str) else ""
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", address):
            address = ""
        numbers = frozenset(number for p in phones if (number := _phone_with_ddd(p)))
        return cls(_full_name(name), numbers, address)

    def channels(self) -> Iterable[str]:
        yield from self.phones
        if self.email:
            yield self.email

    def matches(self, other: ContactIdentity) -> bool:
        return bool(
            self.name
            and self.name == other.name
            and (
                not self.phones.isdisjoint(other.phones)
                or (self.email and self.email == other.email)
            )
        )
