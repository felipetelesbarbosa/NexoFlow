"""Confere atribuição comercial FARMA em um recorte privado congelado."""

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from uuid import UUID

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arquivo", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--inicio", required=True, type=date.fromisoformat)
    parser.add_argument("--fim", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    try:
        require_scope()
        with args.arquivo.open("rb") as handle:
            raw = handle.read(64 * 1024 * 1024 + 1)
        if (
            len(raw) > 64 * 1024 * 1024
            or hashlib.sha256(raw).hexdigest() != args.sha256
        ):
            raise ValueError("ENTRADA_META_DIVERGENTE")
        report = replay(json.loads(raw), args.inicio, args.fim)
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, ProbePending):
        parser.exit(1, "Fonte ou recorte de atribuição não confirmado.\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
