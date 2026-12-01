from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from uuid import UUID

import pytest
import synthetic_settings
from fastapi.testclient import TestClient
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
from weni_chats_client import WeniChatsError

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
    import json

    from nexoflow_hub import hybrid_service
    from nexoflow_hub.real_read_transport import ProbePending

    monkeypatch.setattr(hybrid_service, "STATE", tmp_path)
    with pytest.raises(ProbePending, match="FARMALIDER_RETRY_AFTER"):
        hybrid_service.farm_cooldown("120")
    state = tmp_path / "farma-retomar.json"
    first = json.loads(state.read_text())["retomar"]
    with pytest.raises(ProbePending, match="FARMALIDER_RETRY_AFTER"):
        hybrid_service.farm_cooldown("5")
    assert json.loads(state.read_text())["retomar"] == first
    with pytest.raises(ProbePending, match="FARMALIDER_RETRY_AFTER"):
        hybrid_service.farm_cooldown()


@pytest.mark.parametrize("ambiente", ["homologacao", "producao"])
def test_chats_failure_reports_partial_and_keeps_checkpoint(tmp_path, monkeypatch, ambiente):
    from sys import modules

    from nexoflow_hub import hybrid_service

    monkeypatch.setitem(modules, "secrets_config", synthetic_settings)
    monkeypatch.setattr(hybrid_service, "STATE", tmp_path / "hml" if ambiente == "producao" else tmp_path)
    monkeypatch.setattr(hybrid_service, "COLLECTION_PROD_STATE", tmp_path)
    summary = tmp_path / "resumo.json"
    monkeypatch.setattr(hybrid_service, "REPORT", summary)
    monkeypatch.setenv("HUB_AMBIENTE", ambiente)
    monkeypatch.setenv("HUB_ESCRITA_REAL", "false")
    monkeypatch.setenv("HUB_REAL_READ_PROBE_ENABLED", "true")
    monkeypatch.setenv("NEXOFLOW_PERFIL", "FARMA")
    monkeypatch.setenv("WENI_PROXY_ACTIVE", "0")
    token = "fixture" * 6
    monkeypatch.setattr(hybrid_service, "private_token", lambda _: token)

    class Clock(datetime):
        at = NOW

        @classmethod
        def now(cls, tz=None):
            return cls.at.astimezone(tz)

    class Chats:
        pages_read = 1
        requests_made = 2
        failure = True

        def list_closed_rooms(self, **kwargs):
            if self.failure:
                raise WeniChatsError("cursor-e-contato-privados", code="WENI_CHATS_PAGINACAO_INVALIDA")
            return []

    source = Chats()

    @contextmanager
    def open_chats():
        yield source

    monkeypatch.setattr(hybrid_service, "datetime", Clock)
    monkeypatch.setattr(hybrid_service, "chats_client", open_chats)
    collection = "/v1/farma/hibrido/coleta"
    lookup = "/v1/farma/hibrido/recibos/"
    authorized = {"Authorization": "Bearer " + token}

    def trigger(api, execution):
        return api.post(collection, headers={**authorized, "X-N8N-Execution-Id": execution})

    factory = hybrid_service.create_collection_prod_app if ambiente == "producao" else hybrid_service.create_app
    with TestClient(factory()) as api:
        assert api.post(collection).status_code == 401
        if ambiente == "producao":
            missing_execution = api.post(collection, headers=authorized)
            assert missing_execution.status_code == 400
            assert missing_execution.json()["detail"] == "EXECUCAO_N8N_OBRIGATORIA"
            assert api.post("/v1/farma/hibrido/incremental", headers=authorized).status_code == 404
            assert api.post("/v1/farma/hibrido/historico", headers=authorized).status_code == 404
            assert not hybrid_service.STATE.exists()
        invalid = trigger(api, "conteudo-privado")
        assert invalid.status_code == 400 and "conteudo-privado" not in invalid.text
        result = trigger(api, "249")
        assert result.status_code == 200
        partial = result.json()
        assert partial["ambiente"] == ambiente and not partial["publicado"]
        assert partial["estado"] == "parcial" and not partial["paginacao_completa"]
        assert partial["execucao_n8n"] == "249" and partial["paginas_lidas"] == 1
        assert partial["pendencias"] == {"WENI_CHATS_PAGINACAO_INVALIDA": 1}
        assert "cursor-e-contato-privados" not in result.text + summary.read_text()
        assert api.get(lookup + "249").status_code == 401

        # Após dias sem confirmação, recomeça pelo primeiro recorte, sem avançar pelo erro.
        Clock.at = NOW + timedelta(days=4)
        source.failure = False
        recovered = trigger(api, "250").json()
        assert recovered["ambiente"] == ambiente and not recovered["publicado"]
        assert recovered["estado"] == "conferido" and recovered["paginacao_completa"]
        assert recovered["janela_inicio_belem"] == partial["janela_inicio_belem"]
        assert recovered["corte_belem"] == partial["corte_belem"]

        source.failure = True
        latest_partial = trigger(api, "251").json()
        Clock.at += timedelta(days=1)
        retried = trigger(api, "252").json()
        assert retried["janela_inicio_belem"] == latest_partial["janela_inicio_belem"]
        assert retried["corte_belem"] == latest_partial["corte_belem"]
        assert api.get(lookup + "249", headers=authorized).json() == [partial]
        assert api.get(lookup + "250", headers=authorized).json() == [recovered]

    with closing(connect(tmp_path / "conciliacao.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 0
        assert "cursor-e-contato-privados" not in "\n".join(db.iterdump())

    if ambiente == "homologacao":
        from nexoflow_hub.real_read_transport import ProbePending

        with pytest.raises(ProbePending):
            hybrid_service.create_collection_prod_app()
        monkeypatch.setenv("HUB_AMBIENTE", "producao")
        with pytest.raises(ProbePending, match="VOLUME_FORA_ESCOPO_COLETA_PROD"):
            hybrid_service.create_collection_prod_app()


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
    complete = reconcile_history(path, spool, resumed, query, NOW, execution_id="501")
    assert resumed.calls == [2]
    assert complete["pedidos_recuperados"] == 2 and complete["paginacao_completa"]
    assert reconcile_history(path, spool, Source(), query, NOW, execution_id="502") == complete
    changed = Source()
    changed.cancel = True
    overlap = HistoryQuery("FARMA", "2026-11-27", "2026-11-28", 1)
    updated = reconcile_history(
        path, tmp_path / "revalida.sqlite3", changed, overlap, NOW
    )
    assert updated["pedidos_atualizados"] == 2
    with closing(connect(path)) as db:
        assert db.execute(
            "SELECT execucao FROM recibos_n8n WHERE recibo=? ORDER BY execucao", (complete["recibo"],)
        ).fetchall() == [("501",), ("502",)]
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


def test_prod_queue_is_read_only_and_repeat_preserves_decision(tmp_path):
    from nexoflow_hub.hybrid_reconciliation import (
        import_collected_tickets,
        save_receipt,
    )
    from nexoflow_hub.real_read_transport import ProbePending

    source, target = tmp_path / "coleta.sqlite3", tmp_path / "conferencia.sqlite3"
    with closing(connect(source)) as db, db:
        db.execute("INSERT INTO tickets(id,contato,abertura,encerramento) VALUES('a','b','c','d')")
        save_receipt(db, "coleta", NOW, {"estado": "parcial"}, ambiente="producao")
    with pytest.raises(ProbePending):
        import_collected_tickets(target, source)
    with closing(connect(source)) as db, db:
        save_receipt(db, "coleta", NOW, {"estado": "conferido", "paginacao_completa": True}, ambiente="producao")
    import_collected_tickets(target, source)
    with closing(connect(target)) as db, db:
        db.execute("UPDATE tickets SET motivo='CONCILIADO'")
    import_collected_tickets(target, source)
    with closing(connect(target)) as db:
        assert db.execute("SELECT motivo FROM tickets").fetchall() == [("CONCILIADO",)]
    with closing(connect(source)) as db, db:
        assert db.execute("SELECT motivo FROM tickets").fetchall() == [("AGUARDANDO",)]
        save_receipt(db, "coleta", NOW, {}, ambiente="homologacao")
    with pytest.raises(ProbePending):
        import_collected_tickets(target, source)


def test_prod_history_retries_same_generation_with_prod_receipt(tmp_path):
    path, spool = tmp_path / "prod.sqlite3", tmp_path / "geracao.sqlite3"
    query = HistoryQuery("FARMA", "2026-11-27", "2026-11-27", 1)
    farm = Source()
    farm.failure = TimeoutError()
    args = {"ambiente": "producao"}
    partial = reconcile_history(path, spool, farm, query, NOW, execution_id="1", **args)
    assert partial["ambiente"] == "producao" and partial["estado"] == "parcial"
    assert partial["pendencias"] == {"HISTORICO_ORIGEM_INDISPONIVEL": 1}
    farm.failure = None
    confirmed = reconcile_history(path, spool, farm, query, NOW, execution_id="2", **args)
    assert confirmed["ambiente"] == "producao" and confirmed["estado"] == "conferido"
    assert reconcile_history(path, spool, farm, query, NOW, execution_id="3", **args) == confirmed
    assert reconcile_incremental(path, farm, farm, NOW, **args)["ambiente"] == "producao"


@pytest.mark.parametrize("upstream", ["consulta", "cadastro"])
def test_prod_incremental_keeps_pending_receipt_and_retries_after_upstream_failure(tmp_path, monkeypatch, upstream):
    from sys import modules

    from nexoflow_hub import hybrid_service
    from nexoflow_hub.hybrid_reconciliation import save_receipt
    from nexoflow_hub.real_read_transport import ProbePending

    monkeypatch.setitem(modules, "secrets_config", synthetic_settings)
    from farmalider_client import FarmaliderError

    collector = tmp_path / "coletor"
    collector.mkdir()
    collection_db = collector / "conciliacao.sqlite3"
    with closing(connect(collection_db)) as db, db:
        db.execute(
            "INSERT INTO tickets(id,contato,abertura,encerramento) VALUES(?,?,?,?)",
            ("sala", UID, "2026-11-27T03:00:00+00:00", "2026-11-27T17:00:00+00:00"),
        )
        save_receipt(db, "coleta", NOW, {"estado": "conferido", "paginacao_completa": True}, ambiente="producao")

    class IntermittentSource(Source):
        failure_mode = upstream

        def iter_clientes_segmento(self, segment):
            if self.failure_mode == "cadastro":
                raise ProbePending("CADASTRO_OFICIAL_SEM_RESPOSTA")
            yield from super().iter_clientes_segmento(segment)

        def read_latest_for_hybrid(self, cpf):
            if self.failure_mode == "consulta":
                raise FarmaliderError(f"HTTP 500 para {cpf}")
            return super().read_latest_for_hybrid(cpf)

        def metrics_snapshot(self):
            if self.failure_mode == "consulta":
                return {"total_requests": 6, "server_errors": 6}
            if self.failure_mode == "cadastro":
                return {"total_requests": 1, "network_errors": 1}
            return super().metrics_snapshot()

    farm = IntermittentSource()

    @contextmanager
    def source(**kwargs):
        assert kwargs["production"] is True
        yield farm

    token = "fixture" * 6
    monkeypatch.setattr(hybrid_service, "STATE", tmp_path)
    monkeypatch.setattr(hybrid_service, "REPORT", tmp_path / "resumo.json")
    monkeypatch.setattr(hybrid_service, "COLLECTION_PROD_STATE", collector)
    monkeypatch.setattr(hybrid_service, "require_scope", lambda **_: None)
    monkeypatch.setattr(hybrid_service, "private_token", lambda _: token)
    monkeypatch.setattr(hybrid_service, "farmalider_client_from_worker", source)
    monkeypatch.setattr(hybrid_service, "weni_client_from_worker", source)

    base = "/v1/farma/hibrido"
    authorized = {"Authorization": "Bearer " + token}
    with TestClient(hybrid_service.create_reconciliation_prod_app()) as api:
        failed = api.post(base + "/incremental", headers={**authorized, "X-N8N-Execution-Id": "1864"})
        assert failed.status_code == 200
        partial = failed.json()
        expected = "FARMALIDER_CONSULTA_INDISPONIVEL" if upstream == "consulta" else "CADASTRO_OFICIAL_SEM_RESPOSTA"
        assert partial["pendencias"] == {expected: 1}
        assert partial["estado"] == "parcial" and partial["ambiente"] == "producao"
        assert partial["publicado"] is False and partial["execucao_n8n"] == "1864"
        assert CPF not in failed.text and "cadastro-privado" not in failed.text
        if upstream == "consulta":
            assert partial["consultas_api"]["farmalider_http"] == 6
            assert partial["consultas_api"]["farmalider_5xx"] == 6
        else:
            assert partial["consultas_api"] == {"farmalider_http": 1}
        with closing(connect(tmp_path / "conciliacao.sqlite3")) as db:
            assert db.execute("SELECT motivo,pedido FROM tickets").fetchall() == [("AGUARDANDO", None)]

        farm.failure_mode = None
        result = api.post(base + "/incremental", headers={**authorized, "X-N8N-Execution-Id": "1865"})
        assert result.status_code == 200
        assert result.json()["estado"] == "conferido" and result.json()["pedidos_conciliados"] == 1
        assert api.get(base + "/recibos/1864", headers=authorized).json() == [partial]
        with closing(connect(collection_db)) as db:
            assert db.execute("SELECT motivo,pedido FROM tickets").fetchall() == [("AGUARDANDO", None)]


def test_incremental_continua_com_outros_tickets_e_retoma_os_pendentes(tmp_path, monkeypatch):
    from sys import modules

    monkeypatch.setitem(modules, "secrets_config", synthetic_settings)
    from weni_client import WeniError

    pending_contact = str(UUID(int=101))

    class IntermittentSource(Source):
        failing = True

        def get_contact(self, *, uuid):
            if uuid == pending_contact:
                if self.failing:
                    raise WeniError("detalhe privado", status_code=500)
                return None
            return super().get_contact(uuid=uuid)

    farm = IntermittentSource()
    path = tmp_path / "releituras.sqlite3"
    with closing(connect(path)) as db, db:
        db.executemany(
            "INSERT INTO tickets(id,contato,abertura,encerramento) VALUES(?,?,?,?)",
            [
                (ticket, uid, "2026-11-27T03:00:00+00:00", "2026-11-27T17:00:00+00:00")
                for ticket, uid in (("a", pending_contact), ("b", UID))
            ],
        )
    cutoff = NOW - timedelta(minutes=30)
    exhausted = reconcile_incremental(path, farm, farm, cutoff, deadline=0)
    assert exhausted["estado"] == "parcial" and exhausted["pendencias"]["TICKETS_NAO_PROCESSADOS"] == 2

    first = reconcile_incremental(path, farm, farm, NOW, limit=1)
    assert first["estado"] == "parcial" and first["pendencias"] == {"WENI_CONTATO_INDISPONIVEL": 1}
    later = NOW + timedelta(minutes=30)
    second = reconcile_incremental(path, farm, farm, later, limit=1)
    assert second["estado"] == "parcial" and second["pedidos_conciliados"] == 1
    assert second["pendencias"] == {"TICKETS_AGUARDANDO_RELEITURA": 1}

    farm.failing = False
    resumed = reconcile_incremental(path, farm, farm, later + timedelta(minutes=30), limit=1)
    assert resumed["estado"] == "conferido" and resumed["encaminhados_historico"] == 1
    assert resumed["pedidos_conciliados"] == 0
    with closing(connect(path)) as db:
        assert db.execute("SELECT id,pedido,motivo FROM tickets ORDER BY id").fetchall() == [
            ("a", None, "CONTATO_NAO_CONFIRMADO"), ("b", "1", "CONCILIADO"),
        ]
        assert db.execute("SELECT count(*) FROM incremental_releituras").fetchone() == (0,)
