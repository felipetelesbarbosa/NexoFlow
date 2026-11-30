import sqlite3
import sys
from datetime import UTC, datetime, timedelta

import pytest
import synthetic_settings
from nexoflow_hub.transfer_reconciliation import (
    TransferCoverage,
    create_lab_contact,
    directory_rows,
    precise_time,
    read_ticket_contacts,
    read_transfers,
    reconcile,
)
from nexoflow_hub.weni_datalake import initialize, iso

from order_history import IdentityIndex

NOW = datetime(2026, 11, 29, 19, 30, tzinfo=UTC)
CONTACT = "11111111-1111-4111-8111-111111111111"
TICKET = "22222222-2222-4222-8222-222222222222"
PERSON = {"nome": "Pessoa Sintética", "celular": "91998765432", "cpf": "0"}
FULL = TransferCoverage(NOW - timedelta(days=2), NOW + timedelta(days=2))
PARTIAL = TransferCoverage(None, None)


def contact(cpf=0, number="5591998765432"):
    return {
        "uuid": CONTACT,
        "name": PERSON["nome"],
        "urns": ["whatsapp:" + number],
        "fields": {"cpf": {"value": cpf}, "email": "pessoa@example.invalid"},
    }


@pytest.mark.parametrize("cpf", [0, "0", None, "", "12345678901"])
@pytest.mark.parametrize(
    "number", ["5591998765432", "91998765432", "998765432", "9198765432"]
)
def test_transfer_identity_normalizes_invalid_cpf_and_phone(cpf, number):
    weni = IdentityIndex([contact(cpf)], transferencias=True)
    assert weni.match(PERSON | {"celular": number}) == (
        CONTACT,
        "NOME_E_TELEFONE_CONFIRMADOS",
    )


def test_transfer_matching_checks_conflicts_and_avoids_email():
    valid = IdentityIndex([contact("52998224725")], transferencias=True)
    assert valid.match(PERSON | {"cpf": "52998224725", "celular": ""}) == (
        CONTACT,
        "CPF_VALIDO_UNICO",
    )
    assert not valid.match(PERSON | {"cpf": "11144477735"})[0]
    assert not valid.match(PERSON | {"celular": "92998765432"})[0]
    assert not valid.match(PERSON | {"celular": "", "email": "pessoa@example.invalid"})[
        0
    ]
    assert not valid.match(PERSON | {"nome": "Outra Pessoa"})[0]
    other = contact() | {"uuid": "OUTRA", "name": "Nome Diferente"}
    assert IdentityIndex([contact(), other], transferencias=True).match(PERSON) == (
        "",
        "AMBIGUO",
    )


def test_reconciliation_24_hours_multiple_orders_and_overlap():
    orders = [
        ("1", "101", NOW - timedelta(seconds=1)),
        ("2", "101", NOW),
        ("3", "101", NOW + timedelta(hours=1)),
        ("4", "101", NOW + timedelta(hours=24)),
        ("5", "101", NOW + timedelta(hours=24, microseconds=1)),
        ("6", "101", None),
    ]
    owners, partial = directory_rows([PERSON | {"id": 101}])
    assert not partial
    contacts = {CONTACT: contact()}
    original = [(TICKET, NOW, CONTACT)]
    results, candidates, summary = reconcile(
        orders, original, contacts, owners, coverage=FULL
    )
    assert not candidates
    assert summary == {
        "Pedido fora da janela": 2,
        "Conciliado por nome e telefone": 3,
        "Horário do pedido pendente": 1,
    }
    assert {pedido for pedido, ticket, _ in results if ticket} == {"2", "3", "4"}
    results, _, summary = reconcile(
        orders,
        [*original, ("novo", NOW + timedelta(minutes=30), CONTACT)],
        contacts,
        owners,
        coverage=FULL,
    )
    assert summary["Múltiplos atendimentos candidatos"] == 2
    assert [r for r in results if r[0] == "3"] == [
        ("3", None, "Múltiplos atendimentos candidatos")
    ]
    results, _, _ = reconcile(orders, original, contacts, owners, coverage=PARTIAL)
    assert results[1] == ("2", None, "Um candidato com cobertura parcial")
    assert precise_time("2026-11-29") is None


