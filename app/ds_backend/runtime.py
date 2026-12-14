"""Armazenamento PostgreSQL isolado por perfil."""

from __future__ import annotations

import os
import re
from enum import IntEnum

from ds_backend.client import Client, configured, enabled
from ds_backend.contract import StorageError

CURRENT_STORE = None
NIGHTLY_PUBLICATION = "NEXOFLOW_NOTURNO_PUBLICACAO"


def nightly_evidence(token: str, purpose: str, target: str) -> dict:
    match = re.fullmatch(
        r"([0-9]{8}T[0-9]{6}Z_[a-f0-9]{8})/publicacao_([1-9][0-9]?)\.json", token
    )
    if not match or purpose not in {"analytics", "weni", "recompra"}:
        raise StorageError("DS_REGISTRO_NOTURNO_INVALIDO")
    return {
        "noturno": {
            "run_id": match[1],
            "step": int(match[2]),
            "purpose": purpose,
            "target": target,
        }
    }


def _record_publication(store, *, receipt=None):
    """A abertura e o recibo devem pertencer à mesma etapa do Noturno."""
    if not isinstance(store.evidence, dict) or "noturno" not in store.evidence:
        return
    from recompra import atomic_json
    from runtime_profile import scoped_path

    context = store.evidence["noturno"]
    token = f"{context['run_id']}/publicacao_{context['step']}.json"
    proof = dict(
        target=store.client.expected_target,
        revision=store.revision,
        state="WRITING",
        evidence=store.evidence,
    )
    if receipt is not None:
        # finish já conferiu o ID, o manifesto, o estado e a versão do recibo.
        proof.update(
            state=receipt["state"],
            version=receipt["version"],
            manifest_hash=receipt["manifest_hash"],
        )
    atomic_json(scoped_path("logs") / "noturno" / token, proof)


class WeniCompletion(IntEnum):
    """Checkpoint salvo após aplicar todos os planos permitidos pela revisão."""

    WITH_RESERVATIONS = 3


class RecompraCompletion(IntEnum):
    """Aplicação concluída com pendências explicitamente registradas."""

    WITH_PENDING = 3


def open_store(settings, google_factory, *, purpose="analytics", readonly=False):
    global CURRENT_STORE
    if not enabled(settings):
        from ds_backend.contract import reject_google_sheets

        reject_google_sheets()
    from ds_backend.adapter import PostgresStore

    client = Client.from_settings(settings)
    try:
        from ds_backend.states import _DOCUMENTS, _VERSIONS

        _VERSIONS.clear()
        _DOCUMENTS.clear()
        if purpose == "weni" and client.config["segment"] == "FARMA" and not readonly:
            state = client.call("/v1/estados/ler", {"name": "weni_update"})
            if state.get("document") is None:
                raise StorageError("DS_ESTADO_EXIGE_MIGRACAO_INICIAL")
        token = os.getenv(NIGHTLY_PUBLICATION)
        evidence = (
            nightly_evidence(token, purpose, client.expected_target)
            if token and not readonly
            else None
        )
        store = PostgresStore(client, purpose=purpose, readonly=readonly, evidence=evidence)
        if not readonly:
            _record_publication(store)
        CURRENT_STORE = store
        return store
    except Exception:
        client.close()
        raise


def complete(store, *, success=True):
    from ds_backend.adapter import PostgresStore

    if isinstance(store, PostgresStore):
        receipt = store.finish(complete=success)
        _record_publication(store, receipt=receipt)
        return receipt
    return None


