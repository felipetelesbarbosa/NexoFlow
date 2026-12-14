"""Conciliação híbrida em homologação e coleta isolada em produção FARMA."""

import fcntl
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from secrets import compare_digest
from time import monotonic
from uuid import UUID

import requests
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict
from urllib3.exceptions import HTTPError as StreamHTTPError

from order_history import HistoryQuery
from pedido_utils import BUSINESS_TIMEZONE
from weni_chats_client import WeniChatsClient, WeniChatsError

from .cloud_source_checks import receipt
from .farma_read_probe import farmalider_client_from_worker
from .hybrid_contract import HybridSummary, RoundSummary
from .hybrid_reconciliation import (
    collect_chats,
    connect,
    import_collected_tickets,
    reconcile_history,
    reconcile_incremental,
    save_receipt,
)
from .hybrid_trace import IncrementalTrace, active_trace, incremental_stage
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
COLLECTION_PROD_STATE = Path("/var/lib/nexoflow-farma-chats-prod")
HOST = "chats-engine.weni.ai"
INCREMENTAL_BUDGET_SECONDS = 12 * 60


class HistoryWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inicio: date
    fim: date
    geracao: UUID


def farm_cooldown(header=None, *, directory=None):
    path = (directory or STATE) / "farma-retomar.json"
    now = datetime.now(BUSINESS_TIMEZONE)
    if header is not None:
        with path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            retomar = retry_after(header, now)
            if path.is_file():
                retomar = max(retomar, datetime.fromisoformat(json.loads(path.read_text())["retomar"]))
            receipt({"retomar": retomar.isoformat()}, path)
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