def test_absence_keeps_one_creation_for_multiple_orders_and_blocks_shared_number():
    orders = [("1", "101", NOW), ("2", "101", NOW)]
    owners = {"101": PERSON}
    _, create, counts = reconcile(orders, [], {}, owners, coverage=PARTIAL)
    assert counts["Contato ausente na Weni"] == 2
    assert list(create) == ["101"]
    _, create, _ = reconcile(
        orders,
        [],
        {},
        owners | {"102": PERSON | {"nome": "Outra Pessoa", "cpf": "52998224725"}},
        coverage=FULL,
    )
    assert not create
    _, create, _ = reconcile(
        orders, [], {}, owners, coverage=FULL, directory_partial=True
    )
    assert not create


def test_ticket_contact_requires_exact_uuid_and_closed_coverage():
    class Source:
        def format_datetime(self, dt):
            return iso(dt)

        def _iter_paginated(self, url, params, **kwargs):
            assert url.endswith("/tickets.json")
            assert set(params) == {"after"}
            return [
                {"uuid": "não relacionado"},
                {"uuid": TICKET, "contact": {"uuid": CONTACT}},
            ]

    with sqlite3.connect(":memory:") as db:
        initialize(db)
        start = NOW - timedelta(hours=25)
        db.executemany(
            "INSERT INTO controle VALUES(?,?)",
            [("inicio_cobertura", iso(start)), ("continuo", iso(NOW))],
        )
        db.execute(
            "INSERT INTO tickets(id,ocorrido,visto,recibo) VALUES(?,?,?,?)",
            (TICKET, iso(NOW), iso(NOW), "recibo"),
        )
        transfers, full = read_transfers(db, start, NOW)
        assert full.covers(start, NOW) and transfers == {TICKET: NOW}
        db.execute(
            "INSERT INTO revisoes VALUES(?,?,?)", (iso(start), iso(NOW), iso(NOW))
        )
        assert not read_transfers(db, start, NOW)[1].covers(start, NOW)
        assert read_ticket_contacts(Source(), transfers, start) == {TICKET: CONTACT}


def test_contact_creation_reuses_found_contact_after_lost_response(
    tmp_path, monkeypatch
):
    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    from weni_client import WeniError

    class Lab:
        calls = 0
        visible = False

        def _iter_paginated(self, url, params, **kwargs):
            return [contact()] if self.visible else []

        def create_contact(self, *, name, urns, fields):
            assert name == PERSON["nome"] and urns == ["whatsapp:5591998765432"]
            assert fields == {}
            self.calls += 1
            raise WeniError("Simulação de resposta perdida")

    lab = Lab()
    db_file = tmp_path / "reconciliacao.sqlite3"
    with sqlite3.connect(db_file) as db:
        db.execute(
            "CREATE TABLE criacoes(cliente TEXT PRIMARY KEY,situacao TEXT NOT NULL)"
        )
        assert (
            create_lab_contact(db, lab, [], "101", PERSON) == "Criação sem confirmação"
        )
    with sqlite3.connect(db_file) as db:
        assert (
            create_lab_contact(db, lab, [], "101", PERSON)
            == "Criação anterior em conferência"
        )
        lab.visible = True
        assert create_lab_contact(db, lab, [], "101", PERSON) == "já existe"
        assert db.execute("SELECT situacao FROM criacoes").fetchone() == ("confirmado",)
    assert lab.calls == 1


