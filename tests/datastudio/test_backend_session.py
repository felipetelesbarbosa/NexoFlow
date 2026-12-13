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
from ds_backend.contract import StorageError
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


@pytest.mark.parametrize("stage", [5, 6, 10, 11])
def test_noturno_reconfere_recibo_parcial_da_propria_etapa(
    client, tmp_path, monkeypatch, stage
):
    import run_noturno

    calls = []
    receipt = {}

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
        finally:
            store.close()
        client.info["version"] = receipt["version"]
        client.call.side_effect = lambda path: dict(
            state="READY",
            revision=receipt["revision"],
            version=receipt["version"],
            receipt=receipt,
        )
        return 3

    assert run_noturno.execute(tmp_path, runner=runner) == 3
    assert len(calls) == 11
    client.call.assert_called_with("/v1/revisoes/" + receipt["revision"])
    report = json.loads(
        next(tmp_path.rglob("resultado.json")).read_text(encoding="utf-8")
    )
    assert report["fluxo_completo"] and report["status"] == "parcial"
    record = report["etapas"][stage - 1]
    assert record["codigo"] == 3 and record["verificacao_publicacao"] == "READY"
    assert record["arquivo_publicacao"] == f"publicacao_{stage}.json"


def test_noturno_recusa_prova_incompleta_ou_de_outra_revisao(
    client, tmp_path, monkeypatch
):
    import run_noturno

    token = "20261213T120000Z_01234567/publicacao_6.json"
    monkeypatch.setenv(runtime.NIGHTLY_PUBLICATION, token)
    path = tmp_path / run_noturno.profile_path("logs") / "noturno" / token
    store = runtime.open_store(project_paths.load_private_settings(), None)
    try:
        with pytest.raises(StorageError, match="DS_REVISAO_NAO_CONFIRMADA"):
            run_noturno.pending_publications(path)
        receipt = runtime.complete(store)
    finally:
        store.close()
    status = dict(
        state="READY",
        revision=receipt["revision"],
        version=receipt["version"],
        receipt=receipt,
    )
    client.call.side_effect = lambda _path: status
    for version in (True, 0, "2", None):
        client.info["version"] = version
        with pytest.raises(StorageError, match="DS_RESPOSTA_NAO_CONFIRMADA_RETOMAR"):
            run_noturno.pending_publications(path)
    client.info["version"] = receipt["version"]
    for change in (
        {"revision": "outra"},
        {"state": "ABORTADA"},
        {"version": 9},
        {"receipt": None},
        {"receipt": dict(receipt, manifest_hash="divergente")},
    ):
        client.call.side_effect = lambda _path, change=change: dict(status, **change)
        with pytest.raises(StorageError, match="DS_RECIBO_DIVERGENTE"):
            run_noturno.pending_publications(path)
    assert client.begin.call_count == 1
    assert [call.args[0] for call in client.call.call_args_list].count(
        "/v1/confirmar"
    ) == 1
