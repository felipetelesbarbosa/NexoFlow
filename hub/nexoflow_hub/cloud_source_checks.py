"""Leituras independentes de Analytics e Meta FARMA, sem publicação."""

import fcntl
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from secrets import compare_digest
from time import monotonic
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from meta_ads_recovery import observed_media_metrics, read_complete_rows
from order_history import HistoryError, HistoryQuery
from order_history_store import HistoryStore, collect
from pedido_utils import BUSINESS_TIMEZONE

from . import commercial_feed, source_receipts
from .farma_read_probe import farmalider_client_from_worker
from .meta_commercial_replay import checked_json, validate_commercial_replay
from .meta_ready import check_media_ready, reference
from .real_read_probe import ACCOUNT, meta_client_from_worker
from .real_read_transport import ProbePending, private_token, require_scope

STATE = Path("/var/lib/nexoflow-fontes-farma")
PRODUCTION_STATE = Path("/var/lib/nexoflow-fontes-farma-prod")
COMMERCIAL_CAPTURE = Path("/run/secrets/meta_captura_comercial")
COMMERCIAL_REFERENCE = Path("/run/secrets/meta_referencia_comercial")


class Period(BaseModel):
    inicio: date
    fim: date


def receipt(result, path):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


@contextmanager
def exclusive(name, *, directory=None):
    with ((directory or STATE) / (name + ".lock")).open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProbePending("LEITURA_EM_ANDAMENTO") from None
        yield


def analytics(query, source, base, now):
    with closing(sqlite3.connect(base)) as db:
        store = HistoryStore(db, "FARMA")
        try:
            page = collect(
                source,
                store,
                query,
                now=now,
                max_pages=100,
                include_totals=False,
                use_page_receipt_time=True,
            )
        except HistoryError as exc:
            if str(exc) in {
                "TOTAL_INSTAVEL_RECONCILIAR",
                "PAGINA_REPETIDA_RECONCILIAR",
            }:
                # A próxima rodada revê a janela inteira; misturar páginas de
                # duas versões da consulta invalidaria o recorte.
                store.begin(query, restart=True)
            raise
        counts = Counter()
        revenue = 0
        products = 0
        freight = 0
        for (raw,) in db.execute(
            """SELECT o.record FROM history_seen s JOIN history_orders o
               ON o.segment='FARMA' AND o.id=s.id WHERE s.window_key=?""",
            (query.key,),
        ):
            order = json.loads(raw)
            counts[order["state"]] += 1
            if order["state"] == "valido":
                revenue += order["revenue_cents"]
                products += order["products_cents"]
                freight += order["freight_cents"]
        count_issues = db.execute(
            """SELECT count(*) FROM history_issues i JOIN history_seen s ON s.id=i.id
               WHERE i.segment='FARMA' AND s.window_key=?""",
            (query.key,),
        ).fetchone()[0]
    return {
        "paginacao_completa": page["status"] == "extraida",
        "recebidos": page["received"],
        "proxima_pagina": page["next_page"],
        "pendencias_financeiras": count_issues,
        "contagens": dict(counts),
        "receita_produtos_centavos": products,
        "frete_centavos": freight,
        "receita_valida_centavos": revenue,
        "publicado": False,
    }


def observed_decimal(metrics, key):
    value = metrics.get(key)
    if value in (None, ""):
        return None
    parsed = Decimal(str(value))
    if not parsed.is_finite() or parsed < 0:
        raise ProbePending("METRICA_META_INVALIDA")
    return parsed


def meta_observation(client, first, last, *, ready=None):
    account = client.account_details(ACCOUNT)
    if str(account.get("account_id")) != ACCOUNT or account.get("currency") != "BRL":
        raise ProbePending("CONTA_META_DIVERGENTE")
    payload = client.daily_insights(
        ACCOUNT, first.isoformat(), last.isoformat(), pages=None
    )
    if payload.get("time_increment") != 1 or not isinstance(
        payload.get("attribution"), dict
    ):
        raise ProbePending("ATRIBUICAO_META_NAO_CONFIRMADA")
    seen = set()
    spends, conversations = [], []
    rows = read_complete_rows(payload)
    for row in rows:
        day = date.fromisoformat(row["date_start"])
        grain = (row.get("ad_id"), day)
        if (
            str(row.get("account_id")) != ACCOUNT
            or not grain[0]
            or grain in seen
            or not first <= day <= last
            or row.get("date_stop") != day.isoformat()
        ):
            raise ProbePending("GRAO_META_DIVERGENTE")
        seen.add(grain)
        metrics = observed_media_metrics(row)
        spends.append(observed_decimal(metrics, "investimento_original"))
        conversations.append(observed_decimal(metrics, "conversas_iniciadas_meta"))
    if ready is not None:
        return check_media_ready(client, first, last, account, payload, rows, ready)
    return {
        "escopo": "conta_meta_sem_classificacao_por_segmento",
        "linhas_observadas": len(seen),
        "dias_com_midia_na_conta": sorted({day.isoformat() for _, day in seen}),
        "linhas_investimento_observado": sum(value is not None for value in spends),
        "linhas_conversas_observadas": sum(
            value is not None for value in conversations
        ),
        "investimento_observado_brl": str(
            sum(value for value in spends if value is not None)
        )
        if any(value is not None for value in spends)
        else None,
        "conversas_observadas": str(
            sum(value for value in conversations if value is not None)
        )
        if any(value is not None for value in conversations)
        else None,
        "pedidos_atribuidos": None,
        "receita_atribuida": None,
        "roas": None,
        "cac": None,
        "situacao_cac": "Histórico de compras incompleto",
        "publicado": False,
    }


