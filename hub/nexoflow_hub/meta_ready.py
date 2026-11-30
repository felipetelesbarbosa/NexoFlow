"""Conferência de mídia no universo de anúncios/dias já classificados numa READY FARMA."""

import hashlib
import json
import os
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from meta_ads_recovery import (
    observed_media_metrics,
    read_complete_rows,
    recover_direct_conversations,
)
from publication_receipt import ready_receipt_matches

from .real_read_probe import ACCOUNT
from .real_read_transport import ProbePending

REFERENCE_FILE = Path("/run/secrets/meta_ready")


def reference(first, last):
    revision = str(UUID(os.environ["HUB_META_READY_UUID"]))
    manifest = os.environ["HUB_META_READY_MANIFEST"]
    expected = os.environ["HUB_META_READY_SHA256"]
    if not all(re.fullmatch("[a-f0-9]{64}", v) for v in (expected, manifest)):
        raise ProbePending("REFERENCIA_META_INVALIDA")
    data = REFERENCE_FILE.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ProbePending("ARQUIVO_META_READY_DIVERGENTE")
    doc = json.loads(data)
    if (
        doc["fonte"] != "farma.ds_destino_meta_base_v1"
        or doc["ambiente"] != "homologacao"
        or doc["conta"] != ACCOUNT
        or not ready_receipt_matches(
            doc["recibo"], revision=revision, manifest_hash=manifest
        )
        or not (
            date.fromisoformat(doc["inicio"])
            <= first
            <= last
            <= date.fromisoformat(doc["fim"])
        )
        or not isinstance(doc["linhas"], list)
    ):
        raise ProbePending("RECORTE_OU_REVISAO_META_DIVERGENTE")
    return doc


def check_media_ready(client, first, last, account, response, rows, doc):
    """Só relê grãos expressamente classificados na revisão; não projeta novas datas."""
    if not account.get("timezone_name") or not response.get("api_version"):
        raise ProbePending("CONTEXTO_META_INCOMPLETO")
    policy = {
        "api_version": response["api_version"],
        "time_increment": response["time_increment"],
        "attribution": response["attribution"],
    }
    if response["attribution"] != {
        "mode": "explicit_windows",
        "action_report_time": "impression",
        "action_attribution_windows": ["7d_click", "1d_view"],
        "use_account_attribution_setting": False,
    }:
        raise ProbePending("ATRIBUICAO_META_DIVERGENTE")

    since, end = first.isoformat(), last.isoformat()
    grains = {}
    for row in doc["linhas"]:
        if (
            row["conta_id"] != ACCOUNT
            or row["segmento"] != "FARMA"
            or row["classificacao"] != "FARMA"
            or not re.fullmatch(r"[0-9]+", row["anuncio_id"])
            or not doc["inicio"] <= row["data"] <= doc["fim"]
        ):
            raise ProbePending("GRAO_READY_INVALIDO")
        if since <= row["data"] <= end:
            key = row["anuncio_id"], row["data"]
            if (
                key in grains
                or row["moeda"] != "BRL"
                or row["fuso"] != account["timezone_name"]
                or json.loads(row["politica_atribuicao"]) != policy
            ):
                raise ProbePending("GRAO_READY_DIVERGENTE")
            grains[key] = row

    selected = {
        (r["ad_id"], r["date_start"]): r
        for r in rows
        if (r["ad_id"], r["date_start"]) in grains
    }
    account_matches = len(selected)
    missing = set(grains) - set(selected)
    ads = (
        read_complete_rows(client.ads(ACCOUNT, limit=100, pages=None))
        if missing
        else []
    )
    recovered, summary = recover_direct_conversations(
        client,
        ACCOUNT,
        doc["linhas"],
        list(selected.values()),
        ads=ads,
        since=since,
        end=end,
        meta=account,
        attribution=response["attribution"],
        api_version=response["api_version"],
        policy=json.dumps(policy, sort_keys=True, separators=(",", ":")),
    )
    selected.update(((r["ad_id"], r["date_start"]), r) for r in recovered)
    current = {key: observed_media_metrics(row) for key, row in selected.items()}
    sums = {}
    for metric in ("investimento_original", "conversas_iniciadas_meta"):
        observed = {
            key: Decimal(metrics[metric])
            for key, metrics in current.items()
            if metrics[metric] != ""
        }
        prior = {
            key: Decimal(row[metric])
            for key, row in grains.items()
            if row[metric] not in (None, "")
        }
        comparable = observed.keys() & prior.keys()
        total = str(sum(observed.values())) if observed else None
        sums[metric] = {
            "subtotal_observado": total,
            "total_no_recorte_classificado": total
            if len(observed) == len(grains)
            else None,
            "total_na_ready": str(sum(prior.values()))
            if grains and len(prior) == len(grains)
            else None,
            "graos_sem_metrica": len(grains) - len(observed),
            "graos_sem_comparacao": len(grains) - len(comparable),
            "graos_divergentes": sum(observed[k] != prior[k] for k in comparable),
        }
    if any(item["graos_divergentes"] for item in sums.values()):
        parity = "divergente"
    elif not grains or any(item["graos_sem_comparacao"] for item in sums.values()):
        parity = "parcial"
    else:
        parity = "confirmada"

    return {
        "escopo": "anuncios_dias_classificados_na_ready",
        "revisao_referencia": doc["recibo"]["revision"],
        "versao_referencia": doc["recibo"]["version"],
        "hash_manifesto_referencia": doc["recibo"]["manifest_hash"],
        "moeda": account["currency"],
        "fuso_dos_fatos": account["timezone_name"],
        "paridade_com_ready": parity,
        "investimento_exclusivo_farma": None,
        "graos_classificados_na_ready": len(grains),
        "graos_observados_na_conta": account_matches,
        "graos_da_conta_fora_da_referencia": len(rows) - account_matches,
        "graos_classificados_sem_linha": len(grains) - len(selected),
        "recuperacao_direta": summary,
        "metricas_de_midia": sums,
        "cobertura_dos_graos_classificados": "completa"
        if grains and all(value["graos_sem_metrica"] == 0 for value in sums.values())
        else "parcial",
        "pedidos_atribuidos": None,
        "receita_atribuida": None,
        "cpa": None,
        "roas": None,
        "cac": None,
        "situacao_cac": "Histórico de compras incompleto",
        "publicado": False,
    }
