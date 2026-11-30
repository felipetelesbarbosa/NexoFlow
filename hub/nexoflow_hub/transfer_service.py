"""Entrada privada do n8n para conciliação FARMA de produção."""

import fcntl
import os
import secrets
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException

from order_history import HistoryQuery
from pedido_utils import BUSINESS_TIMEZONE

from .history_queue import tick as history_tick
from .real_read_transport import ProbePending, private_token, require_scope
from .transfer_reconciliation import STATE, farm_cooldown, run


def scheduled_window(today, progress, pending):
    if pending.exists():
        start, end = map(date.fromisoformat, pending.read_text().split())
    else:
        yesterday = today - timedelta(days=1)
        latest = (
            date.fromisoformat(progress.read_text().strip())
            if progress.exists()
            else yesterday
        )
        start = min(latest, yesterday)
        end = min(today, start + timedelta(days=1))
        temporary = pending.with_suffix(".tmp")
        temporary.write_text(f"{start} {end}", encoding="ascii")
        temporary.replace(pending)
    return HistoryQuery("FARMA", start.isoformat(), end.isoformat())


def run_scheduled(query, progress, pending, execution_id, started):
    receipt = str(uuid4())
    cutoff = datetime.now(UTC)
    with closing(sqlite3.connect(STATE / "recibos-conciliacao.sqlite3")) as db:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS execucoes(
                recibo TEXT PRIMARY KEY, execucao_n8n TEXT, iniciado TEXT NOT NULL,
                inicio TEXT NOT NULL, fim TEXT NOT NULL, estado TEXT NOT NULL,
                corte TEXT, finalizado TEXT, etapa TEXT, motivo TEXT, http_origem INTEGER,
                pedidos_validos INTEGER, contatos_criados INTEGER,
                recorte_confirmado INTEGER NOT NULL DEFAULT 0)""")
            # A trava da agenda está adquirida. Não há outra execução ativa.
            db.execute(
                "UPDATE execucoes SET estado='interrompida' WHERE estado='em_execucao'"
            )
            db.execute(
                """INSERT INTO execucoes(recibo,execucao_n8n,iniciado,inicio,fim,corte,estado)
                   VALUES(?,?,?,?,?,?,'em_execucao')""",
                (
                    receipt,
                    execution_id,
                    started.isoformat(),
                    query.start,
                    query.end,
                    cutoff.isoformat(),
                ),
            )

        # Leitura independente e limitada; não entra no caminho de gravações.
        history = None
        if os.environ.get("HUB_FARMA_HISTORY_QUEUE_ENABLED") == "true":
            try:
                history = history_tick(
                    STATE / "historico-fila.sqlite3",
                    query,
                    cutoff,
                    execution_id,
                    production=True,
                    cooldown=farm_cooldown,
                )
            except Exception:
                history = {
                    "estado": "erro",
                    "motivo": "FILA_HISTORICO_INDISPONIVEL",
                    "publicado": False,
                }
        result = {}
        failure = None
        keep_window = True
        try:
            result = run(query, production=True, cutoff=cutoff)
            creation = result["criacao"]
            if any(
                creation.get(key)
                for key in (
                    "Criação recusada",
                    "Criação sem confirmação",
                    "Criação anterior em conferência",
                    "Pedido precisa de reconfirmação",
                )
            ):
                raise ProbePending("CRIACOES_PENDENTES_DE_CONFERENCIA")
            keep_window = bool(creation.get("Aguardando próxima execução"))
            state = (
                "parcial"
                if keep_window or result["pendencia_na_origem"]
                else "concluido"
            )
        except ProbePending as exc:
            state = "erro"
            failure = exc
        except Exception:
            state = "erro"
            failure = ProbePending("FALHA_NA_LEITURA_OU_CONCILIACAO")

        history_pending = (
            failure is not None
            and failure.etapa == "farmalider_historico"
            and history is not None
            and history.get("recibo") is not None
        )
        if history_pending:
            state = "parcial"
        with db:
            db.execute(
                """UPDATE execucoes SET estado=?, finalizado=?, etapa=?, motivo=?,
                   http_origem=?, pedidos_validos=?, contatos_criados=?, recorte_confirmado=?
                   WHERE recibo=?""",
                (
                    state,
                    datetime.now(BUSINESS_TIMEZONE).isoformat(),
                    failure.etapa if failure else None,
                    str(failure) if failure else None,
                    failure.http if failure else None,
                    result.get("pedidos_validos"),
                    result["criacao"].get("Contato criado", 0) if result else None,
                    int(not keep_window and failure is None),
                    receipt,
                ),
            )
            if not keep_window and failure is None:
                temp = progress.with_suffix(".tmp")
                temp.write_text(query.end, encoding="ascii")
                temp.replace(progress)
        if history_pending and failure is not None:
            return {
                "estado": "parcial",
                "recibo": receipt,
                "corte": cutoff.isoformat(),
                "etapa": failure.etapa,
                "motivo": str(failure),
                "http_origem": failure.http,
                "recorte_confirmado": False,
                "fila_historico": history,
                "publicado": False,
            }
        if failure:
            # Conservar o contrato HTTP existente e fornecer o recibo no cabeçalho.
            raise HTTPException(
                503, str(failure), headers={"X-NexoFlow-Recibo": receipt}
            )
        if not keep_window:
            pending.unlink()
        return (
            result
            | {"estado": state, "recibo": receipt}
            | ({"fila_historico": history} if history is not None else {})
        )


def create_app():
    require_scope(production=True)
    token = private_token("HUB_CONCILIACAO_N8N_TOKEN_FILE")
    if len(token) < 32 or token in (
        private_token("HUB_WENI_FARMA_WRITE_TOKEN_FILE"),
        private_token("HUB_WENI_FLOWS_READ_TOKEN_FILE"),
        private_token("HUB_FARMALIDER_TOKEN_FILE"),
    ):
        raise ProbePending("CREDENCIAL_INTERNA_INVALIDA")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/v1/farma/conciliacao")
    def trigger(
        authorization: str = Header(default=""),
        x_n8n_execution_id: str = Header(default=""),
    ):
        if not secrets.compare_digest(
            authorization.encode(), ("Bearer " + token).encode()
        ):
            raise HTTPException(401, "AUTENTICACAO_INVALIDA")
        if x_n8n_execution_id and not (
            x_n8n_execution_id.isascii()
            and x_n8n_execution_id.isdecimal()
            and len(x_n8n_execution_id) <= 20
        ):
            raise HTTPException(400, "EXECUCAO_N8N_INVALIDA")
        with (STATE / "agenda-conciliacao.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"estado": "em_andamento"}
            started = datetime.now(BUSINESS_TIMEZONE)
            progress = STATE / "conciliacao-dia-confirmado"
            pending = STATE / "conciliacao-recorte-pendente"
            try:
                query = scheduled_window(started.date(), progress, pending)
                return run_scheduled(
                    query, progress, pending, x_n8n_execution_id or None, started
                )
            except (OSError, sqlite3.Error, ValueError):
                raise HTTPException(503, "ESTADO_DA_CONCILIACAO_INDISPONIVEL") from None

    return app