def financial_read_confirmed(result):
    return (
        result["paginacao_completa"]
        and result["recebidos"] == sum(result["contagens"].values())
        and not result["pendencias_financeiras"]
        and not any(result["contagens"].get(state) for state in ("pendente", "ignorado"))
    )


def analytics_scope(directory, now):
    pending = directory / "analytics-recorte-pendente.json"
    # Um recorte incompleto conserva suas datas e cursor inclusive após a meia-noite.
    if pending.is_file():
        scope = json.loads(pending.read_text())
    else:
        scope = {"inicio": (now.date() - timedelta(days=1)).isoformat(), "fim": now.date().isoformat()}
        receipt(scope, pending)
    return scope


def hourly_analytics(source, directory, now):
    scope = analytics_scope(directory, now)
    pending = directory / "analytics-recorte-pendente.json"
    candidate = directory / "analytics-pendente.sqlite3"
    query = HistoryQuery("FARMA", scope["inicio"], scope["fim"], 25)
    try:
        result = analytics(query, source, candidate, now)
    except Exception as exc:
        with closing(sqlite3.connect(candidate)) as db:
            page = HistoryStore(db, "FARMA").begin(query)
        failure = {"estado": "parcial", "paginacao_completa": False,
                   "proxima_pagina": page["next_page"], "motivo": "FONTE_ANALYTICS_NAO_CONFIRMADA"}
        status = getattr(exc, "http_origem", None)
        attempts = getattr(exc, "tentativas", None)
        if type(status) is int and (status == 429 or 500 <= status <= 599):
            failure.update(motivo=f"FARMALIDER_HTTP_{status}", http_origem=status)
            if type(attempts) is int and attempts > 0:
                failure["tentativas_na_pagina"] = attempts
        return scope | failure
    complete = financial_read_confirmed(result)
    if complete:
        candidate.replace(directory / "analytics-ultima-leitura.sqlite3")
        pending.unlink()
    elif result["paginacao_completa"]:
        # A fonte retornou as páginas, mas a conferência rejeitou o conteúdo.
        # Uma nova consulta integral permite incorporar a correção da origem.
        candidate.unlink()
    return scope | result | {"estado": "leitura_concluida" if complete else "parcial"}


def reports_directory():
    return Path(os.getenv("HUB_FONTES_RECIBOS_DIR", str(PRODUCTION_STATE / "agregados")))


