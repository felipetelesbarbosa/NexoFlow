"""Serviço privado de homologação e exportação de observabilidade FARMA."""

import fcntl
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from secrets import compare_digest
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from order_history import HistoryQuery
from pedido_utils import BUSINESS_TIMEZONE
from weni_chats_client import WeniChatsClient

from .cloud_source_checks import receipt
from .farma_read_probe import farmalider_client_from_worker
from .hybrid_contract import HybridSummary, RoundSummary
from .hybrid_reconciliation import (
    collect_chats,
    reconcile_history,
    reconcile_incremental,
)
from .real_read_probe import weni_client_from_worker
from .real_read_transport import (
    ProbePending,
    ReadOnlySession,
    private_token,
    require_scope,
)
from .weni_datalake import retry_after

STATE = Path("/var/lib/nexoflow-hibrido")
REPORT = Path("/var/lib/nexoflow-hibrido-resumo/resumo.json")
HOST = "chats-engine.weni.ai"


class HistoryWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inicio: date
    fim: date
    geracao: UUID


def farm_cooldown(header=None):
    path = STATE / "farma-retomar.json"
    now = datetime.now(BUSINESS_TIMEZONE)
    if header is not None:
        receipt({"retomar": retry_after(header, now).isoformat()}, path)
        raise ProbePending("FARMALIDER_RETRY_AFTER")
    if (
        path.is_file()
        and datetime.fromisoformat(json.loads(path.read_text())["retomar"]) > now
    ):
        raise ProbePending("FARMALIDER_RETRY_AFTER")


@contextmanager
def chats_client():
    client = WeniChatsClient(
        "https://" + HOST, private_token("HUB_WENI_CHATS_READ_TOKEN_FILE")
    )
    try:
        with ReadOnlySession(
            host=HOST,
            port=443,
            path_allowed=lambda p: p == "/v2/external/rooms_metrics/",
            proxy_var="HUB_SOURCE_PROXY_URL",
            proxy_expected="http://farma-fontes-egress:3128",
        ) as session:
            session.headers.update(client.session.headers)
            client.session.close()
            client.session = session
            yield client
    finally:
        client.close()


def export_summary(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute(
            """SELECT r.etapa, r.resumo FROM recibos r JOIN (
               SELECT max(rowid) AS ultima FROM recibos GROUP BY etapa
               ) u ON u.ultima=r.rowid"""
        )
        rounds = {key: json.loads(value) for key, value in rows}
        pending = db.execute(
            """SELECT count(*) FROM (
                SELECT json_extract(resumo,'$.inicio'), json_extract(resumo,'$.fim'),
                       max(rowid) AS ultima
                  FROM recibos WHERE etapa='historico' GROUP BY 1,2
               ) AS j
               JOIN recibos r ON r.rowid=j.ultima
               WHERE NOT json_extract(r.resumo,'$.paginacao_completa')"""
        ).fetchone()[0]
    summary = HybridSummary.model_validate(
        {"rodadas": rounds, "janelas_pendentes": pending}
    )
    receipt(summary.model_dump(mode="json", exclude_none=True), REPORT)


def create_app():
    require_scope()
    token = private_token("HUB_HIBRIDO_TRIGGER_FILE")
    if len(token) < 32:
        raise ProbePending("CREDENCIAL_INTERNA_INVALIDA")
    path = STATE / "conciliacao.sqlite3"
    app = FastAPI(
        title="FarmaLíder · Conciliação híbrida · Homologação",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def authenticate(value):
        if not compare_digest(value.encode(), ("Bearer " + token).encode()):
            raise HTTPException(401, "AUTENTICACAO_INVALIDA")

    def run(phase, authorization, job):
        authenticate(authorization)
        with (STATE / (phase + ".lock")).open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise HTTPException(409, "ETAPA_EM_ANDAMENTO") from None
            try:
                now = datetime.now(BUSINESS_TIMEZONE)
                result = job(now)
                # Cada fase é isolada da outra. Só a troca atômica do resumo
                # compartilhado usa uma trava comum.
                with (STATE / "resumo.lock").open("a") as export_lock:
                    fcntl.flock(export_lock, fcntl.LOCK_EX)
                    export_summary(path)
                return result
            except Exception:
                raise HTTPException(503, "CONFERENCIA_NAO_CONFIRMADA") from None

    @app.post("/v1/farma/hibrido/coleta", response_model=RoundSummary)
    def read_chats(authorization: str = Header(default="")):
        def read(now):
            from .hybrid_reconciliation import connect

            with closing(connect(path)) as db:
                latest = db.execute(
                    "SELECT corte FROM recibos WHERE etapa='coleta' ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            first = (
                datetime.fromisoformat(latest[0]) - timedelta(days=1)
                if latest
                else now - timedelta(days=2)
            )
            cutoff = min(now, first + timedelta(days=2))
            with chats_client() as source:
                return collect_chats(path, source, first, cutoff)

        return run("coleta", authorization, read)

    @app.post("/v1/farma/hibrido/incremental", response_model=RoundSummary)
    def incremental(authorization: str = Header(default="")):
        def read(now):
            with (
                weni_client_from_worker() as weni,
                farmalider_client_from_worker(
                    hybrid=True, cooldown=farm_cooldown
                ) as farm,
            ):
                return reconcile_incremental(path, weni, farm, now)

        return run("incremental", authorization, read)

    @app.post("/v1/farma/hibrido/historico", response_model=RoundSummary)
    def history(body: HistoryWindow, authorization: str = Header(default="")):
        authenticate(authorization)
        today = datetime.now(BUSINESS_TIMEZONE).date()
        if not 0 <= (body.fim - body.inicio).days <= 30 or body.fim >= today:
            raise HTTPException(422, "RECORTE_INVALIDO")

        def read(now):
            query = HistoryQuery("FARMA", body.inicio.isoformat(), body.fim.isoformat())
            spool = STATE / f"historico-{query.key}-{body.geracao}.sqlite3"
            with farmalider_client_from_worker(cooldown=farm_cooldown) as farm:
                return reconcile_history(path, spool, farm, query, now)

        return run("historico", authorization, read)

    @app.get("/v1/farma/hibrido/openapi.json", include_in_schema=False)
    def schema(authorization: str = Header(default="")):
        authenticate(authorization)
        return app.openapi()

    return app
