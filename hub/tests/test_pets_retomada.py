"""O porte só aceita revisões conhecidas, preservando a classificação parcial."""

from hashlib import sha256

import pytest
from operacao.pets import porte_retomada as porte


@pytest.mark.parametrize("modulo", porte.VERSOES)
def test_rejeita_outra_revisao(modulo):
    with pytest.raises(ValueError, match="origem"):
        porte.portar(modulo, b"outra revisao")


def test_recompra_falha_sem_reenvio(monkeypatch):
    origem = b'estado = "parcial" if report["unmatched"] or report["awaiting_no_retry"] else "conferido"'
    destino = origem.replace(b"if report", b'if report["failed_no_retry"] or report')
    monkeypatch.setitem(
        porte.VERSOES,
        "recompra",
        (sha256(origem).hexdigest(), sha256(destino).hexdigest()),
    )
    resultado = porte.portar("recompra", origem)
    assert resultado == destino
    assert porte.portar("recompra", resultado) == destino