def create_sources_prod_app():
    require_scope(production=True)
    tokens = {
        name: private_token(variable)
        for name, variable in (
            ("analytics", "HUB_ANALYTICS_PROD_TRIGGER_FILE"),
            ("meta", "HUB_META_PROD_TRIGGER_FILE"),
        )
    }
    if min(map(len, tokens.values())) < 32 or len(set(tokens.values())) != 2:
        raise ProbePending("CREDENCIAIS_INTERNAS_DISTINTAS_OBRIGATORIAS")
    app = FastAPI(title="FarmaLíder · Leituras horárias · Produção", docs_url=None, redoc_url=None, openapi_url=None)

    def authorize(name, authorization):
        if not compare_digest(authorization.encode(), ("Bearer " + tokens[name]).encode()):
            raise HTTPException(401, "AUTENTICACAO_INVALIDA")

    def scheduled(name, authorization, execution, period=None):
        authorize(name, authorization)
        if not source_receipts.valid_execution(execution):
            raise HTTPException(400, "EXECUCAO_N8N_INVALIDA")
        now = datetime.now(BUSINESS_TIMEZONE)
        if period and not (0 <= (period.fim - period.inicio).days < 31 and period.fim <= now.date()):
            raise HTTPException(422, "RECORTE_INVALIDO")
        directory = reports_directory()
        try:
            with exclusive(name, directory=PRODUCTION_STATE):
                initial = source_receipts.reserve(directory, name, execution, now)
                if initial["estado"] not in {"em_execucao", "leitura_em_andamento"}:
                    return initial
                now = datetime.fromisoformat(initial["corte_belem"])
                scope = analytics_scope(PRODUCTION_STATE, now) if name == "analytics" else {}
                try:
                    deadline = monotonic() + 12 * 60
                    if name == "analytics":
                        with farmalider_client_from_worker(production=True, deadline=deadline) as source:
                            result = hourly_analytics(source, PRODUCTION_STATE, now)
                    else:
                        first, last = now.date() - timedelta(days=7), now.date()
                        if period:
                            first, last = period.inicio, period.fim
                        scope = {"inicio": first.isoformat(), "fim": last.isoformat()}
                        with meta_client_from_worker(production=True, deadline=deadline) as source:
                            result = meta_observation(source, first, last)
                        result.update(
                            estado="parcial", inicio=first.isoformat(), fim=last.isoformat(),
                            leitura_midia="concluida", motivo="ATRIBUICAO_FARMA_E_CAC_PENDENTES",
                        )
                        if os.getenv("HUB_ATRIBUICAO_DSN_FILE"):
                            try:
                                commercial = commercial_feed.commercial_period(first, last, result, deadline, closed=period is None, checkpoint_dir=PRODUCTION_STATE)
                                result["comercial"] = commercial
                                if commercial["situacao"] in {"conferida", "sem_veiculacao"}:
                                    result.update(estado="conferido")
                                    result.pop("motivo")
                            except commercial_feed.ClassificationPending as exc:
                                result["motivo"] = str(exc)
                                result["classificacoes_weni"] = exc.progress
                            except ProbePending as exc:
                                result["motivo"] = str(exc)
                            except Exception:
                                result["motivo"] = "EVIDENCIA_COMERCIAL_NAO_CONFIRMADA"
                except Exception:
                    result = scope | {"estado": "parcial", "motivo": "FONTE_NAO_CONFIRMADA"}
                report = initial | result | {"confirmado_em": datetime.now(BUSINESS_TIMEZONE).isoformat()}
                source_receipts.finish(directory, report)
                receipt(report, PRODUCTION_STATE / (name + "-ultima-tentativa.json"))
                if name == "analytics" and report["estado"] == "leitura_concluida":
                    receipt(report, PRODUCTION_STATE / (name + "-ultima-leitura.json"))
                return report
        except ProbePending as exc:
            if str(exc) == "LEITURA_EM_ANDAMENTO":
                # Uma entrega repetida durante o processamento compartilha o recibo.
                # A consulta seguinte distingue a rodada pulada da que possui a trava.
                return source_receipts.reserve(directory, name, execution, now, state="leitura_em_andamento")
            raise HTTPException(503, "FONTE_NAO_CONFIRMADA") from None
        except Exception:
            raise HTTPException(503, "LEITURA_INTERROMPIDA") from None

    @app.get("/v1/farma/{name}/recibos/{identifier}")
    def find_receipt(name: Literal["analytics", "meta"], identifier: str, authorization: str = Header(default="")):
        authorize(name, authorization)
        report = source_receipts.lookup(reports_directory(), name, identifier)
        if report is None:
            raise HTTPException(404, "RECIBO_NAO_ENCONTRADO")
        return report

    @app.post("/v1/farma/analytics/horario")
    def analytics_hour(authorization: str = Header(default=""), x_n8n_execution_id: str = Header(default="")):
        return scheduled("analytics", authorization, x_n8n_execution_id)

    @app.post("/v1/farma/meta/horario")
    def meta_hour(body: Period | None = None, authorization: str = Header(default=""), x_n8n_execution_id: str = Header(default="")):
        return scheduled("meta", authorization, x_n8n_execution_id, body)

    return app


