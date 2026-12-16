"""Eventos operacionais do Incremental FARMA sem mensagens de exceção."""

import json
import logging
import sqlite3
from contextvars import ContextVar
from time import monotonic

from requests.exceptions import RequestException, Timeout
from urllib3.exceptions import HTTPError
from urllib3.exceptions import TimeoutError as StreamTimeout

from .real_read_transport import ProbePending

logger = logging.getLogger("uvicorn.error").getChild("nexoflow.hibrido.incremental")


def failure_class(error):
    if error is None:
        return None
    if isinstance(error, sqlite3.Error):
        return "sqlite"
    if isinstance(error, (TimeoutError, Timeout, StreamTimeout)):
        return "timeout"
    if isinstance(error, (ProbePending, RequestException, HTTPError)):
        return "fonte"
    if isinstance(error, OSError):
        return "io"
    if isinstance(error, (TypeError, ValueError)):
        return "contrato"
    return "interna"


class IncrementalTrace:
    def __init__(self, execution_id, receipt_status, *, ambiente="homologacao"):
        self.execution_id = execution_id
        self.ambiente = ambiente
        self.receipt_status = receipt_status
        self.stage = "consulta_recibo"
        self.started = monotonic()
        self.receipt = None

    def emit(self, error=None, *, classe=None):
        duracao_ms = round((monotonic() - self.started) * 1000)
        if error is not None:
            self.receipt = self.receipt_status()
        evento = {
            "evento": "farma_incremental_hml" if self.ambiente == "homologacao" else "farma_incremental_prod",
            "ambiente": self.ambiente,
            "execucao_n8n": self.execution_id or None,
            "etapa": self.stage,
            "duracao_ms": duracao_ms,
            "classe_falha": classe or failure_class(error),
            "recibo_presente": self.receipt,
        }
        logger.log(logging.WARNING if error is not None else logging.INFO, json.dumps(evento))

    def advance(self, stage, error=None, *, classe=None):
        self.emit(error, classe=classe)
        self.stage = stage
        self.started = monotonic()


active_trace: ContextVar[IncrementalTrace | None] = ContextVar(
    "farma_incremental_trace", default=None
)


def incremental_stage(stage):
    if trace := active_trace.get():
        trace.advance(stage)
