"""Simulações Windows usam a CLI e o transporte PostgreSQL com dados sintéticos."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import project_paths
import recompra
import run_recompra
import run_update_weni
from ds_backend import runtime, states
from ds_backend.contract import StorageError, digest
from tests.datastudio.test_adapter import MemoryClient
from weni_update import UpdateStats


@pytest.fixture(params=["FARMA", "PET"])
def client(request, monkeypatch, tmp_path):
    segment = request.param
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NEXOFLOW_PERFIL", segment)
    monkeypatch.setattr("reservas_farma.MANIFESTO", tmp_path / "reservas.json")
    monkeypatch.setattr("logging_config.configure_logging", Mock())
    monkeypatch.setattr("proxy_config.configure_proxy", Mock())
    monkeypatch.setattr(run_update_weni, "configure_proxy", Mock())
    monkeypatch.setattr("weni_insights.enabled", lambda settings: False)
    monkeypatch.setattr("ds_backend.client.configured", lambda: True)
    monkeypatch.setattr(runtime, "configured", lambda: True)
    monkeypatch.setattr(states, "configured", lambda: True)
    monkeypatch.setattr(states, "_VERSIONS", {})
    monkeypatch.setattr(states, "_DOCUMENTS", {})
    monkeypatch.setattr(states, "_ALIASES", {})
    settings = SimpleNamespace(
        ARMAZENAMENTO_BACKEND="postgres",
        PERFIS={
            segment: dict(
                WENI_API_TOKEN="synthetic",
                FARMALIDER_API_TOKEN="synthetic",
                RECOMPRA_ENABLED=True,
            )
        },
    )
    monkeypatch.setattr(project_paths, "load_private_settings", lambda: settings)
    backend = MemoryClient()
    backend.config["segment"] = segment
    backend.expected_target = f"synthetic.{segment.lower()}"
    backend.info = dict(version=7, pending=[])
    backend.begin = Mock(wraps=backend.begin)
    backend.close = Mock()
    call = backend.call

    def respond(path, data):
        if path == "/v1/estados/ler":
            return dict(document={"schema": 1, "contacts": {}}, version=5)
        return call(path, data)

    backend.call = Mock(side_effect=respond)
    monkeypatch.setattr(runtime.Client, "from_settings", Mock(return_value=backend))
    yield backend
    assert runtime.CURRENT_STORE is None


@pytest.mark.parametrize("error", [False, True])
def test_weni_cli_preview_cannot_publish(client, monkeypatch, error):
    from ds_backend.cache import connect

    def preview(**kwargs):
        assert not kwargs["apply"]
        store = runtime.CURRENT_STORE
        assert store.readonly and store.revision is None
        assert client.expected_read_version == client.info["version"]
        db = connect(store)
        with db:
            db.execute("INSERT INTO profile VALUES(?)", (client.config["segment"],))
        db.close()
        if error:
            raise RuntimeError("falha sintética")
        return UpdateStats(), dict(proposed=0, pending=0, skipped=0, deleted=0)

    monkeypatch.setattr("weni_dedup.run_with_dedup", preview)
    monkeypatch.setattr("sys.argv", ["weni", "--dry-run"])
    assert run_update_weni.main() == int(error)
    client.close.assert_called_once()
    client.begin.assert_not_called()
    client.call.assert_not_called()
    assert not client.tables


@pytest.mark.parametrize(
    "info",
    [
        {"version": 7, "pending": ["WRITING"]},
        {"version": 7},
        {"version": True, "pending": []},
        {"version": 0, "pending": []},
    ],
)
def test_weni_preview_blocks_pending_revision_even_with_short_option(
    client, monkeypatch, info
):
    client.info = info
    monkeypatch.setattr("sys.argv", ["weni", "--dry"])
    with pytest.raises(StorageError, match="DS_SIMULACAO_EXIGE_READY_SEM_PENDENCIA"):
        run_update_weni.main()
    client.begin.assert_not_called()
    client.close.assert_called_once()


@pytest.mark.parametrize("valid", [True, False])
def test_check_review_is_offline_even_on_error(client, tmp_path, valid):
    path = tmp_path / "revisao.json"
    if valid:
        review = recompra.make_review(
            [], {"segment": client.config["segment"], "errors": []}
        )
        recompra.write_review(review, path)
    assert run_recompra.main(["--check-review", "--require-review", str(path)]) == int(
        not valid
    )
    runtime.Client.from_settings.assert_not_called()
    client.begin.assert_not_called()
    client.call.assert_not_called()


@pytest.mark.parametrize(
    "mode", ["--dry-run", "--audit-group", "--check-only", "--diagnose-state"]
)
def test_recompra_cli_only_reads(client, monkeypatch, mode):
    monkeypatch.setattr("weni_client.WeniClient", Mock())
    monkeypatch.setattr(
        "recompra.inspect_structure", Mock(return_value={"errors": ["teste"]})
    )
    assert run_recompra.main([mode]) == (0 if mode == "--diagnose-state" else 1)
    client.begin.assert_not_called()
    assert all(call.args[0] == "/v1/estados/ler" for call in client.call.call_args_list)
    client.close.assert_called_once()


def test_weni_recompra_alias_delegates_preview_to_recompra(client, monkeypatch):
    client.info["pending"] = ["WRITING"]
    monkeypatch.setattr("sys.argv", ["weni", "--recompra", "--dry-run"])
    monkeypatch.setattr("weni_client.WeniClient", Mock())
    monkeypatch.setattr(
        "recompra.inspect_structure", Mock(return_value={"errors": ["teste"]})
    )
    assert run_update_weni.main() == 1
    client.begin.assert_not_called()
    client.call.assert_not_called()
    client.close.assert_called_once()


@pytest.mark.parametrize("purpose", ["weni", "recompra"])
@pytest.mark.parametrize("code", [1, 3, 4])
def test_apply_failure_cannot_seal(client, purpose, code):
    @runtime.backend_session(purpose)
    def operation(argv):
        return code

    assert operation(["--apply"]) == code
    client.begin.assert_called_once()
    assert all(call.args[0] == "/v1/estados/ler" for call in client.call.call_args_list)
    client.close.assert_called_once()


@pytest.mark.parametrize("partial", [True, False])
def test_recompra_apply_preserves_confirmed_work(
    client, monkeypatch, tmp_path, partial
):
    segment = client.config["segment"]
    path = tmp_path / "revisao.json"
    structure = {"segment": segment, "errors": []}
    recompra.write_review(recompra.make_review([], structure), path)
    monkeypatch.setattr("weni_client.WeniClient", Mock())
    monkeypatch.setattr("recompra.inspect_structure", Mock(return_value=structure))
    monkeypatch.setattr("recompra_profiles.PetRecompraClient", Mock())
    monkeypatch.setattr("farmalider_client.FarmaliderClient", Mock())
    monkeypatch.setattr(
        "recompra.apply_review", Mock(return_value={"conflitos": int(partial)})
    )
    assert run_recompra.main(["--apply", "--require-review", str(path)]) == (
        3 if partial else 0
    )
    client.begin.assert_called_once_with("recompra", None)
    assert [call.args[0] for call in client.call.call_args_list] == [
        "/v1/selar",
        "/v1/confirmar",
    ]


def test_readonly_store_refuses_checkpoint_and_publication(client, tmp_path):
    path = tmp_path / "weni_update_state.json"
    store = runtime.open_store(
        project_paths.load_private_settings(), None, readonly=True
    )
    try:
        previous = states.load(path, {})
        with pytest.raises(StorageError, match="DS_OPERACAO_SOMENTE_LEITURA"):
            states.save(path, {"last_success_utc": "2026-12-10"})
        assert states.load(path, {}) == previous
        with pytest.raises(StorageError, match="DS_OPERACAO_SOMENTE_LEITURA"):
            store._replace_table(store.control, [], [])
        with pytest.raises(StorageError, match="DS_OPERACAO_SOMENTE_LEITURA"):
            runtime.complete(store)
        client.call.assert_called_once_with("/v1/estados/ler", {"name": "weni_update"})
    finally:
        store.close()


@pytest.fixture
def nightly_client(client):
    # A abertura usa o Client real e o contrato HTTP do publicador em memória.
    respond = client.call.side_effect
    revisions = {}

    def transport(path, data=None):
        if path == "/v1/revisoes":
            revision = data["revision"]
            revisions[revision] = dict(
                revision=revision,
                state="WRITING",
                purpose=data["purpose"],
                evidence_hash=digest(data["evidence"]),
            )
            return revisions[revision]
        if path.startswith("/v1/revisoes/"):
            return revisions[path.split("/")[-1]]
        result = respond(path, data)
        if path == "/v1/selar":
            revisions[data["revision"]]["sealed_manifest"] = data["manifest"]
        if path == "/v1/confirmar":
            revisions[data["revision"]].update(
                state="READY", version=result["version"], receipt=result
            )
            client.info["version"] = result["version"]
        return result

    client.begin = Mock(side_effect=lambda *args: runtime.Client.begin(client, *args))
    client.call.side_effect = transport
    client.verify = Mock(side_effect=lambda: client.info.copy())
    return client


@pytest.mark.parametrize(
    "stage,lost", [(5, False), (6, False), (6, True), (10, False), (11, False)]
)
def test_noturno_reconfere_recibo_parcial_da_propria_etapa(
    nightly_client, tmp_path, monkeypatch, stage, lost
):
    import run_noturno

    client = nightly_client
    calls = []
    receipt = {}
    if lost:
        respond = client.call.side_effect

        def lose_confirmation(path, data=None):
            response = respond(path, data)
            if path == "/v1/confirmar":
                raise StorageError("DS_RESPOSTA_NAO_CONFIRMADA_RETOMAR")
            return response

        client.call.side_effect = lose_confirmation

    def runner(arguments, **kwargs):
        calls.append(arguments)
        if len(calls) != stage:
            return 0
        path = kwargs["publication"]
        monkeypatch.setenv(
            runtime.NIGHTLY_PUBLICATION, f"{path.parent.name}/{path.name}"
        )
        purpose = {5: "weni", 10: "recompra"}.get(stage, "analytics")
        store = runtime.open_store(
            project_paths.load_private_settings(), None, purpose=purpose
        )
        try:
            writing = json.loads(path.read_text(encoding="utf-8"))
            assert (
                writing["state"] == "WRITING" and writing["revision"] == store.revision
            )
            receipt.update(runtime.complete(store))
            proof = json.loads(path.read_text(encoding="utf-8"))
            assert proof["revision"] == store.revision and proof["state"] == "READY"
            opening = next(
                call.args[1]
                for call in client.call.call_args_list
                if call.args[0] == "/v1/revisoes"
            )
            assert opening["purpose"] == purpose
            assert (
                opening["evidence"]
                == proof["evidence"]
                == writing["evidence"]
                == {
                    "noturno": {
                        "run_id": path.parent.name,
                        "step": stage,
                        "purpose": purpose,
                        "target": client.expected_target,
                    }
                }
            )
        finally:
            store.close()
        return 3

    assert run_noturno.execute(tmp_path, runner=runner) == 3
    assert len(calls) == 11
    paths = [call.args[0] for call in client.call.call_args_list]
    assert paths.count("/v1/confirmar") == 1
    assert paths.count("/v1/revisoes/" + receipt["revision"]) == 1 + int(lost)
    client.verify.assert_called_once_with()
    report = json.loads(
        next(tmp_path.rglob("resultado.json")).read_text(encoding="utf-8")
    )
    assert report["fluxo_completo"] and report["status"] == "parcial"
    record = report["etapas"][stage - 1]
    assert record["codigo"] == 3 and record["verificacao_publicacao"] == "READY"
    assert record["arquivo_publicacao"] == f"publicacao_{stage}.json"


def test_noturno_recusa_prova_incompleta_ou_de_outra_revisao(
    nightly_client, tmp_path, monkeypatch
):
    import run_noturno

    client = nightly_client
    token = "20261213T120000Z_01234567/publicacao_6.json"
    monkeypatch.setenv(runtime.NIGHTLY_PUBLICATION, token)
    path = tmp_path / run_noturno.profile_path("logs") / "noturno" / token
    store = runtime.open_store(project_paths.load_private_settings(), None)
    try:
        with pytest.raises(StorageError, match="DS_REVISAO_NAO_CONFIRMADA"):
            run_noturno.pending_publications(path, purpose="analytics")
        receipt = runtime.complete(store)
    finally:
        store.close()
    status = client.call("/v1/revisoes/" + receipt["revision"])
    client.call.side_effect = lambda _path: status
    for version in (True, 0, "2", None):
        client.info["version"] = version
        with pytest.raises(StorageError, match="DS_RESPOSTA_NAO_CONFIRMADA_RETOMAR"):
            run_noturno.pending_publications(path, purpose="analytics")
    client.info["version"] = receipt["version"]
    with pytest.raises(StorageError, match="DS_REVISAO_NOTURNO_DIVERGENTE"):
        run_noturno.pending_publications(path, purpose="recompra")
    other = path.with_name("publicacao_11.json")
    other.write_bytes(path.read_bytes())
    with pytest.raises(StorageError, match="DS_REVISAO_NOTURNO_DIVERGENTE"):
        run_noturno.pending_publications(other, purpose="analytics")
    for change in (
        {"sealed_manifest": None},
        {"sealed_manifest": dict(status["sealed_manifest"], batches={"outro": "lote"})},
        {"revision": "outra"},
        {"state": "ABORTADA"},
        {"version": 9},
        {"receipt": None},
        {"receipt": dict(receipt, manifest_hash="divergente")},
    ):
        client.call.side_effect = lambda _path, change=change: dict(status, **change)
        with pytest.raises(StorageError, match="DS_RECIBO_DIVERGENTE"):
            run_noturno.pending_publications(path, purpose="analytics")
    assert client.begin.call_count == 1
    assert [call.args[0] for call in client.call.call_args_list].count(
        "/v1/confirmar"
    ) == 1


@pytest.mark.parametrize("case", ["copia", "copia_renomeada", "manifesto"])
def test_noturno_bloqueia_prova_anterior_ou_manifesto_alterado(
    nightly_client, monkeypatch, tmp_path, case
):
    import run_noturno

    calls = []
    proofs = []
    client = nightly_client

    def runner(arguments, **kwargs):
        calls.append(arguments)
        if len(calls) != 6:
            return 0
        path = kwargs["publication"]
        proofs.append(path)
        if len(proofs) > 1:
            path.write_bytes(proofs[0].read_bytes())
            if case == "copia_renomeada":
                proof = json.loads(path.read_text(encoding="utf-8"))
                proof["evidence"]["noturno"]["run_id"] = path.parent.name
                path.write_text(json.dumps(proof), encoding="utf-8")
            return 3
        monkeypatch.setenv(
            runtime.NIGHTLY_PUBLICATION, f"{path.parent.name}/{path.name}"
        )
        store = runtime.open_store(project_paths.load_private_settings(), None)
        try:
            runtime.complete(store)
            if case == "manifesto":
                status = client.call("/v1/revisoes/" + store.revision)
                status["sealed_manifest"]["complete_sources"] = False
        finally:
            store.close()
        return 3

    if case != "manifesto":
        assert run_noturno.execute(tmp_path, runner=runner) == 3 and len(calls) == 11
        calls.clear()
    assert run_noturno.execute(tmp_path, runner=runner) == 1
    assert len(calls) == 6
    if case == "copia":
        assert proofs[0].parent != proofs[-1].parent
        assert proofs[-1].read_bytes() == proofs[0].read_bytes()
    report = json.loads(
        proofs[-1].with_name("resultado.json").read_text(encoding="utf-8")
    )
    assert not report["fluxo_completo"]
    assert report["etapas"][-1]["codigo"] == 3
    assert report["etapas"][-1]["verificacao_publicacao"] == (
        "DS_RECIBO_DIVERGENTE"
        if case == "manifesto"
        else "DS_REVISAO_NOTURNO_DIVERGENTE"
    )
    assert client.begin.call_count == 1
    paths = [call.args[0] for call in client.call.call_args_list]
    assert paths.count("/v1/revisoes") == paths.count("/v1/confirmar") == 1


@pytest.mark.parametrize(
    "case", ["finalidade", "origem", "legado", "versao", "pendencia", "etapa_decimal"]
)
def test_noturno_rejeita_origem_errada_ou_destino_alterado(
    nightly_client, tmp_path, monkeypatch, case
):
    import run_noturno

    client = nightly_client
    calls = []

    def runner(arguments, **kwargs):
        calls.append(arguments)
        if len(calls) != 6:
            return 0
        path = kwargs["publication"]
        monkeypatch.setenv(
            runtime.NIGHTLY_PUBLICATION, f"{path.parent.name}/{path.name}"
        )
        store = runtime.open_store(project_paths.load_private_settings(), None)
        try:
            runtime.complete(store)
            status = client.call("/v1/revisoes/" + store.revision)
            if case == "finalidade":
                status["purpose"] = "weni"
            if case == "origem":
                status["evidence_hash"] = digest({"noturno": {"run_id": "outra"}})
            if case == "legado":
                status.pop("evidence_hash")
                status.pop("purpose")
            if case == "etapa_decimal":
                proof = json.loads(path.read_text(encoding="utf-8"))
                proof["evidence"]["noturno"]["step"] = 6.0
                path.write_text(json.dumps(proof), encoding="utf-8")
            if case in ("versao", "pendencia"):

                def mudou(_):
                    client.info = (
                        dict(version=status["version"] + 1, pending=[])
                        if case == "versao"
                        else dict(
                            version=status["version"],
                            pending=[dict(id="outra", purpose="weni")],
                        )
                    )
                    return status

                client.call.side_effect = mudou
        finally:
            store.close()
        return 3

    assert run_noturno.execute(tmp_path, runner=runner) == 1
    assert len(calls) == 6
    report = json.loads(
        next(tmp_path.rglob("resultado.json")).read_text(encoding="utf-8")
    )
    record = report["etapas"][-1]
    assert not report["fluxo_completo"] and record["codigo"] == 3
    assert record["verificacao_publicacao"] == {
        "legado": "DS_COMPROVANTE_NOTURNO_AUSENTE",
        "versao": "DS_VERSAO_ALTERADA_DURANTE_LEITURA",
        "pendencia": "DS_REVISAO_PENDENTE_RETOMAR",
    }.get(case, "DS_REVISAO_NOTURNO_DIVERGENTE")
    if case == "pendencia":
        assert record["revisoes_pendentes"] == [dict(id="outra", purpose="weni")]
    assert client.begin.call_count == 1
    assert [call.args[0] for call in client.call.call_args_list].count(
        "/v1/confirmar"
    ) == 1
