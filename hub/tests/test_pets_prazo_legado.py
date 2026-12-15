from datetime import UTC, datetime, timedelta, timezone

import pytest
from operacao.pets.porte_prazo_legado import espera_incremental, portar

AGORA = datetime(2026, 12, 15, 16, 37, tzinfo=timezone(timedelta(hours=-3)))


def prazo(us):
    return {"reler_em": (AGORA + timedelta(microseconds=us)).isoformat()}


@pytest.mark.parametrize(
    "lista,us",
    [
        ([], 0),
        ([None], 0),
        ([prazo(-1)], 0),
        ([prazo(0)], 0),
        ([prazo(850000)], 850000),
        ([prazo(1000000)], 1000000),
        ([prazo(1000001)], 0),
        ([prazo(800000), prazo(100000), prazo(500000)], 500000),
        ([None, prazo(500), prazo(300)], 300),
        ([None, None, prazo(100)], 0),
        ([prazo(800000), {"noturno": "A"}], 0),
        ([prazo(800000), {"noturno": "A", "noturno_consumido": "A"}], 800000),
        ([{"reler_em": AGORA.astimezone(UTC).isoformat()}], 0),
    ],
)
def test_selecao(lista, us):
    assert espera_incremental(lista, AGORA) == us


def test_sem_sobrepor_outra_versao():
    with pytest.raises(ValueError, match="revisão"):
        portar(b"outra-versao")