def backend_session(purpose):
    """Coleta/cache da mesma rotina fica em revisão remota, nunca em C: original."""
    from functools import wraps

    def decorate(function):
        @wraps(function)
        def wrapper(*args, **kwargs):
            import sys

            from project_paths import load_private_settings

            if not configured():
                return function(*args, **kwargs)
            supplied = args[0] if args else kwargs.get("argv")
            argv = supplied if supplied is not None else sys.argv[1:]
            builder = function.__globals__.get(
                "build_parser"
            ) or function.__globals__.get("parser")
            from argparse import ArgumentParser

            built = builder() if callable(builder) else None
            parsed = (
                built.parse_args(argv) if isinstance(built, ArgumentParser) else None
            )
            from runtime_profile import segment

            if parsed is not None:
                profile = getattr(parsed, "perfil", None)
                if profile is not None and profile != segment():
                    raise StorageError("DS_PERFIL_DIVERGENTE")
                if getattr(parsed, "quarter", None) is not None and not getattr(
                    parsed, "full", False
                ):
                    raise ValueError("--quarter exige --full.")
                if (
                    purpose == "recompra"
                    and (
                        getattr(parsed, "apply", False)
                        or getattr(parsed, "check_review", False)
                    )
                    and not getattr(parsed, "require_review", None)
                ):
                    raise ValueError(
                        "--apply e --check-review exigem --require-review."
                    )
                if purpose == "historico" and getattr(parsed, "planilhas", None):
                    raise StorageError("DS_USAR_ARMAZENAMENTO_POSTGRES")
                if (
                    purpose == "historico"
                    and getattr(parsed, "inicio", None)
                    and not getattr(parsed, "auditar_banco", None)
                ):
                    from order_history import HistoryQuery

                    HistoryQuery(
                        segment(),
                        parsed.inicio,
                        parsed.fim or parsed.inicio,
                        parsed.limite,
                    )
                if (
                    purpose == "historico"
                    and getattr(parsed, "max_paginas", None) is not None
                    and parsed.max_paginas < 1
                ):
                    raise ValueError("--max-paginas exige valor positivo.")
            # O atalho Weni delega à sessão da Recompra. A conferência do
            # arquivo de revisão é local, inclusive quando o arquivo é inválido.
            if (
                (purpose == "weni" and getattr(parsed, "recompra", False))
                or (purpose == "recompra" and getattr(parsed, "check_review", False))
                or (
                    purpose == "historico"
                    and (
                        getattr(parsed, "auditar_banco", None)
                        or getattr(parsed, "excluir_pedidos", None)
                    )
                )
            ):
                return function(*args, **kwargs)
            from google_sheets import GoogleSheetsStore

            # A simulação é somente leitura por padrão. Use o modo efetivo
            # do argparse, inclusive quando a CLI aceita opções abreviadas.
            readonly = (
                getattr(parsed, "somente_resumo", "--somente-resumo" in argv)
                if purpose == "historico"
                else not getattr(parsed, "apply", "--apply" in argv)
            )
            if CURRENT_STORE is not None:
                if CURRENT_STORE.readonly != readonly:
                    raise StorageError("DS_SESSAO_INCOMPATIVEL")
                return function(*args, **kwargs)
            store = open_store(
                load_private_settings(),
                GoogleSheetsStore,
                purpose=purpose,
                readonly=readonly,
            )
            try:
                if purpose == "weni" and getattr(
                    parsed, "dry_run", "--dry-run" in argv
                ):
                    info = store.client.info
                    if (
                        type(info.get("version")) is not int
                        or info["version"] < 1
                        or info.get("pending") != []
                    ):
                        raise StorageError("DS_SIMULACAO_EXIGE_READY_SEM_PENDENCIA")
                    store.client.expected_read_version = info["version"]
                result = function(*args, **kwargs)
                completed = (
                    (type(result) is int and result == 0)
                    or (
                        purpose == "weni" and result is WeniCompletion.WITH_RESERVATIONS
                    )
                    or (
                        purpose == "recompra"
                        and result is RecompraCompletion.WITH_PENDING
                    )
                    or (purpose == "historico" and result == 3)
                )
                if not readonly and completed:
                    complete(store)
                return result
            finally:
                store.close()

        return wrapper

    return decorate
