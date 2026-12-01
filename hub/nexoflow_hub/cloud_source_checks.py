"""Leituras independentes de Analytics e Meta FARMA, sem publicação."""

import fcntl
import json
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from secrets import compare_digest

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from meta_ads_recovery import observed_media_metrics, read_complete_rows
from order_history import HistoryError, HistoryQuery
from order_history_store import HistoryStore, collect
from pedido_utils import BUSINESS_TIMEZONE

from .farma_read_probe import farmalider_client_from_worker
from .meta_ready import check_media_ready, reference
from .real_read_probe import ACCOUNT, meta_client_from_worker
from .real_read_transport import ProbePending, private_token, require_scope

STATE = Path("/var/lib/nexoflow-fontes-farma")


class Period(BaseModel):
    inicio: date
    fim: date


def receipt(result, path):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


@contextmanager
def exclusive(name):
    with (STATE / (name + ".lock")).open("a") as handle:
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
                    complete = (
                        result["paginacao_completa"]
                        and not result["pendencias_financeiras"]
                        and not any(
                            result["contagens"].get(state)
                            for state in ("pendente", "ignorado")
                        )
                    )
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