def export_summary(path, report_path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute(
            """SELECT r.etapa, r.resumo, (
               SELECT n.execucao FROM recibos_n8n n WHERE n.recibo=r.id
               ORDER BY n.rowid DESC LIMIT 1
               ) FROM recibos r JOIN (
               SELECT max(rowid) AS ultima FROM recibos GROUP BY etapa
               ) u ON u.ultima=r.rowid"""
        )
        rounds = {
            key: dict(json.loads(value), execucao_n8n=execution_id)
            for key, value, execution_id in rows
        }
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
    receipt(summary.model_dump(mode="json", exclude_none=True), report_path)


def read_chats_window(path, now, execution_id, *, ambiente="homologacao"):
    with closing(connect(path)) as db:
        latest = db.execute(
            """SELECT corte FROM recibos WHERE etapa='coleta'
               AND json_extract(resumo,'$.estado') IS NOT 'parcial'
               ORDER BY rowid DESC LIMIT 1"""
        ).fetchone()
        bootstrap = db.execute(
            """SELECT json_extract(resumo,'$.janela_inicio_belem') FROM recibos
               WHERE etapa='coleta' AND json_extract(resumo,'$.estado')='parcial'
               ORDER BY rowid LIMIT 1"""
        ).fetchone() if not latest else None
    if latest:
        first = datetime.fromisoformat(latest[0]) - timedelta(days=1)
    elif bootstrap and bootstrap[0]:
        first = datetime.fromisoformat(bootstrap[0])
    else:
        first = now - timedelta(days=2)
    cutoff = min(now, first + timedelta(days=2))
    source = None
    status = None
    try:
        with chats_client() as source:
            return collect_chats(path, source, first, cutoff, execution_id=execution_id, ambiente=ambiente)
    except WeniChatsError as exc:
        reason, status = exc.code, exc.status
    except ProbePending:
        reason = "WENI_CHATS_TRANSPORTE"
    except (TypeError, ValueError):
        reason = "WENI_CHATS_DADOS_INVALIDOS"
    with closing(connect(path)) as db, db:
        return save_receipt(
            db, "coleta", cutoff,
            {
                "estado": "parcial",
                "paginacao_completa": False,
                "janela_inicio_belem": first.astimezone(BUSINESS_TIMEZONE).isoformat(),
                "paginas_lidas": getattr(source, "pages_read", 0),
                "consultas_api": {"chats_http": getattr(source, "requests_made", 0)},
                "pendencias": {reason: 1},
                "http_origem": status,
            },
            execution_id=execution_id,
            ambiente=ambiente,
        )


def _incremental_receipt(db, execution_id, ambiente):
    if not execution_id:
        return None
    rows = db.execute(
        """SELECT r.id,r.resumo FROM recibos_n8n n JOIN recibos r ON r.id=n.recibo
           WHERE n.execucao=? AND r.etapa='incremental' LIMIT 2""",
        (execution_id,),
    ).fetchall()
    if not rows:
        return None
    ident, raw = rows[0]
    result = json.loads(raw)
    if (len(rows) != 1 or result.get("recibo") != ident or result.get("ambiente") != ambiente
            or result.get("etapa") != "incremental" or result.get("publicado") is not False):
        raise ValueError("Recibo incremental divergente")
    return result


def create_app():
    require_scope()
    return _create_app("homologacao", STATE, REPORT)


def create_collection_prod_app():
    require_scope(production=True)
    return _create_app("producao", COLLECTION_PROD_STATE, COLLECTION_PROD_STATE / "resumo.json")


def create_reconciliation_prod_app():
    require_scope(production=True)
    return _create_app("producao", STATE, REPORT, collector=COLLECTION_PROD_STATE / "conciliacao.sqlite3")


def _create_app(ambiente, state_dir, report_path, *, collector=None):
    token = private_token("HUB_HIBRIDO_TRIGGER_FILE")
    if len(token) < 32:
        raise ProbePending("CREDENCIAL_INTERNA_INVALIDA")
    path = state_dir / "conciliacao.sqlite3"
    with closing(connect(path)) as db:
        if db.execute(
            "SELECT 1 FROM recibos WHERE json_extract(resumo,'$.ambiente') IS NOT ? LIMIT 1",
            (ambiente,),
        ).fetchone():
            raise ProbePending("VOLUME_FORA_ESCOPO_COLETA_PROD" if ambiente == "producao" else "VOLUME_FORA_ESCOPO")
        if ambiente == "producao" and collector is None and db.execute(
            """SELECT 1 FROM recibos WHERE etapa <> 'coleta'
               OR json_extract(resumo,'$.ambiente') IS NOT 'producao' LIMIT 1"""
        ).fetchone():
            raise ProbePending("VOLUME_FORA_ESCOPO_COLETA_PROD")
    app = FastAPI(
        title=("FarmaLíder · Conferência de pedidos · Produção" if collector is not None
               else "FarmaLíder · Coleta de atendimentos · Produção" if ambiente == "producao"
               else "FarmaLíder · Conciliação híbrida · Homologação"),
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def authenticate(value):
        if not compare_digest(value.encode(), ("Bearer " + token).encode()):
            raise HTTPException(401, "AUTENTICACAO_INVALIDA")

    def validate_execution_id(value):
        if value and not (value.isascii() and value.isdecimal() and len(value) <= 20):
            raise HTTPException(400, "EXECUCAO_N8N_INVALIDA")

    def incremental_receipt_status(execution_id):
        if not execution_id:
            return None
        try:
            uri = path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
                return _incremental_receipt(db, execution_id, ambiente) is not None
        except (sqlite3.Error, ValueError, TypeError, AttributeError):
            # Um erro de leitura não comprova ausência de recibo.
            return None

    def run(phase, authorization, execution_id, job):
        authenticate(authorization)
        validate_execution_id(execution_id)
        if ambiente == "producao" and not execution_id:
            raise HTTPException(400, "EXECUCAO_N8N_OBRIGATORIA")
        with (state_dir / (phase + ".lock")).open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise HTTPException(409, "ETAPA_EM_ANDAMENTO") from None
            trace = (
                IncrementalTrace(
                    execution_id, partial(incremental_receipt_status, execution_id), ambiente=ambiente,
                )
                if phase == "incremental"
                else None
            )
            context = active_trace.set(trace)
            try:
                now = datetime.now(BUSINESS_TIMEZONE)
                result = job(now)
                if trace is not None:
                    trace.receipt = incremental_receipt_status(execution_id)
                    trace.advance("exportacao_resumo")
                # Cada fase é isolada da outra. Só a troca atômica do resumo
                # compartilhado usa uma trava comum.
                with (state_dir / "resumo.lock").open("a") as export_lock:
                    fcntl.flock(export_lock, fcntl.LOCK_EX)
                    export_summary(path, report_path)
                if trace is not None:
                    trace.emit()
                return dict(result, execucao_n8n=execution_id or None)
            except Exception as error:
                if trace is not None:
                    trace.emit(error)
                raise HTTPException(503, "CONFERENCIA_NAO_CONFIRMADA") from None
            finally:
                active_trace.reset(context)

    def read_chats(authorization: str = Header(default=""), x_n8n_execution_id: str = Header(default="")):
        return run(
            "coleta", authorization, x_n8n_execution_id,
            lambda now: read_chats_window(path, now, x_n8n_execution_id, ambiente=ambiente),
        )

    production = ambiente == "producao"
    cooldown = partial(farm_cooldown, directory=state_dir)

    def incremental(authorization: str = Header(default=""), x_n8n_execution_id: str = Header(default="")):
        def read(now):
            from farmalider_client import FarmaliderError
            from weni_client import WeniError

            # Verifique antes de importar a coleta ou abrir as fontes.
            with closing(connect(path)) as db:
                previous = _incremental_receipt(db, x_n8n_execution_id, ambiente)
                if previous is not None:
                    return previous
            incremental_stage("consulta_origem")
            farm = None
            status = None
            deadline = monotonic() + INCREMENTAL_BUDGET_SECONDS
            try:
                if collector is not None:
                    import_collected_tickets(path, collector)
                with (
                    weni_client_from_worker(production=production, deadline=deadline) as weni,
                    farmalider_client_from_worker(
                        hybrid=True, production=production, cooldown=cooldown, deadline=deadline,
                    ) as farm,
                ):
                    return reconcile_incremental(
                        path, weni, farm, now, execution_id=x_n8n_execution_id, ambiente=ambiente,
                        deadline=deadline,
                    )
            except WeniError as exc:
                error = exc
                reason, status = "WENI_FLOWS_INDISPONIVEL", exc.status_code
            except ProbePending as exc:
                error = exc
                reason = str(exc) if str(exc) in {
                    "CADASTRO_OFICIAL_INDISPONIVEL",
                    "CADASTRO_OFICIAL_SEM_RESPOSTA",
                    "CADASTRO_OFICIAL_LEITURA_INTERROMPIDA",
                    "CADASTRO_OFICIAL_INCOMPLETO",
                    "FORMATO_DO_CADASTRO_OFICIAL",
                    "COLETA_PRODUCAO_NAO_CONFIRMADA",
                    "FARMALIDER_RETRY_AFTER",
                    "LIMITE_DE_BYTES_DO_CADASTRO",
                    "LIMITE_DE_TEMPO_DO_CADASTRO",
                    "LIMITE_AMOSTRA_EXCEDIDO",
                } else "FONTE_INCREMENTAL_NAO_CONFIRMADA"
                status = 429 if reason == "FARMALIDER_RETRY_AFTER" else exc.http
            except FarmaliderError as exc:
                error = exc
                reason = "FARMALIDER_CONSULTA_INDISPONIVEL"
            except (requests.RequestException, StreamHTTPError, TimeoutError) as exc:
                error = exc
                reason = "FONTE_INCREMENTAL_SEM_RESPOSTA"

            if trace := active_trace.get():
                classe = "fonte" if isinstance(error, (WeniError, FarmaliderError)) else None
                trace.advance("reconsulta_recibo", error, classe=classe)
            # Uma interrupção após o commit pode ocultar um recibo válido.
            with closing(connect(path)) as db:
                previous = _incremental_receipt(db, x_n8n_execution_id, ambiente)
                if previous is not None:
                    return previous
            metrics = farm.metrics_snapshot() if farm is not None else {}
            telemetry = {"farmalider_http": int(metrics.get("total_requests", 0))}
            if errors := int(metrics.get("server_errors", 0)):
                telemetry["farmalider_5xx"] = errors
            # Uma falha de origem deixa o lote disponível para nova leitura.
            # Só os agregados operacionais entram no recibo.
            incremental_stage("persistencia_recibo")
            with closing(connect(path)) as db, db:
                return save_receipt(
                    db, "incremental", now,
                    {"estado": "parcial", "pedidos_conciliados": 0, "encaminhados_historico": 0,
                     "consultas_api": telemetry, "pendencias": {reason: 1}, "http_origem": status},
                    execution_id=x_n8n_execution_id, ambiente=ambiente,
                )

        return run("incremental", authorization, x_n8n_execution_id, read)

    def history(body: HistoryWindow, authorization: str = Header(default=""), x_n8n_execution_id: str = Header(default="")):
        authenticate(authorization)
        today = datetime.now(BUSINESS_TIMEZONE).date()
        if not 0 <= (body.fim - body.inicio).days <= 30 or body.fim >= today:
            raise HTTPException(422, "RECORTE_INVALIDO")

        def read(now):
            query = HistoryQuery("FARMA", body.inicio.isoformat(), body.fim.isoformat())
            spool = state_dir / f"historico-{query.key}-{body.geracao}.sqlite3"
            with farmalider_client_from_worker(production=production, cooldown=cooldown) as farm:
                return reconcile_history(path, spool, farm, query, now, execution_id=x_n8n_execution_id, ambiente=ambiente)

        return run("historico", authorization, x_n8n_execution_id, read)

    @app.get("/v1/farma/hibrido/recibos/{execucao_n8n}", response_model=list[RoundSummary])
    def receipts_for_execution(execucao_n8n: str, authorization: str = Header(default="")):
        authenticate(authorization)
        validate_execution_id(execucao_n8n)
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                rows = db.execute(
                    """SELECT r.resumo FROM recibos_n8n n JOIN recibos r ON r.id=n.recibo
                       WHERE n.execucao=? ORDER BY r.rowid""",
                    (execucao_n8n,),
                ).fetchall()
        except sqlite3.Error:
            raise HTTPException(503, "CONFERENCIA_NAO_CONFIRMADA") from None
        return [dict(json.loads(value), execucao_n8n=execucao_n8n) for (value,) in rows]

    @app.get("/v1/farma/hibrido/openapi.json", include_in_schema=False)
    def schema(authorization: str = Header(default="")):
        authenticate(authorization)
        return app.openapi()

    if collector is None:
        app.post("/v1/farma/hibrido/coleta", response_model=RoundSummary)(read_chats)
    if ambiente == "homologacao" or collector is not None:
        app.post("/v1/farma/hibrido/incremental", response_model=RoundSummary)(incremental)
        app.post("/v1/farma/hibrido/historico", response_model=RoundSummary)(history)

    return app
