"""A perda de transporte não é prova de falha do commit."""

from copy import deepcopy

import pytest

from ds_backend.adapter import PostgresStore
from ds_backend.contract import StorageError, digest
from tests.datastudio.test_adapter import MemoryClient


@pytest.mark.parametrize(
    "result,expected_error",
    [
        ("ready", None),
        ("wrong_manifest", "DS_RECIBO_DIVERGENTE"),
        ("wrong_revision", "DS_RECIBO_DIVERGENTE"),
        ("wrong_version", "DS_RECIBO_DIVERGENTE"),
        ("inactive_revision", "DS_RECIBO_DIVERGENTE"),
        ("wrong_active_uuid", "DS_RECIBO_DIVERGENTE"),
        ("writing", "DS_REVISAO_NAO_CONFIRMADA"),
        ("unavailable", "DS_CONFERENCIA_POSTGRES_INDISPONIVEL"),
    ],
)
def test_publication_lost_response_checks_authoritative_database(
    monkeypatch, result, expected_error
):
    client = MemoryClient()
    calls = []
    queries = []
    manifest = {}

    def call(path, data=None):
        calls.append(path)
        if path == "/v1/selar":
            manifest.update(deepcopy(data["manifest"]))
            return {"state": "SELADA"}
        if path == "/v1/confirmar":
            raise StorageError("DS_RESPOSTA_NAO_CONFIRMADA_RETOMAR")
        pytest.fail("Não consultar a API HTTP quando existe leitor PostgreSQL autorizado.")

    def read_revision(revision):
        queries.append(revision)
        if result == "unavailable":
            raise StorageError("DS_CONFERENCIA_POSTGRES_INDISPONIVEL")
        sealed = deepcopy(manifest)
        receipt = {
            "state": "READY", "revision": revision, "version": 2,
            "manifest_hash": digest(sealed),
        }
        status = {
            "state": "READY", "revision": revision, "version": 2,
            "active_version": 2, "active_revision": revision,
            "sealed_manifest": sealed, "receipt": receipt,
        }
        if result == "wrong_manifest":
            status["sealed_manifest"] = {}
        elif result == "wrong_revision":
            status["revision"] = "outra-revisao"
        elif result == "wrong_version":
            receipt["version"] = 3
        elif result == "inactive_revision":
            status["active_version"] = 3
        elif result == "wrong_active_uuid":
            status["active_revision"] = "outra-revisao"
        elif result == "writing":
            status.update(state="WRITING", receipt=None)
        return status

    monkeypatch.setattr(client, "call", call)
    monkeypatch.setattr("ds_backend.adapter.time.sleep", lambda _: None)
    store = PostgresStore(client, publication_status_reader=read_revision)
    if expected_error is None:
        receipt = store.finish(complete=True)
        assert receipt["revision"] == store.revision
        assert store.final_receipt_source == "postgresql"
        assert store._finished
    else:
        with pytest.raises(StorageError, match=expected_error):
            store.finish(complete=True)
        assert not store._finished
    assert calls == ["/v1/selar", "/v1/confirmar"]
    expected_queries = 3 if result in {"writing", "unavailable"} else 1
    assert queries == [store.revision] * expected_queries
