from contextlib import closing
from datetime import datetime
from uuid import UUID

import pytest
import synthetic_settings
from nexoflow_hub.history import SyntheticHistorySource
from nexoflow_hub.hybrid_reconciliation import (
    collect_chats,
    connect,
    directory,
    match_contact,
    reconcile_history,
    reconcile_incremental,
)

from order_history import HistoryQuery

NOW = datetime.fromisoformat("2026-11-29T14:00:00-03:00")
START = datetime.fromisoformat("2026-11-27T00:00:00-03:00")
CPF = "52998224725"
EMAIL = "fixture@example.invalid"
UID = str(UUID(int=100))


def customer(owner=10, cpf=CPF, email=EMAIL):
    return {
        "id": owner,
        "cpf": cpf,
        "nome": "Cliente Sintético",
        "email": email,
        "segmento": "FARMA",
    }


def contact(cpf="0"):
    return {
        "uuid": UID,
        "name": "Cliente Sintético",
        "fields": {"cpf": cpf, "email": EMAIL},
    }


class Source(SyntheticHistorySource):
    def __init__(self, count=2):
        super().__init__(count)
        self.calls = []
        self.lookups = 0
        self.failure = None
        self.cancel = False

    def iter_clientes_segmento(self, segment):
        assert segment == "FARMA"
        yield customer()

    def get_pedidos_history(self, query, page):
        self.calls.append(page)
        if self.failure is not None and page == 2:
            raise self.failure
        raw = super().get_pedidos_history(query, page)
        if self.cancel:
            raw["pedidos"][0]["capa"]["status"] = 3
        return raw

    def metrics_snapshot(self):
        return {"total_requests": len(self.calls) + self.lookups}

    def read_latest_for_hybrid(self, cpf):
        assert cpf == CPF
        self.lookups += 1
        return {"cliente": customer(), "ultimoPedido": self.get_pedido(1)["capa"]}

    def get_pedido(self, oid):
        assert str(oid) == "1"
        query = HistoryQuery("FARMA", "2026-11-27", "2026-11-27")
        return super().get_pedidos_history(query, 1)["pedidos"][0]

    def get_contact(self, *, uuid):
        assert uuid == UID
        return contact()


def test_priority_and_ambiguity():
    index, owners, conflicts = directory([customer(), customer(11, "11144477735")])
    assert match_contact(contact(CPF), index, owners, conflicts)[0] == ("10", CPF)
    assert match_contact(contact(), index, owners, conflicts)[1] == "AMBIGUO"
    index, owners, conflicts = directory([customer()])
    assert match_contact(contact(), index, owners, conflicts)[0] == ("10", CPF)
    assert match_contact(contact("11144477735"), index, owners, conflicts)[0] is None


def test_contact_urn_and_phone_require_exclusive_same_name():
    record = dict(customer(), celular="(91) 99999-0000")
    index, owners, conflicts = directory([record])
    raw = contact()
    raw["fields"].pop("email")
    raw["urns"] = [f"mailto:{EMAIL}"]
    assert match_contact(raw, index, owners, conflicts)[0] == ("10", CPF)
    raw["urns"] = ["whatsapp:+5591999990000"]
    assert match_contact(raw, index, owners, conflicts)[0] == ("10", CPF)
    raw["urns"] = ["whatsapp:+5592999990000"]
    assert match_contact(raw, index, owners, conflicts)[0] is None


def test_retry_after_survives_a_new_historical_round(tmp_path, monkeypatch):
    from nexoflow_hub import hybrid_service
    from nexoflow_hub.real_read_transport import ProbePending

    monkeypatch.setattr(hybrid_service, "STATE", tmp_path)
    with pytest.raises(ProbePending, match="FARMALIDER_RETRY_AFTER"):
        hybrid_service.farm_cooldown("120")
    with pytest.raises(ProbePending, match="FARMALIDER_RETRY_AFTER"):
        hybrid_service.farm_cooldown()


