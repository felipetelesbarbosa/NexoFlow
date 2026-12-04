"""Confere eventos CTWA e abertura da conversa no projeto Pets, somente em leitura."""

import argparse
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

BELEM = ZoneInfo("America/Belem")
FLOWS = "https://flows.weni.ai/api/v2/"
ABERTURA = "conversion_conversation_started"
MAX_PAGINAS = 200


class LeituraIncompleta(ValueError):
    """Código estável que pode aparecer no relatório agregado."""


def instante(texto):
    try:
        valor = datetime.fromisoformat(texto)
    except (ValueError, TypeError):
        raise LeituraIncompleta("DATA_INVALIDA") from None
    if valor.tzinfo is None:
        raise LeituraIncompleta("DATA_SEM_FUSO")
    return valor.astimezone(UTC)


def eventos(ler, inicio, fim, tipo, *, urn=None):
    cursor = inicio
    while cursor < fim:
        limite = min(cursor + timedelta(days=7), fim)
        params = {
            "date_start": cursor.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "date_end": limite.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "limit": 100,
        }
        if tipo == ABERTURA:
            params["contact_urn"] = urn
        else:
            params["event_name"] = tipo
        offset = 0
        vistas = set()
        for _ in range(MAX_PAGINAS):
            pagina = ler("events", dict(params, offset=offset))
            if not isinstance(pagina, list) or len(pagina) > params["limit"]:
                raise LeituraIncompleta("FORMATO_DA_PAGINA")
            if not pagina:
                break
            digest = sha256(json.dumps(pagina, sort_keys=True).encode()).digest()
            if digest in vistas:
                raise LeituraIncompleta("PAGINA_REPETIDA")
            vistas.add(digest)
            for linha in pagina:
                if not isinstance(linha, dict):
                    raise LeituraIncompleta("EVENTO_INVALIDO")
                if tipo == ABERTURA:
                    # O endpoint por contato devolve também outros eventos da conversa.
                    if (
                        linha.get("event_name") != ABERTURA
                        or linha.get("key") != "capi"
                    ):
                        continue
                elif linha.get("event_name") != tipo:
                    raise LeituraIncompleta("TIPO_DE_EVENTO_DIVERGENTE")
                if urn is not None and linha.get("contact_urn") != urn:
                    raise LeituraIncompleta("CONTATO_DE_ABERTURA_DIVERGENTE")
                data = instante(linha.get("date"))
                if cursor <= data < limite:
                    yield linha, data
            offset += len(pagina)
        else:
            raise LeituraIncompleta("LIMITE_DE_PAGINAS")
        cursor = limite


def associacoes(ler, inicio, fim, anuncios, aberturas_ate):
    cliques = defaultdict(set)
    aberturas = defaultdict(set)
    for evento, data in eventos(ler, inicio, fim, "ctwa"):
        meta = evento.get("metadata")
        if not isinstance(meta, dict):
            raise LeituraIncompleta("CTWA_SEM_METADATA")
        anuncio = meta.get("campaign_source")
        if (
            not isinstance(anuncio, str)
            or not anuncio.isascii()
            or not anuncio.isdigit()
        ):
            raise LeituraIncompleta("CTWA_SEM_ANUNCIO")
        clique = meta.get("ctwa_id")
        mensagem = meta.get("external_msg_id")
        urn = evento.get("contact_urn")
        if not all(isinstance(x, str) and x.strip() for x in (clique, mensagem, urn)):
            raise LeituraIncompleta("CTWA_SEM_IDENTIFICADORES")
        if (
            not urn.startswith("whatsapp:")
            or not urn[9:].isascii()
            or not urn[9:].isdigit()
        ):
            raise LeituraIncompleta("CTWA_SEM_ORIGEM_WHATSAPP")
        cliques[clique].add((urn, mensagem, anuncio, data))
    contatos = {
        urn
        for valores in cliques.values()
        for urn, _, ad, _ in valores
        if ad in anuncios
    }
    for contato in sorted(contatos):
        for evento, data in eventos(ler, inicio, aberturas_ate, ABERTURA, urn=contato):
            meta = evento.get("metadata")
            if not isinstance(meta, dict):
                raise LeituraIncompleta("ABERTURA_SEM_METADATA")
            clique = meta.get("ctwa_id")
            if not isinstance(clique, str) or clique not in cliques:
                continue
            # Só um anúncio e uma mensagem de origem inequívocos podem corroborar a abertura.
            referencias = {
                str(meta[k]) for k in ("referral_source_id", "source_id") if meta.get(k)
            }
            tipos = {
                meta[k]
                for k in ("referral_source_type", "source_type")
                if isinstance(meta.get(k), str)
            }
            anuncio = (
                next(iter(referencias))
                if len(referencias) == 1 and tipos == {"ad"}
                else ""
            )
            urn = evento.get("contact_urn")
            mensagem = meta.get("message_id")
            if not isinstance(mensagem, str) or not isinstance(urn, str):
                raise LeituraIncompleta("ABERTURA_SEM_IDENTIFICADORES")
            aberturas[clique].add((urn, mensagem, anuncio, data))
    contagem = dict(
        cliques_catalogo=0, aberturas_confirmadas=0, abertura_pendente=0, em_revisao=0
    )
    for clique, valores in cliques.items():
        if not any(linha[2] in anuncios for linha in valores):
            continue
        contagem["cliques_catalogo"] += 1
        if len(valores) != 1:
            contagem["em_revisao"] += 1
            continue
        urn, mensagem, anuncio, data_clique = next(iter(valores))
        observadas = aberturas.get(clique)
        if not observadas:
            contagem["abertura_pendente"] += 1
        elif all(
            (u, m, a) == (urn, mensagem, anuncio) and d >= data_clique
            for u, m, a, d in observadas
        ):
            contagem["aberturas_confirmadas"] += 1
        else:
            contagem["em_revisao"] += 1
    return contagem