def create_app():
    require_scope()
    tokens = {
        name: private_token(variable)
        for name, variable in (
            ("analytics", "HUB_ANALYTICS_HML_TRIGGER_FILE"),
            ("meta", "HUB_META_HML_TRIGGER_FILE"),
        )
    }
    if (
        any(len(token) < 32 for token in tokens.values())
        or len(set(tokens.values())) != 2
    ):
        raise ProbePending("CREDENCIAIS_INTERNAS_DISTINTAS_OBRIGATORIAS")

    app = FastAPI(
        title="NexoFlow · Conferências de fontes · Homologação",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def auth(name, provided):
        if not compare_digest(provided.encode(), ("Bearer " + tokens[name]).encode()):
            raise HTTPException(401, "AUTENTICACAO_INVALIDA")

    @app.post("/v1/farma/analytics/conferir")
    def check_analytics(body: Period, authorization: str = Header(default="")):
        auth("analytics", authorization)
        now = datetime.now(BUSINESS_TIMEZONE)
        if not 0 <= (body.fim - body.inicio).days <= 30 or body.fim > now.date():
            raise HTTPException(422, "RECORTE_INVALIDO")
        return checked("analytics", body.inicio, body.fim, now)

    @app.post("/v1/farma/meta/conferir")
    def check_meta(body: Period | None = None, authorization: str = Header(default="")):
        auth("meta", authorization)
        now = datetime.now(BUSINESS_TIMEZONE)
        if body is not None:
            if not 0 <= (body.fim - body.inicio).days <= 30 or body.fim > now.date():
                raise HTTPException(422, "RECORTE_INVALIDO")
            return checked("meta-ready", body.inicio, body.fim, now)
        return checked("meta", now.date() - timedelta(days=7), now.date(), now)

    @app.post("/v1/farma/meta/validar-atribuicao")
    def check_commercial_meta(body: Period, authorization: str = Header(default="")):
        auth("meta", authorization)
        try:
            with exclusive("meta-comercial"):
                source = checked_json(COMMERCIAL_CAPTURE, os.environ["HUB_META_CAPTURA_COMERCIAL_SHA256"])
                comparison = checked_json(COMMERCIAL_REFERENCE, os.environ["HUB_META_REFERENCIA_COMERCIAL_SHA256"])
                result = validate_commercial_replay(source, comparison, body.inicio, body.fim)
                receipt(result, STATE / "meta-comercial-ultima-tentativa.json")
                return result
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError, ProbePending):
            raise HTTPException(503, "REFERENCIA_COMERCIAL_META_NAO_CONFIRMADA") from None

    def checked(name, first, last, now):
        try:
            with exclusive("meta" if name == "meta-ready" else name):
                if name == "analytics":
                    query = HistoryQuery("FARMA", first.isoformat(), last.isoformat())
                    with farmalider_client_from_worker() as source:
                        result = analytics(
                            query, source, STATE / f"analytics-{query.key}.sqlite3", now
                        )
                        metrics = source.metrics_snapshot()
                    telemetry = {
                        "origem": "Hub HML · FarmaLíder",
                        "chamadas": metrics["total_requests"],
                        "p95_ms": metrics["p95_response_ms"]
                        if metrics["total_requests"]
                        else None,
                        "limites_http": metrics["rate_limits"],
                        "erros_servidor": metrics["server_errors"],
                        "erros_rede": metrics["network_errors"],
                    }
                    complete = financial_read_confirmed(result)
                else:
                    ready = reference(first, last) if name == "meta-ready" else None
                    with meta_client_from_worker() as source:
                        result = meta_observation(source, first, last, ready=ready)
                        metrics = source.metrics_snapshot()
                    count = metrics["GET"]
                    telemetry = {
                        "origem": "Hub HML · Meta",
                        "chamadas": count,
                        "media_ms": round(1000 * metrics["seconds"] / count, 2)
                        if count
                        else None,
                        "erros_http": sum(
                            value
                            for key, value in metrics.items()
                            if key.startswith(("HTTP_4", "HTTP_5"))
                        ),
                        "erros_rede": metrics["network_errors"],
                    }
                    complete = ready is None or result["paridade_com_ready"] == "confirmada"
                report = result | {
                    "ambiente": "homologacao",
                    "inicio": first.isoformat(),
                    "fim": last.isoformat(),
                    "corte_belem": now.isoformat(),
                    "confirmado_em": datetime.now(BUSINESS_TIMEZONE).isoformat(),
                    "estado": "leitura_concluida" if complete else "parcial",
                    "telemetria": telemetry,
                }
                if complete:
                    receipt(report, STATE / (name + "-ultima-leitura.json"))
                return report
        except ProbePending as exc:
            if str(exc) == "LEITURA_EM_ANDAMENTO":
                return {"estado": "em_andamento"}
            raise HTTPException(503, "FONTE_NAO_CONFIRMADA") from None
        except (HistoryError, InvalidOperation, ValueError, KeyError, TypeError):
            raise HTTPException(503, "FONTE_NAO_CONFIRMADA") from None
        except Exception:
            raise HTTPException(503, "LEITURA_INTERROMPIDA") from None

    return app