@pytest.mark.parametrize("overlap", [False, True])
def test_chats_and_incremental_do_not_duplicate(tmp_path, monkeypatch, overlap):
    from sys import modules

    monkeypatch.setitem(modules, "secrets_config", synthetic_settings)

    class Chats:
        def list_closed_rooms(self, **kwargs):
            assert kwargs["tag"] == "Pedido Finalizado"
            room = {
                "uuid": str(UUID(int=101)),
                "user": {"uuid": str(UUID(int=102))},
                "tags": [{"name": "Pedido Finalizado"}],
                "contact": {"external_id": UID, "uuid": str(UUID(int=99))},
                "created_on": "2026-11-27T00:00:00-03:00",
                "ended_at": "2026-11-27T14:00:00-03:00",
            }
            other = (
                dict(room, uuid=str(UUID(int=103)))
                if overlap
                else dict(room, uuid=str(UUID(int=103)), tags=[{"name": "Pedido"}])
            )
            return [room, other, room]

    path = tmp_path / "h.sqlite3"
    assert collect_chats(path, Chats(), START, NOW)["tickets_novos"] == (
        2 if overlap else 1
    )
    assert collect_chats(path, Chats(), START, NOW)["tickets_novos"] == 0
    source = Source()
    outcome = reconcile_incremental(path, source, source, NOW)
    assert source.lookups == 1
    assert outcome["pedidos_conciliados"] == (0 if overlap else 1)
    assert outcome["casos_ambiguos"] == (2 if overlap else 0)
    assert reconcile_incremental(path, source, source, NOW)["pedidos_conciliados"] == 0
    assert source.lookups == 1


@pytest.mark.parametrize(
    "error", [TimeoutError(), RuntimeError("HTTP 429"), RuntimeError("HTTP 500")]
)
def test_paging_restart_and_update(tmp_path, error):
    path = tmp_path / "h.sqlite3"
    query = HistoryQuery("FARMA", "2026-11-27", "2026-11-27", 1)
    spool = tmp_path / "primeira.sqlite3"
    source = Source()
    source.failure = error
    partial = reconcile_history(path, spool, source, query, NOW)
    assert partial["proxima_pagina"] == 2
    assert not partial["paginacao_completa"]
    with closing(connect(path)) as db:
        assert db.execute("SELECT count(*) FROM history_orders").fetchone()[0] == 0
    resumed = Source()
    complete = reconcile_history(path, spool, resumed, query, NOW)
    assert resumed.calls == [2]
    assert complete["pedidos_recuperados"] == 2 and complete["paginacao_completa"]
    assert reconcile_history(path, spool, Source(), query, NOW) == complete
    changed = Source()
    changed.cancel = True
    overlap = HistoryQuery("FARMA", "2026-11-27", "2026-11-28", 1)
    updated = reconcile_history(
        path, tmp_path / "revalida.sqlite3", changed, overlap, NOW
    )
    assert updated["pedidos_atualizados"] == 2
    with closing(connect(path)) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM history_orders WHERE json_extract(record,'$.state')='cancelado'"
            ).fetchone()[0]
            == 2
        )


def test_history_recovers_ticket_that_did_not_match_latest(tmp_path):
    path = tmp_path / "h.sqlite3"
    with closing(connect(path)) as db, db:
        db.execute(
            """INSERT INTO tickets (id,contato,abertura,encerramento,dono,motivo)
               VALUES ('sintetico','contato',?,?, '10','FORA_DO_ATENDIMENTO')""",
            ("2026-11-27T03:00:00+00:00", "2026-11-27T12:00:00+00:00"),
        )
    query = HistoryQuery("FARMA", "2026-11-27", "2026-11-27", 1)
    result = reconcile_history(
        path, tmp_path / "geracao.sqlite3", Source(1), query, NOW
    )
    assert result["pedidos_recuperados"] == result["tickets_reconferidos"] == 1
    with closing(connect(path)) as db:
        assert db.execute("SELECT pedido,motivo FROM tickets").fetchone() == (
            "1",
            "HISTORICO_COMPATIVEL",
        )
