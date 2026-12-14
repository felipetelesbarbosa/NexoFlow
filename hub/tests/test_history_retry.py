"""Interrupção da leitura, sem repetir páginas confirmadas ou reter a reserva."""

import httpx
import pytest
from nexoflow_hub.history import SyntheticHistorySource
from nexoflow_hub.worker import run_once
from test_history import create
from test_hub import retry_now
from test_hub import settings as fixture_settings
from test_hub import store as fixture_store

settings = fixture_settings
store = fixture_store


def http_error(code):
    request = httpx.Request("GET", "https://fixture.invalid/")
    return httpx.HTTPStatusError(
        "omitido",
        request=request,
        response=httpx.Response(code, request=request, headers={"Retry-After": "90"}),
    )


@pytest.mark.parametrize(
    "failure",
    [ConnectionError(), httpx.ReadTimeout("omitido"), http_error(500), http_error(429)],
)
def test_temporaria_na_segunda_pagina_preserva_tarefa_e_ponto_seguro(
    store, monkeypatch, failure
):
    task = create(store, changes={"limite": 2, "quantidade_sintetica": 3})
    read = SyntheticHistorySource.get_pedidos_history
    pages = []

    def flaky(self, query, page):
        pages.append(page)
        if pages == [1, 2]:
            raise failure
        return read(self, query, page)

    monkeypatch.setattr(SyntheticHistorySource, "get_pedidos_history", flaky)
    assert run_once(store)
    with store.connect() as db:
        row = db.execute(
            """SELECT estado, erro,
                extract(epoch from (disponivel_em - atualizada_em)) as espera
                FROM hub.tarefas WHERE id=%s""",
            (task["id"],),
        ).fetchone()
        assert (
            row["estado"] == "aguardando"
            and row["erro"] == "FONTE_HISTORICO_TEMPORARIA"
        )
        if isinstance(failure, httpx.HTTPStatusError):
            assert row["espera"] >= 90
        assert db.execute("select * from hub.coordenacao").fetchall() == []
    assert not run_once(store)
    retry_now(store)
    assert run_once(store)
    result = store.get("PET", task["id"])
    assert result["estado"] == "concluida"
    assert result["resultado"]["received"] == 3
    assert result["resultado"]["faturamento_centavos"] == 24000
    assert pages == [1, 2, 2]


@pytest.mark.parametrize("failure", [http_error(401), ValueError("omitido")])
def test_nao_reagenda_rejeicao_permanente(store, monkeypatch, failure):
    task = create(store)

    def broken(*_):
        raise failure

    monkeypatch.setattr(SyntheticHistorySource, "get_pedidos_history", broken)
    with pytest.raises(RuntimeError, match="FALHA_INTERNA"):
        run_once(store)
    assert store.get("PET", task["id"])["estado"] == "falhou"
    retry_now(store)
    assert not run_once(store)