def test_hub_job_reads_orders_and_conciliates_a_later_arriving_ticket(
    tmp_path, monkeypatch
):
    from contextlib import nullcontext

    from nexoflow_hub import transfer_reconciliation as job

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (NOW + timedelta(days=2)).astimezone(tz)

    reads = []

    class Weni:
        def format_datetime(self, at):
            return iso(at)

        def _iter_paginated(self, url, params, **kwargs):
            reads.append("weni")
            if url.endswith("/tickets.json"):
                return [{"uuid": TICKET, "contact": CONTACT}]
            return [contact()]

    class Farma:
        def iter_clientes_segmento(self, segment):
            reads.append("diretorio")
            assert segment == "FARMA"
            return [PERSON | {"id": 101}]

        def get_pedidos_history(self, query, page):
            reads.append("historico")
            assert query.segment == "FARMA"
            return {
                "pagina": page,
                "limite": query.limit,
                "totalRegistros": 1,
                "totalPaginas": 1,
                "pedidos": [
                    {
                        "capa": {
                            "id": 1,
                            "codCliente": 101,
                            "segmento": "FARMA",
                            "emissao": iso(NOW + timedelta(minutes=5)),
                            "status": 2,
                            "formaPagamento": 5,
                            "frete": 0,
                        },
                        "itens": [
                            {
                                "id": "item",
                                "codPedido": 1,
                                "codProduto": 5,
                                "descricao": "Produto teste",
                                "quantidade": 1,
                                "valor": 10,
                                "total": 10,
                                "desconto": 0,
                            }
                        ],
                    }
                ],
            }

    monkeypatch.setattr(job, "STATE", tmp_path)
    monkeypatch.setattr(job, "datetime", Clock)
    monkeypatch.setattr(job, "require_scope", lambda: None)
    monkeypatch.setattr(
        job, "weni_client_from_worker", lambda **kwargs: nullcontext(Weni())
    )
    monkeypatch.setattr(
        job, "farmalider_client_from_worker", lambda: nullcontext(Farma())
    )
    with sqlite3.connect(tmp_path / "coleta.sqlite3") as db:
        initialize(db)
        db.executemany(
            "INSERT INTO controle VALUES(?,?)",
            [
                ("inicio_cobertura", iso(NOW - timedelta(days=2))),
                ("continuo", iso(NOW + timedelta(days=1))),
            ],
        )

    query = job.HistoryQuery("FARMA", "2026-11-29", "2026-11-29")
    first = job.run(query)
    assert reads[:3] == ["historico", "diretorio", "weni"]
    assert first["pedidos"] == {"Sem atendimento elegível": 1}
    with sqlite3.connect(tmp_path / "coleta.sqlite3") as db:
        db.execute(
            "INSERT INTO tickets(id,ocorrido,visto,recibo) VALUES(?,?,?,?)",
            (TICKET, iso(NOW), iso(NOW + timedelta(hours=12)), "recibo-teste"),
        )

    result = job.run(query)
    assert result["pedidos"] == {"Conciliado por nome e telefone": 1}
    assert PERSON["nome"] not in str(result) and CONTACT not in str(result)
    assert job.run(query)["pedidos_validos"] == 1
    with sqlite3.connect(tmp_path / "conciliacao.sqlite3") as db:
        assert db.execute("SELECT pedido,ticket FROM resultados").fetchall() == [
            ("1", TICKET)
        ]


def test_farm_retry_after_survives_next_execution(tmp_path, monkeypatch):
    from nexoflow_hub import transfer_reconciliation as job
    from nexoflow_hub.real_read_transport import ProbePending

    monkeypatch.setattr(job, "STATE", tmp_path)
    with pytest.raises(ProbePending, match="FARMALIDER_RETRY_AFTER"):
        job.farm_cooldown("3600")
    with pytest.raises(ProbePending, match="FARMALIDER_RETRY_AFTER"):
        job.farm_cooldown()
    (tmp_path / "farmalider-retomar-em").write_text(iso(NOW - timedelta(days=1)))
    job.farm_cooldown()


