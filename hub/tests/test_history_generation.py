"""Tarefas distintas podem consultar a mesma janela durante uma retentativa."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest
from nexoflow_hub.history import (
    PgHistory,
    SyntheticHistorySource,
    run_history,
    validate_parameters,
)
from nexoflow_hub.worker import run_once
from psycopg.types.json import Jsonb
from test_history import CustomerSource, create, read_window
from test_hub import settings as fixture_settings
from test_hub import store as fixture_store

from order_history import HistoryError

settings = fixture_settings
store = fixture_store


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
@pytest.mark.parametrize("failed_page", [1, 2])
@pytest.mark.parametrize("restart", [False, True])
def test_interleaved_same_window_retries_own_page_and_keeps_own_receipt(
    store, monkeypatch, segment, failed_page, restart
):
    first = create(store, segment, dict(limite=2, quantidade_sintetica=3))
    second = create(
        store, segment, dict(limite=2, quantidade_sintetica=1, reiniciar=restart)
    )
    entered, release = Event(), Event()
    calls = []
    read = SyntheticHistorySource.get_pedidos_history

    def source(self, query, page):
        calls.append((self.count, page))
        if self.count == 3 and page == failed_page and not entered.is_set():
            entered.set()
            assert release.wait(20)
            raise TimeoutError()
        payload = read(self, query, page)
        if self.count == 1:
            row = payload["pedidos"][0]
            row["capa"].update(id=101, codCliente=20)
            row["itens"][0]["codPedido"] = 101
        return payload

    monkeypatch.setattr(SyntheticHistorySource, "get_pedidos_history", source)
    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(run_once, store)
        try:
            assert entered.wait(20)
            # A consulta ocorre fora de transação, com a reserva do segmento.
            assert not pool.submit(run_once, store).result(timeout=20)
        finally:
            release.set()
        assert running.result(timeout=20)
        assert store.get(segment, first["id"])["estado"] == "aguardando"
        with store.connect() as db:
            db.execute(
                "UPDATE hub.tarefas SET disponivel_em=clock_timestamp()+interval '1 hour' WHERE id=%s",
                (first["id"],),
            )
        before = store.checkpoints(first)
        assert pool.submit(run_once, store).result(timeout=20)
        other = store.get(segment, second["id"])
        assert other["estado"] == "concluida"
        assert other["resultado"]["received"] == 1
        assert other["resultado"]["faturamento_centavos"] == 8000
        assert before == store.checkpoints(first)
        with store.connect() as db:
            db.execute(
                "UPDATE hub.tarefas SET disponivel_em=clock_timestamp() WHERE id=%s",
                (first["id"],),
            )
        assert pool.submit(run_once, store).result(timeout=20)

    actual = store.get(segment, first["id"])
    assert actual["estado"] == "concluida"
    assert actual["resultado"]["received"] == actual["resultado"]["total"] == 3
    assert actual["resultado"]["faturamento_centavos"] == 24000
    assert actual["resultado"]["paginas_confirmadas"] == 2
    assert other["resultado"]["paginas_confirmadas"] == 1
    assert actual["resultado"]["saldo_segmento"]["faturamento_centavos"] == 32000
    assert store.get(segment, second["id"]) == other
    assert (
        calls
        == {
            1: [(3, 1), (1, 1), (3, 1), (3, 2)],
            2: [(3, 1), (3, 2), (1, 1), (3, 2)],
        }[failed_page]
    )
    first_steps = store.checkpoints(first)
    second_steps = store.checkpoints(second)
    assert list(first_steps) == [0, 1, 2]
    assert list(second_steps) == [0, 1]
    assert first_steps[0]["janela"] == second_steps[0]["janela"]
    assert first_steps[0]["geracao"] != second_steps[0]["geracao"]
    assert actual["resultado"]["geracao"] == first_steps[0]["geracao"]
    assert other["resultado"]["geracao"] == second_steps[0]["geracao"]
    with store.connect() as db:
        rows = db.execute(
            """SELECT janela, array_agg(pedido_id ORDER BY pedido_id) AS pedidos
               FROM hub.historico_recebidos WHERE segmento=%s GROUP BY janela""",
            (segment,),
        ).fetchall()
    assert {row["janela"]: row["pedidos"] for row in rows} == {
        first_steps[0]["geracao"]: ["1", "2", "3"],
        second_steps[0]["geracao"]: ["101"],
    }
    assert [first_steps[i]["pagina"] for i in (1, 2)] == [1, 2]
    assert second_steps[1]["pagina"] == 1


def test_sequential_change_of_source_rechecks_completed_window(store):
    first = create(store, changes={"quantidade_sintetica": 1})
    assert run_once(store)
    second = create(store, changes={"quantidade_sintetica": 3})
    assert run_once(store)
    assert store.get("PET", first["id"])["resultado"]["received"] == 1
    assert store.get("PET", second["id"])["resultado"]["received"] == 3
    assert list(store.checkpoints(second)) == [0, 1]


def test_same_parameters_queued_before_previous_completion_get_own_pages(store):
    params = dict(limite=2, quantidade_sintetica=3)
    first = create(store, changes=params)
    second = create(store, changes=params)
    for task in (first, second):
        assert run_once(store)
        assert store.get("PET", task["id"])["resultado"]["received"] == 3
        assert [store.checkpoints(task)[i]["pagina"] for i in (1, 2)] == [1, 2]
    assert (
        store.get("PET", second["id"])["resultado"]["saldo_segmento"]["pedidos_validos"]
        == 3
    )


def test_only_terminal_partial_task_can_lend_a_budget_cursor(store):
    params = dict(limite=2, quantidade_sintetica=3, max_paginas=1)
    first = create(store, changes=params)
    assert run_once(store)
    before = store.checkpoints(first)
    second = create(store, changes=params)
    assert run_once(store)
    after = store.checkpoints(second)
    assert before == store.checkpoints(first)
    assert before[1]["pagina"] == 1 and after[1]["pagina"] == 2
    assert before[0]["geracao"] != after[0]["geracao"]
    assert after[0]["geracao_base"] == before[0]["geracao"]
    assert after[0]["received"] == 2 and after[1]["received"] == 3
    assert store.get("PET", first["id"])["estado"] == "parcial"
    assert store.get("PET", second["id"])["estado"] == "concluida"


def test_resume_rejects_foreign_generation_before_fetch(store):
    create(store)
    item = store.claim()
    with pytest.raises(SystemExit):
        run_history(store, item, interrupt_after=1)
    with store.connect() as db:
        db.execute(
            """UPDATE hub.checkpoints SET resultado=jsonb_set(resultado,'{geracao}','"outra"')
               WHERE segmento=%s AND tarefa_id=%s AND etapa=1""",
            (item["segmento"], item["id"]),
        )
    before = store.checkpoints(item)
    with pytest.raises(HistoryError, match="RECIBO_DIVERGENTE_DA_GERACAO"):
        run_history(store, item, source=object())
    assert store.checkpoints(item) == before


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
@pytest.mark.parametrize("count", [0, 1, 3])
def test_restart_during_real_wait_does_not_replace_pending_page(
    store, monkeypatch, segment, count
):
    """A e B compartilham os IDs. Só B reinicia, sem adiantar o prazo de A."""
    from time import monotonic, sleep

    original = SyntheticHistorySource.get_pedidos_history
    calls = []

    def read(self, query, page):
        calls.append(page)
        if calls == [1, 2]:
            raise TimeoutError
        return original(self, query, page)

    monkeypatch.setattr(SyntheticHistorySource, "get_pedidos_history", read)
    first = create(store, segment, dict(limite=2, quantidade_sintetica=3))
    assert run_once(store)
    started_wait = monotonic()
    waiting = store.get(segment, first["id"])
    assert waiting["estado"] == "aguardando"
    before = store.checkpoints(first)
    assert list(before) == [0, 1]
    assert before[1]["received"] == 2 and before[1]["total"] == 3
    assert before[1]["next_page"] == 2
    second = create(
        store, segment, dict(limite=2, quantidade_sintetica=count, reiniciar=True)
    )
    assert second["criada_em"] < waiting["disponivel_em"]
    assert run_once(store)
    other = store.get(segment, second["id"])
    assert other["estado"] == "concluida"
    assert other["resultado"]["received"] == count
    assert other["resultado"]["faturamento_centavos"] == count * 8000
    assert store.get(segment, first["id"]) == waiting
    assert store.checkpoints(first) == before
    assert calls == [1, 2, 1] + ([2] if count == 3 else [])

    sleep(max(0.0, 2.1 - (monotonic() - started_wait)))
    assert run_once(store)
    after = store.checkpoints(first)
    assert list(after) == [0, 1, 2]
    assert before[1] == after[1]
    assert after[2]["pagina"] == 2 and after[2]["received"] == 3
    assert after[2]["geracao"] == before[0]["geracao"] != other["resultado"]["geracao"]
    assert calls == [1, 2, 1] + ([2] if count == 3 else []) + [2]
    result = store.get(segment, first["id"])
    assert result["estado"] == "concluida" and result["tentativa"] == 2
    assert result["resultado"]["received"] == result["resultado"]["total"] == 3
    assert result["resultado"]["faturamento_centavos"] == 24000
    assert result["resultado"]["saldo_segmento"]["faturamento_centavos"] == 24000
    assert store.get(segment, second["id"]) == other


@pytest.mark.parametrize(("cursor", "total"), [(1, 3), (2, 4)])
def test_resume_rejects_cursor_or_total_drift(store, cursor, total):
    create(store, changes=dict(limite=2, quantidade_sintetica=3))
    item = store.claim()
    with pytest.raises(SystemExit):
        run_history(store, item, interrupt_after=1)
    before = store.checkpoints(item)
    with store.connect() as db:
        db.execute(
            """UPDATE hub.historico_janelas SET proxima_pagina=%s,total=%s
               WHERE segmento=%s AND chave=%s""",
            (cursor, total, item["segmento"], before[0]["geracao"]),
        )
    with pytest.raises(HistoryError, match="RECIBO_DIVERGENTE_DA_GERACAO"):
        run_history(store, item, source=object())
    assert store.checkpoints(item) == before


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "geracao_ausente",
        "recibo_ausente",
        "geracao",
        "next_page",
        "total",
        "pages",
        "received",
        "status",
        "pagina",
        "vinculos",
        "resultado",
        "estado",
    ],
)
def test_only_proven_generation_can_lend_a_page(store, monkeypatch, segment, fault):
    params = dict(limite=2, quantidade_sintetica=3, max_paginas=1)
    first = create(store, segment, params)
    assert run_once(store)
    generation = store.checkpoints(first)[0]["geracao"]
    with store.connect() as db:
        if fault == "geracao_ausente":
            db.execute(
                """UPDATE hub.checkpoints SET resultado=resultado-'geracao'
                   WHERE tarefa_id=%s AND etapa=0""",
                (first["id"],),
            )
        elif fault == "recibo_ausente":
            db.execute(
                "DELETE FROM hub.checkpoints WHERE tarefa_id=%s AND etapa=1",
                (first["id"],),
            )
        elif fault == "vinculos":
            db.execute(
                """UPDATE hub.historico_recebidos SET pagina=2
                   WHERE janela=%s AND pedido_id='2'""",
                (generation,),
            )
        elif fault == "resultado":
            db.execute(
                """UPDATE hub.tarefas SET resultado=resultado-'received'
                   WHERE id=%s""",
                (first["id"],),
            )
        elif fault == "estado":
            db.execute(
                "UPDATE hub.tarefas SET estado='concluida' WHERE id=%s",
                (first["id"],),
            )
        elif fault:
            invalid = {"geracao": "outra", "status": "extraida"}.get(fault, 7)
            db.execute(
                """UPDATE hub.checkpoints SET resultado=jsonb_set(resultado,ARRAY[%s::text],%s)
                   WHERE tarefa_id=%s AND etapa=1""",
                (fault, Jsonb(invalid), first["id"]),
            )

    before = store.checkpoints(first)
    previous = store.get(segment, first["id"])
    calls = []
    read = SyntheticHistorySource.get_pedidos_history

    def track(self, query, page):
        calls.append(page)
        return read(self, query, page)

    monkeypatch.setattr(SyntheticHistorySource, "get_pedidos_history", track)
    second = create(store, segment, params)
    assert run_once(store)
    after = store.checkpoints(second)
    result = store.get(segment, second["id"])
    assert calls == ([1] if fault else [2])
    assert after[0]["geracao_base"] == (None if fault else generation)
    assert result["estado"] == ("parcial" if fault else "concluida")
    assert result["resultado"]["received"] == (2 if fault else 3)
    assert result["resultado"]["faturamento_centavos"] == (16000 if fault else 24000)
    assert store.checkpoints(first) == before
    assert store.get(segment, first["id"]) == previous


class _OtherSale(CustomerSource):
    def get_pedidos_history(self, query, page):
        data = super().get_pedidos_history(query, page)
        data["pedidos"][0]["itens"][0].update(valor=180, total=180)
        return data


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
@pytest.mark.parametrize("fault", [None, "ancestral", "base", "etapa_zero"])
def test_generation_chain_checks_intermediate_page_and_base(store, segment, fault):
    params = dict(limite=2, quantidade_sintetica=9, max_paginas=1)
    first = create(store, segment, dict(params, max_paginas=2))
    assert run_once(store)
    second = create(store, segment, params)
    assert run_once(store)
    third = create(store, segment, params)
    assert run_once(store)
    assert store.checkpoints(second)[1]["pagina"] == 3
    assert store.checkpoints(third)[1]["pagina"] == 4
    with store.connect() as db:
        if fault == "ancestral":
            db.execute(
                """UPDATE hub.checkpoints SET resultado=jsonb_set(resultado,'{received}','1')
                   WHERE tarefa_id=%s AND etapa=1""",
                (first["id"],),
            )
        elif fault == "base":
            db.execute(
                """UPDATE hub.checkpoints SET resultado=resultado-'geracao_base'
                   WHERE tarefa_id=%s AND etapa=0""",
                (second["id"],),
            )
        elif fault == "etapa_zero":
            db.execute(
                "DELETE FROM hub.checkpoints WHERE tarefa_id=%s AND etapa=0",
                (third["id"],),
            )
    before = [store.checkpoints(task) for task in (first, second, third)]
    fourth = create(store, segment, params)
    assert run_once(store)
    after = store.checkpoints(fourth)
    assert after[1]["pagina"] == (1 if fault else 5)
    assert after[1]["received"] == (2 if fault else 9)
    assert after[0]["geracao_base"] == (None if fault else before[2][0]["geracao"])
    assert [store.checkpoints(task) for task in (first, second, third)] == before


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
def test_unproven_donor_keeps_pending_ids_across_empty_reread(store, segment):

    params = dict(modo="reconciliacao")
    first = create(store, segment, params)
    run_history(store, store.claim(), source=CustomerSource(7, None))
    with store.connect() as db:
        db.execute(
            "DELETE FROM hub.checkpoints WHERE tarefa_id=%s AND etapa=1",
            (first["id"],),
        )
    previous = store.checkpoints(first)
    second = create(store, segment, params)
    run_history(store, store.claim(), source=SyntheticHistorySource(0))
    result = store.get(segment, second["id"])
    assert result["estado"] == "parcial"
    assert result["resultado"]["received"] == 0
    assert result["resultado"]["pendencias"] == 1
    assert store.checkpoints(second)[0]["geracao_base"] is None
    assert store.checkpoints(first) == previous
    with store.connect() as db:
        rows = db.execute(
            """SELECT janela,pagina FROM hub.historico_recebidos
               WHERE segmento=%s AND pedido_id='7'""",
            (segment,),
        ).fetchall()
    assert {row["janela"]: row["pagina"] for row in rows} == {
        previous[0]["geracao"]: 1,
        result["resultado"]["geracao"]: 0,
    }


def test_interruption_between_copy_and_initial_checkpoint_cannot_lend_cursor(store):
    params = dict(limite=2, quantidade_sintetica=3, max_paginas=1)
    create(store, changes=params)
    assert run_once(store)
    second = create(store, changes=params)
    active = store.claim()
    query = validate_parameters("PET", active["parametros"])
    assert PgHistory(store, active).begin(query)["next_page"] == 2
    assert not store.checkpoints(second)
    run_history(store, active)
    steps = store.checkpoints(second)
    assert steps[0]["geracao_base"] is None and steps[1]["pagina"] == 1


def test_donor_verification_and_copy_use_the_same_snapshot(store, monkeypatch):
    params = dict(limite=2, quantidade_sintetica=3, max_paginas=1)
    first = create(store, changes=params)
    assert run_once(store)
    generation = store.checkpoints(first)[0]["geracao"]
    verify = PgHistory._proven_chain

    def change_after_verification(self, db, query, prior):
        assert verify(self, db, query, prior)
        with store.connect() as other:
            other.execute(
                "DELETE FROM hub.historico_recebidos WHERE janela=%s AND pedido_id='2'",
                (generation,),
            )
        return True

    monkeypatch.setattr(PgHistory, "_proven_chain", change_after_verification)
    second = create(store, changes=params)
    assert run_once(store)
    steps = store.checkpoints(second)
    assert steps[0]["received"] == 2
    assert steps[1]["pagina"] == 2 and steps[1]["received"] == 3


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
@pytest.mark.parametrize(
    "fault", ["sem_registro", "outra_janela", "mesma_janela", "id"]
)
def test_page_proof_binds_each_order_to_its_window(store, segment, fault):

    params = dict(limite=2, quantidade_sintetica=3)
    first = create(store, segment, dict(params, max_paginas=1))
    assert run_once(store)
    steps = store.checkpoints(first)
    day = "2026-11-02" if fault == "mesma_janela" else "2026-11-07"
    other = create(store, segment, dict(inicio=day, fim=day))
    run_history(store, store.claim(), source=_OtherSale(99, 20))
    with store.connect() as db:
        if fault == "sem_registro":
            db.execute(
                "DELETE FROM hub.historico_pedidos WHERE segmento=%s AND pedido_id='1'",
                (segment,),
            )
        elif fault == "id":
            db.execute(
                """UPDATE hub.historico_pedidos SET registro=jsonb_set(registro,'{id}','"99"')
                   WHERE segmento=%s AND pedido_id='1'""",
                (segment,),
            )
        else:
            db.execute(
                """UPDATE hub.historico_recebidos SET pedido_id='99'
                   WHERE segmento=%s AND janela=%s AND pedido_id='1'""",
                (segment, steps[0]["geracao"]),
            )
    # A correção do documento de um fechamento antigo exige reconciliação.
    second = create(
        store, segment, dict(params, modo="reconciliacao") if fault == "id" else params
    )
    assert run_once(store)
    after = store.checkpoints(second)
    assert [after[i]["pagina"] for i in (1, 2)] == [1, 2]
    assert after[0]["geracao_base"] is None
    result = store.get(segment, second["id"])["resultado"]
    assert result["received"] == result["pedidos_validos"] == 3
    assert result["faturamento_centavos"] == 24000
    assert result["saldo_segmento"]["faturamento_centavos"] == 42000
    assert store.get(segment, other["id"])["resultado"]["faturamento_centavos"] == 18000
    assert store.checkpoints(first) == steps
    with store.connect() as db:
        ids = db.execute(
            """SELECT pedido_id FROM hub.historico_recebidos
               WHERE segmento=%s AND janela=%s ORDER BY pedido_id""",
            (segment, result["geracao"]),
        ).fetchall()
    assert [r["pedido_id"] for r in ids] == ["1", "2", "3"]


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
def test_conflicting_emission_preserves_order_without_billing_another_window(
    store, segment
):

    first = read_window(store, segment, "2026-11-01", CustomerSource(7, 10))
    other = read_window(store, segment, "2026-11-02", CustomerSource(7, 10))
    assert other["estado"] == "parcial"
    assert other["resultado"]["pendencias"] == 1
    assert other["resultado"]["faturamento_centavos"] == 0
    assert other["resultado"]["saldo_segmento"]["faturamento_centavos"] == 8000
    assert store.get(segment, first["id"]) == first


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
def test_resume_verifies_every_page_including_types_before_get(store, segment):
    # As nove recusas deliberadas não renovam o lease da mesma tarefa.
    store.settings = replace(store.settings, lease_seconds=30)
    params = dict(limite=1, quantidade_sintetica=3, max_paginas=3)
    create(store, segment, params)
    task = store.claim()
    with pytest.raises(SystemExit):
        run_history(store, task, interrupt_after=2)
    before = store.checkpoints(task)
    for field, value in (
        ("next_page", 7),
        ("total", 7),
        ("pages", 7),
        ("received", 0),
        ("received", True),
        ("pagina", True),
        ("status", "extraida"),
        ("geracao", "outra"),
        ("ids_sha256", "outra"),
    ):
        changed = dict(before[1], **{field: value})
        with store.connect() as db:
            db.execute(
                "UPDATE hub.checkpoints SET resultado=%s WHERE tarefa_id=%s AND etapa=1",
                (Jsonb(changed), task["id"]),
            )
        with pytest.raises(HistoryError, match="RECIBO_DIVERGENTE_DA_GERACAO"):
            run_history(store, task, source=object())
        assert store.checkpoints(task) == {**before, 1: changed}
    with store.connect() as db:
        db.execute(
            "UPDATE hub.checkpoints SET resultado=%s WHERE tarefa_id=%s AND etapa=1",
            (Jsonb(before[1]), task["id"]),
        )
    run_history(store, task)
    assert store.checkpoints(task)[3]["pagina"] == 3
    assert store.get(segment, task["id"])["resultado"]["faturamento_centavos"] == 24000


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
@pytest.mark.parametrize("initial", [False, True])
def test_failed_task_without_generation_cannot_hide_pending_order(
    store, segment, initial
):

    first = create(store, segment)
    run_history(store, store.claim(), source=CustomerSource(7, None))
    original = store.checkpoints(first)
    failed = create(store, segment)
    active = store.claim()
    if initial:
        store.checkpoint(active, 0, {"janela": original[0]["janela"]})
    store.finish(active, "falhou", error="FALHA_INTERNA")
    failed_steps = store.checkpoints(failed)
    empty = create(store, segment)
    run_history(store, store.claim(), source=SyntheticHistorySource(0))
    result = store.get(segment, empty["id"])
    assert result["estado"] == "parcial"
    assert result["resultado"]["received"] == 0
    assert result["resultado"]["pendencias"] == 1
    assert store.checkpoints(empty)[0]["geracao_base"] == original[0]["geracao"]
    resolved = create(store, segment)
    run_history(store, store.claim(), source=CustomerSource(7, 10))
    result = store.get(segment, resolved["id"])
    assert result["estado"] == "concluida"
    assert result["resultado"]["pendencias"] == 0
    assert result["resultado"]["saldo_segmento"]["pedidos_validos"] == 1
    assert result["resultado"]["faturamento_centavos"] == 8000
    assert store.checkpoints(first) == original
    assert store.checkpoints(failed) == failed_steps


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
def test_resume_verifies_inherited_proof_and_order_date_before_get(store, segment):
    params = dict(limite=1, quantidade_sintetica=3, max_paginas=1)
    create(store, segment, params)
    assert run_once(store)
    create(store, segment, dict(params, max_paginas=2))
    active = store.claim()
    with pytest.raises(SystemExit):
        run_history(store, active, interrupt_after=1)
    before = store.checkpoints(active)
    assert before[1]["pagina"] == 2
    with store.connect() as db:
        db.execute(
            """UPDATE hub.checkpoints SET resultado=resultado-'ids_base_sha256'
               WHERE tarefa_id=%s AND etapa=0""",
            (active["id"],),
        )
    with pytest.raises(HistoryError, match="RECIBO_DIVERGENTE_DA_GERACAO"):
        run_history(store, active, source=object())
    with store.connect() as db:
        db.execute(
            "UPDATE hub.checkpoints SET resultado=%s WHERE tarefa_id=%s AND etapa=0",
            (Jsonb(before[0]), active["id"]),
        )
        db.execute(
            """UPDATE hub.historico_pedidos
               SET registro=jsonb_set(registro,'{date}','"2026-11-07T00:00:00-03:00"')
               WHERE segmento=%s AND pedido_id='2'""",
            (segment,),
        )
    with pytest.raises(HistoryError, match="RECIBO_DIVERGENTE_DA_GERACAO"):
        run_history(store, active, source=object())
    assert store.checkpoints(active) == before


def test_finish_rechecks_own_ids_after_last_page(store, monkeypatch):
    create(store, changes=dict(quantidade_sintetica=2, limite=1))
    task = store.claim()
    finish = PgHistory.finish

    def change_before_finish(self, query, state, processed):
        with store.connect() as db:
            assert (
                db.execute(
                    """UPDATE hub.historico_recebidos SET pagina=3-pagina
                   WHERE segmento=%s AND janela=%s""",
                    (query.segment, self.generation(query)),
                ).rowcount
                == 2
            )
        return finish(self, query, state, processed)

    monkeypatch.setattr(PgHistory, "finish", change_before_finish)
    with pytest.raises(HistoryError, match="RECIBO_DIVERGENTE_DA_GERACAO"):
        run_history(store, task)
    assert store.get("PET", task["id"])["estado"] == "executando"


def test_finish_rolls_back_with_the_transaction_that_checked_the_receipt(
    store, monkeypatch
):
    create(store, changes=dict(quantidade_sintetica=1))
    task = store.claim()
    finish = store.finish

    def interrupt(*args, **kwargs):
        finish(*args, **kwargs)
        raise RuntimeError("INTERROMPIDO_APOS_FECHAMENTO")

    with monkeypatch.context() as patch:
        patch.setattr(store, "finish", interrupt)
        with pytest.raises(RuntimeError, match="INTERROMPIDO_APOS_FECHAMENTO"):
            run_history(store, task)
    assert store.get("PET", task["id"])["estado"] == "executando"
    before = store.checkpoints(task)
    run_history(store, task, source=object())
    assert store.checkpoints(task) == before
    assert store.get("PET", task["id"])["estado"] == "concluida"


class _OfflineHistory:
    def get_pedidos_history(self, query, page):
        raise TimeoutError()


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
@pytest.mark.parametrize("case", ["out_of_order", "different_limit"])
def test_empty_window_keeps_unresolved_orders_across_generations(store, segment, case):
    from nexoflow_hub.history import HistoryReadTemporary
    from test_hub import retry_now

    first = create(store, segment, dict(limite=2))
    active = store.claim()
    if case == "out_of_order":
        with pytest.raises(HistoryReadTemporary):
            run_history(store, active, source=_OfflineHistory())
        store.finish(
            active, "aguardando", error="FONTE_HISTORICO_TEMPORARIA", retry_after=90
        )
        # B termina antes de A, embora a criação seja posterior.
        other = create(store, segment, dict(limite=2))
        run_history(store, store.claim(), source=SyntheticHistorySource(0))
        assert store.get(segment, other["id"])["estado"] == "concluida"
        retry_now(store)
        active = store.claim()
        assert active["id"] == first["id"]
    run_history(store, active, source=CustomerSource(7, None))
    assert store.get(segment, first["id"])["resultado"]["pendencias"] == 1
    limit = 3 if case == "different_limit" else 2
    empty = create(store, segment, dict(limite=limit))
    run_history(store, store.claim(), source=SyntheticHistorySource(0))
    final = store.get(segment, empty["id"])
    assert final["estado"] == "parcial"
    result = final["resultado"]
    assert result["pendencias"] == result["saldo_segmento"]["pendencias"] == 1
    assert result["received"] == result["pedidos_validos"] == 0
    assert store.checkpoints(empty)[1]["pagina"] == 1
    resolved = create(store, segment, dict(limite=limit))
    run_history(store, store.claim(), source=CustomerSource(7, 10))
    final = store.get(segment, resolved["id"])
    assert final["estado"] == "concluida"
    assert final["resultado"]["pendencias"] == 0
    assert final["resultado"]["faturamento_centavos"] == 8000


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
def test_resume_rejects_cleared_restart_of_completed_window(store, segment):
    from nexoflow_hub.history import HistoryReadTemporary

    create(store, segment, dict(quantidade_sintetica=1))
    assert run_once(store)
    create(store, segment, dict(quantidade_sintetica=1))
    active = store.claim()
    with pytest.raises(HistoryReadTemporary):
        run_history(store, active, source=_OfflineHistory())
    assert store.checkpoints(active)[0]["reiniciar"] is True
    with store.connect() as db:
        db.execute(
            """UPDATE hub.checkpoints SET resultado=jsonb_set(resultado,'{reiniciar}','false')
               WHERE tarefa_id=%s AND etapa=0""",
            (active["id"],),
        )
    before = store.checkpoints(active)
    with pytest.raises(HistoryError, match="RECIBO_DIVERGENTE_DA_GERACAO"):
        run_history(store, active, source=object())
    assert store.checkpoints(active) == before


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
def test_recheck_inherited_ids_after_get_before_closing(store, segment):

    create(store, segment, dict(inicio="2026-11-02", fim="2026-11-02"))
    run_history(store, store.claim(), source=_OtherSale(99, 20))
    params = dict(limite=2, quantidade_sintetica=3)
    donor = create(store, segment, dict(params, max_paginas=1))
    assert run_once(store)
    before = store.checkpoints(donor)
    create(store, segment, params)
    active = store.claim()

    class Changed(SyntheticHistorySource):
        def get_pedidos_history(self, query, page):
            assert page == 2
            generation = store.checkpoints(active)[0]["geracao"]
            with store.connect() as db:
                updated = db.execute(
                    """UPDATE hub.historico_recebidos SET pedido_id='99'
                       WHERE segmento=%s AND janela=%s AND pedido_id='1'""",
                    (segment, generation),
                )
                assert updated.rowcount == 1
            return super().get_pedidos_history(query, page)

    with pytest.raises(HistoryError, match="RECIBO_DIVERGENTE_DA_GERACAO"):
        run_history(store, active, source=Changed(3))
    assert store.checkpoints(donor) == before
    assert store.get(segment, active["id"])["estado"] != "concluida"


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
@pytest.mark.parametrize("owner", [10, 20])
def test_resume_preserves_real_date_conflict_without_charging_another_window(
    store, segment, owner
):

    create(store, segment, dict(inicio="2026-11-07", fim="2026-11-07"))
    run_history(store, store.claim(), source=CustomerSource(1, owner))
    create(store, segment, dict(limite=1, quantidade_sintetica=2))
    active = store.claim()
    with pytest.raises(SystemExit):
        run_history(store, active, interrupt_after=1)
    before = store.checkpoints(active)
    run_history(store, active)
    final = store.get(segment, active["id"])
    assert final["estado"] == "parcial"
    result = final["resultado"]
    assert result["received"] == 2 and result["pendencias"] == 1
    assert result["pedidos_validos"] == 1
    assert result["faturamento_centavos"] == 8000
    assert result["conflitos_emissao"] == 1
    assert result["conflitos_titular"] == int(owner != 10)
    assert result["saldo_segmento"]["faturamento_centavos"] == 16000
    after = store.checkpoints(active)
    assert before[1] == after[1] and after[2]["pagina"] == 2


@pytest.mark.parametrize("segment", ["FARMA", "PET"])
def test_two_conflicts_resolve_only_with_official_evidence(store, segment):
    first = read_window(store, segment, "2026-11-07", CustomerSource(1, 20))
    for _ in range(2):
        task = create(store, segment, dict(limite=1, quantidade_sintetica=2))
        run_history(store, store.claim())
        final = store.get(segment, task["id"])
        assert final["estado"] == "parcial"
        result = final["resultado"]
        assert result["conflitos_emissao"] == result["conflitos_titular"] == 1
        assert result["pendencias"] == 1
        assert result["faturamento_centavos"] == 8000
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT cliente_id FROM hub.historico_pedidos WHERE segmento=%s AND pedido_id='1'",
                    (segment,),
                ).fetchone()["cliente_id"]
                == "20"
            )
    resolved = read_window(store, segment, "2026-11-07", CustomerSource(1, 20))
    assert resolved["estado"] == "concluida"
    balance = resolved["resultado"]["saldo_segmento"]
    assert balance["pendencias"] == 0
    assert balance["pedidos_validos"] == 2 and balance["faturamento_centavos"] == 16000
    assert store.get(segment, first["id"]) == first