def conferir(ler, org_flows, anuncios, inicio, fim, *, aberturas_ate=None):
    if aberturas_ate is None:
        aberturas_ate = fim
    if any(d.tzinfo is None for d in (inicio, fim, aberturas_ate)):
        raise ValueError("Informe horários com fuso.")
    if fim <= inicio or aberturas_ate < fim or not anuncios:
        raise ValueError("Informe um intervalo válido e o catálogo de anúncios Pets.")
    try:
        org = ler("org", {})
        if (
            not isinstance(org, dict)
            or org.get("name") != "Delivery Pets Líder"
            or org.get("uuid") != str(org_flows)
        ):
            raise LeituraIncompleta("PROJETO_DIVERGENTE")
        totais = associacoes(ler, inicio, fim, anuncios, aberturas_ate)
    except LeituraIncompleta as exc:
        return {"paginacao_completa": False, "motivo": str(exc)}
    return {"paginacao_completa": True, **totais}


def main():
    import requests

    from executor import AMBIENTE, fonte, sessao

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inicio", required=True, type=instante)
    parser.add_argument(
        "--fim", required=True, type=instante, help="Limite exclusivo, com fuso."
    )
    parser.add_argument(
        "--org-flows",
        required=True,
        type=UUID,
        help="UUID autorizado de org.json do Pets.",
    )
    parser.add_argument(
        "--catalogo", required=True, type=Path, help="Saída de conferir_catalogo.py"
    )
    parser.add_argument(
        "--aberturas-ate",
        type=instante,
        help="Limite exclusivo posterior para a releitura das aberturas.",
    )
    args = parser.parse_args()
    catalogo = json.loads(args.catalogo.read_text())
    anuncios = {str(anuncio["anuncio"]) for anuncio in catalogo}
    token = fonte()["WENI_API_TOKEN"]
    with sessao() as sess:

        def ler(rota, params):
            try:
                with sess.get(
                    FLOWS + rota + ".json",
                    params=params,
                    timeout=(5, 40),
                    allow_redirects=False,
                    headers={"Authorization": "Token " + token},
                ) as r:
                    if r.status_code != 200:
                        raise LeituraIncompleta(f"WENI_HTTP_{r.status_code}")
                    return r.json()
            except requests.exceptions.JSONDecodeError:
                raise LeituraIncompleta("WENI_JSON_INVALIDO") from None
            except requests.RequestException:
                raise LeituraIncompleta("WENI_SEM_RESPOSTA") from None

        resultado = conferir(
            ler,
            args.org_flows,
            anuncios,
            args.inicio,
            args.fim,
            aberturas_ate=args.aberturas_ate,
        )
    print(
        json.dumps(
            {
                "segmento": "PET",
                "ambiente": AMBIENTE,
                "inicio_belem": args.inicio.astimezone(BELEM).isoformat(),
                "fim_exclusivo_belem": args.fim.astimezone(BELEM).isoformat(),
                "aberturas_ate_exclusivo_belem": (args.aberturas_ate or args.fim)
                .astimezone(BELEM)
                .isoformat(),
                "leitura_belem": datetime.now(BELEM).isoformat(),
                **resultado,
            }
        )
    )
    return 0 if resultado["paginacao_completa"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
