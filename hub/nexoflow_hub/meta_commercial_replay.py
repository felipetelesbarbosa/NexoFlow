"""Confere atribuição comercial FARMA em um recorte privado congelado."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from uuid import UUID

from publication_receipt import ready_receipt_matches

from .real_read_transport import ProbePending, require_scope


def replay(source, first, last):
    from farmalider_customers import CustomerDirectory
    from meta_ads_attribution import (
        BELEM,
        attach_period_evidence,
        audit_conversations,
        parse_conversations,
    )

    cutoff = datetime.fromisoformat(source["corte"])
    revision = str(UUID(source["revisao_ready_hml"]))
    if (
        source["segmento"] != "FARMA"
        or source["ambiente"] != "homologacao"
        or cutoff.utcoffset() is None
        or not date.fromisoformat(source["inicio"])
        <= first
        <= last
        <= date.fromisoformat(source["fim"])
        < cutoff.astimezone(BELEM).date()
    ):
        raise ValueError("RECORTE_META_DIVERGENTE")
    media = source["tabelas"]["Meta_Ads_Diario"]
    previous = {"Meta_Ads_Diario": media}
    tables = {
        "Meta_Ads_Diario": [row.copy() for row in media],
        "BI_Meta_Resultados": source["tabelas"]["BI_Meta_Resultados"],
    }
    conversations = {
        urn: parse_conversations(rows, urn) for urn, rows in source["conversas"].items()
    }
    evidence = defaultdict(list)
    report = audit_conversations(
        tables,
        source["eventos_ctwa"],
        source["contatos_operacionais"],
        source["pedidos_operacionais"],
        source["historico"],
        source["pedidos_brutos"],
        source["cobertura_historica"],
        conversations,
        None,
        first,
        last,
        cutoff,
        weni_contacts=source["contatos_weni"],
        directory=CustomerDirectory(source["cadastros_farma"], segment="FARMA"),
        failed_urns=source["conversas_com_falha"],
        period_evidence=evidence,
    )
    # Consultas incompletas não produzem pacote de evidência candidato.
    packages = 0
    if not source["conversas_com_falha"]:
        attach_period_evidence(tables, previous, report, evidence, cutoff)
        packages = sum(
            json.loads(row["payload_api_json"] or "{}")
            .get("nf_pedidos_periodo_v1", {})
            .get("inicio")
            == first.isoformat()
            for row in tables["Meta_Ads_Diario"]
            if row["segmento"] == row["classificacao"] == "FARMA"
        )
    return {
        "ambiente": "homologacao",
        "revisao_de_referencia": revision,
        "corte_belem": cutoff.astimezone(BELEM).isoformat(),
        "publicado": False,
        "pacotes_no_recorte": packages,
        "indicadores": report,
    }


def checked_json(path, sha256):
    with path.open("rb") as handle:
        raw = handle.read(64 * 1024 * 1024 + 1)
    if len(raw) > 64 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError("ENTRADA_META_DIVERGENTE")
    return json.loads(raw)


def validate_commercial_replay(source, expected, first, last):
    result = replay(source, first, last)
    if (
        expected["ambiente"] != "homologacao"
        or expected["segmento"] != "FARMA"
        or expected["inicio"] != first.isoformat()
        or expected["fim"] != last.isoformat()
        or not re.fullmatch(r"[a-f0-9]{64}", expected["manifesto"])
        or not ready_receipt_matches(
            expected["recibo"], revision=result["revisao_de_referencia"], manifest_hash=expected["manifesto"],
        )
    ):
        raise ProbePending("REFERENCIA_COMERCIAL_META_DIVERGENTE")
    observed = result["indicadores"]
    fields = {
        "pedidos_atribuidos_no_periodo": 0,
        "receita_atribuida_anuncios_com_investimento": 2,
        "investimento_brl": 2,
        "novos_clientes_historicos_comprovados": 0,
        "cac_novos_clientes_historicos": 2,
    }
    confirmed = (
        result["pacotes_no_recorte"] > 0
        and observed["status"] == "conferida"
        and observed["pedidos_atribuidos_no_periodo"] is not None
        and observed["investimento_brl"] is not None
        and observed["novos_clientes_historicos_comprovados"] is not None
    )

    def comparable(value, places):
        return None if value is None else Decimal(str(value)).quantize(
            Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP,
        )

    divergence = [
        field for field, places in fields.items()
        if comparable(observed[field], places) != comparable(expected["indicadores"][field], places)
    ]
    return result | {
        "estado": "conferido" if confirmed and not divergence else "parcial",
        "atribuicao_farma_confirmada": bool(confirmed and not divergence),
        "indicadores_divergentes": divergence,
        "manifesto_de_referencia": expected["manifesto"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arquivo", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--inicio", required=True, type=date.fromisoformat)
    parser.add_argument("--fim", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    try:
        require_scope()
        report = replay(checked_json(args.arquivo, args.sha256), args.inicio, args.fim)
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, ProbePending):
        parser.exit(1, "Fonte ou recorte de atribuição não confirmado.\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
