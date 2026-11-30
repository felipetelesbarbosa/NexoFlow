"""Protocolo compartilhado pelo Noturno Windows e pelo worker do Hub."""

import os
import stat
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from ds_backend.contract import StorageError, digest

# O comprovante privado circula somente por um pipe do processo pai. O UUID
# do recibo pode constar da auditoria sem permitir delegar a reserva.
noturno_windows: ContextVar[UUID | None] = ContextVar("noturno_windows", default=None)


def executor_origin():
    """O modo Hub é uma escolha explícita do executor Linux, não do pedido."""
    origin = os.environ.get("NEXOFLOW_EXECUTOR", "windows")
    if origin not in {"windows", "hub"} or (
        origin == "hub" and not sys.platform.startswith("linux")
    ):
        raise StorageError("DS_EXECUTOR_COMERCIAL_INVALIDO")
    return origin


def parent_attempt(proof, origin="windows"):
    if origin not in {"windows", "hub"}:
        raise StorageError("DS_EXECUTOR_COMERCIAL_INVALIDO")
    return str(uuid5(NAMESPACE_URL, f"nexoflow:noturno:{origin}:" + str(proof)))


def read_parent_proof():
    try:
        if not stat.S_ISFIFO(os.fstat(sys.stdin.fileno()).st_mode):
            raise ValueError
        text = sys.stdin.readline(38).rstrip("\n")
        proof = UUID(text)
        if str(proof) != text:
            raise ValueError
    except (OSError, ValueError):
        raise StorageError("DS_TRAVA_COMPROVANTE_INVALIDO") from None
    return proof


class CommercialRun:
    def __init__(self, origin, transition, *, attempt=None):
        self.attempt = uuid4() if attempt is None else UUID(attempt)
        self.origin = origin
        self.transition = transition
        self.version = None

    def _confirm(self, action):
        receipt = self.transition(
            origem=self.origin, tentativa=str(self.attempt), acao=action
        )
        receipt_action = "adquirir" if action == "conferir" else action
        document = {
            "tentativa": str(self.attempt),
            "origem": self.origin,
            "estado": "ocupado" if receipt_action == "adquirir" else "livre",
        }
        if (
            not isinstance(receipt, dict)
            or receipt.get("state") != "CONFIRMADO"
            or receipt.get("id") != str(uuid5(self.attempt, receipt_action))
            or receipt.get("hash") != digest(document)
            or type(receipt.get("version")) is not int
            or receipt["version"] < 1
        ):
            raise StorageError("DS_TRAVA_RECIBO_INCERTO")
        if receipt_action == "adquirir":
            self.version = receipt["version"]
        elif self.version is None or receipt["version"] != self.version + 1:
            raise StorageError("DS_TRAVA_RECIBO_INCERTO")

    def acquire(self):
        self._confirm("adquirir")

    def confirm_parent(self):
        self._confirm("conferir")

    def release(self):
        self._confirm("liberar")


@contextmanager
def publisher_guard(origin, attempt=None):
    from ds_backend.client import UNCERTAIN_RESPONSE_ERRORS, Client
    from project_paths import load_private_settings

    client = Client.from_settings(load_private_settings())
    try:

        def transition(**data):
            try:
                return client.call("/v1/noturno/coordenar", data)
            except StorageError as exc:
                if str(exc) not in UNCERTAIN_RESPONSE_ERRORS:
                    raise
            return client.call("/v1/noturno/coordenar", data)

        yield CommercialRun(origin, transition, attempt=attempt)
    finally:
        client.close()


@contextmanager
def windows_guard(attempt=None):
    with publisher_guard("windows", attempt) as guard:
        yield guard


@contextmanager
def hub_guard(attempt=None):
    with publisher_guard("hub", attempt) as guard:
        yield guard


def run_commercial(run, summary, *, origin=None):
    origin = executor_origin() if origin is None else origin
    if origin not in {"windows", "hub"}:
        raise StorageError("DS_EXECUTOR_COMERCIAL_INVALIDO")
    guard_for = windows_guard if origin == "windows" else hub_guard
    proof = uuid4()
    with guard_for(parent_attempt(proof, origin)) as guard:
        guard.acquire()
        token = noturno_windows.set(proof)
        try:
            code = run()
        finally:
            noturno_windows.reset(token)
        if code in {0, 3} and summary.get("fluxo_completo"):
            guard.release()
        return code


def run_windows(run, summary):
    return run_commercial(run, summary, origin="windows")


def run_commercial_recompra(run, *, from_noturno=False, origin=None):
    origin = executor_origin() if origin is None else origin
    if origin not in {"windows", "hub"}:
        raise StorageError("DS_EXECUTOR_COMERCIAL_INVALIDO")
    guard_for = windows_guard if origin == "windows" else hub_guard
    inherited = parent_attempt(read_parent_proof(), origin) if from_noturno else None
    with guard_for(inherited) as guard:
        if inherited is not None:
            guard.confirm_parent()
            return run()
        guard.acquire()
        code = run()
        if code in {0, 3, 4}:
            # 4 indica expiração antes da mutação e permite uma revisão nova.
            guard.release()
        return code


def run_windows_recompra(run, *, from_noturno=False):
    return run_commercial_recompra(run, from_noturno=from_noturno, origin="windows")