def test_production_service_retries_same_window_and_accepts_empty_run(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient
    from nexoflow_hub import transfer_service
    from nexoflow_hub.real_read_transport import ProbePending

    now = [NOW]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].astimezone(tz)

    calls = []

    def run(query, *, production, cutoff):
        assert production
        calls.append((query.start, query.end))
        if len(calls) == 1:
            raise ProbePending("FARMALIDER_RETRY_AFTER")
        return {"criacao": {}, "pendencia_na_origem": False, "pedidos_validos": 0}

    monkeypatch.setattr(transfer_service, "STATE", tmp_path)
    monkeypatch.setattr(transfer_service, "datetime", Clock)
    monkeypatch.setattr(transfer_service, "run", run)
    monkeypatch.setattr(transfer_service, "require_scope", lambda **kw: None)
    monkeypatch.setattr(transfer_service, "private_token", lambda name: name + "x" * 32)
    headers = {"Authorization": "Bearer HUB_CONCILIACAO_N8N_TOKEN_FILE" + "x" * 32}
    client = TestClient(transfer_service.create_app())
    url = "/v1/farma/conciliacao"
    assert client.post(url).status_code == 401
    failed = client.post(url, headers=headers | {"X-N8N-Execution-Id": "101"})
    assert failed.status_code == 503
    fail_id = failed.headers["X-NexoFlow-Recibo"]
    assert not list(tmp_path.glob("*confirmado"))
    now[0] += timedelta(days=1)
    accepted = client.post(url, headers=headers | {"X-N8N-Execution-Id": "102"}).json()
    assert accepted["estado"] == "concluido"
    assert calls[0] == calls[1]
    with sqlite3.connect(tmp_path / "recibos-conciliacao.sqlite3") as db:
        rows = db.execute(
            "SELECT execucao_n8n, recibo, estado, motivo, pedidos_validos, inicio, fim "
            "FROM execucoes ORDER BY iniciado"
        ).fetchall()
    assert rows == [
        ("101", fail_id, "erro", "FARMALIDER_RETRY_AFTER", None, *calls[0]),
        ("102", accepted["recibo"], "concluido", None, 0, *calls[1]),
    ]


@pytest.mark.parametrize("shared", [True, False])
def test_production_weni_accepts_shared_or_separate_credential(shared, monkeypatch):
    from nexoflow_hub import transfer_reconciliation as job
    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    from weni_client import WeniClient

    monkeypatch.setenv("HUB_SOURCE_PROXY_URL", "http://farma-fontes-egress:3128")
    monkeypatch.setattr(
        job,
        "private_token",
        lambda name: "synthetic-read-token"
        if shared or name == "HUB_WENI_FLOWS_READ_TOKEN_FILE"
        else "synthetic-write-token",
    )
    monkeypatch.setattr(
        WeniClient, "get_org", lambda self: {"name": "Delivery FarmaLíder"}
    )
    with job.laboratory(production=True) as client:
        session = client.session
        assert client._profile_verified
        assert session._method_allowed("GET", "/api/v2/contacts.json", "")
        assert session._method_allowed("POST", "/api/v2/contacts.json", "")
        assert not session._method_allowed("PUT", "/api/v2/contacts.json", "")
        assert not session._method_allowed("DELETE", "/api/v2/contacts.json", "")
        assert not session._method_allowed("POST", "/api/v2/flow_starts.json", "")


def test_shared_weni_credential_preserves_lab_and_destination_checks(monkeypatch):
    from nexoflow_hub import transfer_reconciliation as job
    from nexoflow_hub.real_read_transport import ProbePending
    monkeypatch.setitem(sys.modules, "secrets_config", synthetic_settings)
    from weni_client import WeniClient

    monkeypatch.setenv("HUB_SOURCE_PROXY_URL", "http://farma-fontes-egress:3128")
    monkeypatch.setattr(job, "private_token", lambda name: "synthetic-shared-token")
    with pytest.raises(ProbePending, match="CREDENCIAL_WENI_LAB_EXCLUSIVA"):
        with job.laboratory():
            pytest.fail("O laboratório não deve reutilizar a credencial comercial.")
    monkeypatch.setattr(WeniClient, "get_org", lambda self: {"name": job.LAB})
    with pytest.raises(ProbePending, match="PROJETO_WENI_DESTINO_NAO_CONFIRMADO"):
        with job.laboratory(production=True):
            pytest.fail("O projeto incorreto deve ser recusado.")


