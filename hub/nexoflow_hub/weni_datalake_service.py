"""Entrada privada do n8n para o piloto FARMA de homologação."""

import fcntl
import json
import os
import secrets
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from uuid import UUID

import httpx
from fastapi import FastAPI, Header, HTTPException

from .weni_datalake import BASE, DataError, collect, initialize, pages

STATE = Path("/var/lib/nexoflow-weni-datalake")
RECEIVER = "http://weni-eventos-homologacao:8000/v1/webhooks/weni/farma"


def create_app():
    return collector("homologacao", RECEIVER)


def create_production_app():
    return collector(
        "producao", "http://weni-eventos-producao:8000/v1/webhooks/weni/farma"
    )


def collector(environment, receiver):
    if (
        os.environ.get("HUB_AMBIENTE") != environment
        or os.environ.get("HUB_ESCRITA_REAL") != "false"
    ):
        raise ValueError("HOMOLOGACAO_OBRIGATORIA")

    def secret(name):
        value = Path(os.environ[name]).read_text().strip()
        if len(value) < 32 or any(c.isspace() for c in value):
            raise ValueError("CREDENCIAL_INVALIDA")
        return value

    access = secret("DATALAKE_N8N_TOKEN_FILE")
    flow = "Token " + secret("DATALAKE_FLOWS_TOKEN_FILE")
    hub = secret("DATALAKE_RECEPTOR_TOKEN_FILE")
    if len({access, flow[6:], hub}) != 3:
        raise ValueError("SEPARACAO_DE_CREDENCIAIS_OBRIGATORIA")
    project_id = str(UUID(os.environ["DATALAKE_FARMA_PROJECT_UUID"]))
    proxy = os.environ["DATALAKE_EGRESS_PROXY"]
    if not proxy:
        raise ValueError("PROXY_WENI_OBRIGATORIO")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/v1/datalake/transferencias")
    def run(authorization: str = Header(default=""), x_n8n_execution_id: str = Header(default="")):
        if not secrets.compare_digest(
            authorization.encode(), ("Bearer " + access).encode()
        ):
            raise HTTPException(401, "AUTENTICACAO_INVALIDA")
        if x_n8n_execution_id and not (x_n8n_execution_id.isascii() and x_n8n_execution_id.isdecimal()
                                      and len(x_n8n_execution_id) <= 20):
            raise HTTPException(400, "EXECUCAO_N8N_INVALIDA")
        with (STATE / "coleta.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"estado": "em_andamento", "ambiente": environment}
            with (
                closing(sqlite3.connect(STATE / "coleta.sqlite3")) as db,
                httpx.Client(
                    proxy=proxy, trust_env=False, timeout=12, follow_redirects=False
                ) as source,
                httpx.Client(
                    trust_env=False, timeout=8, follow_redirects=False
                ) as target,
            ):
                initialize(db)
                deadline = monotonic() + 100
                origin_confirmed = False

                def read(start, end):
                    nonlocal origin_confirmed
                    if not origin_confirmed:
                        org = source.get(
                            BASE + "org.json", headers={"Authorization": flow}
                        )
                        org.raise_for_status()
                        project = org.json()
                        if not isinstance(project, dict) or (
                            project.get("name"),
                            project.get("timezone"),
                        ) != ("Delivery FarmaLíder", "America/Belem"):
                            raise DataError("ORIGEM_FARMALIDER_NAO_CONFIRMADA")
                        origin_confirmed = True
                    return pages(source, flow, start, end, deadline=deadline - 25)

                def send(event):
                    response = target.post(
                        receiver, json=event, headers={"Authorization": "Bearer " + hub}
                    )
                    response.raise_for_status()
                    return response.json()

                result = collect(
                    db,
                    read,
                    send,
                    lambda: datetime.now(UTC),
                    project_id,
                    deadline=deadline,
                )
                if x_n8n_execution_id and result["estado"] == "parcial":
                    db.execute("INSERT OR REPLACE INTO falhas_execucao VALUES (?,?,?,?,?)", (
                        x_n8n_execution_id, result["corte"], json.dumps(result["motivos"]),
                        result["janelas_para_reconferir"], int(result["alerta_persistente"]),
                    ))
                    db.commit()
                return result | {"ambiente": environment, "execucao_n8n": x_n8n_execution_id or None}

    return app
