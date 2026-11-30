"""Entrada privada do n8n para conciliação FARMA de produção."""

import fcntl
import secrets
from datetime import date, datetime, timedelta

from fastapi import FastAPI, Header, HTTPException

from order_history import HistoryQuery
from pedido_utils import BUSINESS_TIMEZONE

from .real_read_transport import ProbePending, private_token, require_scope
from .transfer_reconciliation import STATE, run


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
    def trigger(authorization: str = Header(default="")):
        if not secrets.compare_digest(
            authorization.encode(), ("Bearer " + token).encode()
        ):
            raise HTTPException(401, "AUTENTICACAO_INVALIDA")
        with (STATE / "agenda-conciliacao.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"estado": "em_andamento"}
            today = datetime.now(BUSINESS_TIMEZONE).date()
            progress = STATE / "conciliacao-dia-confirmado"
            pending = STATE / "conciliacao-recorte-pendente"
            try:
                if pending.exists():
                    start, end = map(date.fromisoformat, pending.read_text().split())
                else:
                    latest = (
                        date.fromisoformat(progress.read_text().strip())
                        if progress.exists()
                        else today - timedelta(days=1)
                    )
                    start = min(latest, today - timedelta(days=1))
                    end = min(today, start + timedelta(days=1))
                    temporary = pending.with_suffix(".tmp")
                    temporary.write_text(f"{start} {end}", encoding="ascii")
                    temporary.replace(pending)
                result = run(
                    HistoryQuery("FARMA", start.isoformat(), end.isoformat()),
                    production=True,
                )
            except ProbePending as exc:
                raise HTTPException(503, str(exc)) from None
            except Exception:
                raise HTTPException(503, "FALHA_NA_LEITURA_OU_CONCILIACAO") from None
            creation = result["criacao"]
            if creation.get("Aguardando próxima execução"):
                return result | {"estado": "parcial"}
            if any(
                key in creation
                for key in (
                    "Criação recusada",
                    "Criação sem confirmação",
                    "Criação anterior em conferência",
                    "Pedido precisa de reconfirmação",
                )
            ):
                raise HTTPException(503, "CRIACOES_PENDENTES_DE_CONFERENCIA")
            temp = progress.with_suffix(".tmp")
            temp.write_text(end.isoformat(), encoding="ascii")
            temp.replace(progress)
            pending.unlink()
            return result | {
                "estado": "parcial" if result["pendencia_na_origem"] else "concluido"
            }

    return app