def test_scheduled_receipt_reports_private_source_failure_and_uncertain_creation(
    tmp_path, monkeypatch
):
    from contextlib import closing

    from fastapi import HTTPException
    from nexoflow_hub import transfer_service
    from nexoflow_hub.transfer_reconciliation import reconciliation_stage

    class WeniResponseError(RuntimeError):
        status_code = 502

    def failed_read(query, *, production, cutoff):
        with (
            reconciliation_stage("weni_organizacao"),
            reconciliation_stage("weni_tickets"),
        ):
            raise WeniResponseError("conteúdo privado de teste")

    monkeypatch.setattr(transfer_service, "STATE", tmp_path)
    monkeypatch.setattr(transfer_service, "run", failed_read)
    progress = tmp_path / "conciliacao-dia-confirmado"
    pending = tmp_path / "conciliacao-recorte-pendente"
    query = transfer_service.scheduled_window(NOW.date(), progress, pending)
    with pytest.raises(HTTPException) as failure:
        transfer_service.run_scheduled(query, progress, pending, "201", NOW)
    assert failure.value.status_code == 503
    assert "privado" not in failure.value.detail
    assert pending.is_file() and not progress.exists()

    mixed = {
        "criacao": {"Criação sem confirmação": 1, "Aguardando próxima execução": 2},
        "corte": NOW.isoformat(),
        "pendencia_na_origem": True,
        "pedidos_validos": 3,
    }
    monkeypatch.setattr(transfer_service, "run", lambda *_a, **_kw: mixed)
    with pytest.raises(HTTPException, match="CRIACOES_PENDENTES_DE_CONFERENCIA"):
        transfer_service.run_scheduled(query, progress, pending, "202", NOW)
    assert pending.is_file() and not progress.exists()

    with closing(sqlite3.connect(tmp_path / "recibos-conciliacao.sqlite3")) as db:
        first, second = db.execute(
            "SELECT motivo, etapa, http_origem, pedidos_validos FROM execucoes ORDER BY execucao_n8n"
        ).fetchall()
        assert not any("conteúdo privado" in line for line in db.iterdump())
    assert first == ("FALHA_NA_LEITURA_OU_CONCILIACAO", "weni_tickets", 502, None)
    assert second == ("CRIACOES_PENDENTES_DE_CONFERENCIA", None, None, 3)


def test_restarted_schedule_retains_receipt_and_checkpoint(tmp_path, monkeypatch):
    from contextlib import closing

    from nexoflow_hub import transfer_service

    def interrupt(query, *, production, cutoff):
        raise SystemExit()

    monkeypatch.setattr(transfer_service, "STATE", tmp_path)
    monkeypatch.setattr(transfer_service, "run", interrupt)
    pending = tmp_path / "conciliacao-recorte-pendente"
    progress = tmp_path / "conciliacao-dia-confirmado"
    query = transfer_service.scheduled_window(NOW.date(), progress, pending)
    with pytest.raises(SystemExit):
        transfer_service.run_scheduled(query, progress, pending, None, NOW)
    assert pending.is_file() and not progress.exists()

    result = {"criacao": {"Aguardando próxima execução": 1}, "pendencia_na_origem": False}
    monkeypatch.setattr(transfer_service, "run", lambda *_a, **_kw: result)
    assert transfer_service.run_scheduled(query, progress, pending, "302", NOW)["estado"] == "parcial"
    assert pending.exists() and not progress.exists()

    result.update(criacao={}, pendencia_na_origem=True)
    assert transfer_service.run_scheduled(query, progress, pending, "303", NOW)["estado"] == "parcial"
    assert progress.read_text() == query.end and not pending.exists()
    with closing(sqlite3.connect(tmp_path / "recibos-conciliacao.sqlite3")) as db:
        assert db.execute(
            "SELECT estado, recorte_confirmado FROM execucoes ORDER BY rowid"
        ).fetchall() == [("interrompida", 0), ("parcial", 0), ("parcial", 1)]
