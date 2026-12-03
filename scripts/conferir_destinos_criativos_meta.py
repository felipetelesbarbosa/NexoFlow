"""Confere uma página de criativos exportados da Meta sem acessar a rede."""

import json
import re
import sys
from urllib.parse import parse_qs, urlsplit


def numero_oferecido(link):
    if not isinstance(link, str):
        return None
    try:
        url = urlsplit(link)
        if (
            url.scheme != "https"
            or url.username is not None
            or url.port not in (None, 443)
        ):
            return None
        host = url.hostname
    except ValueError:
        return None
    if host == "wa.me":
        numero = url.path.removesuffix("/").removeprefix("/")
    elif (
        host in {"api.whatsapp.com", "web.whatsapp.com"}
        and url.path.rstrip("/") == "/send"
    ):
        numeros = parse_qs(url.query, keep_blank_values=True).get("phone", [])
        if len(numeros) != 1:
            return None
        numero = numeros[0]
    else:
        return None
    return numero if re.fullmatch(r"[1-9][0-9]{6,14}", numero) else None


def conferir(pagina):
    if not isinstance(pagina, dict):
        raise ValueError("Esperada uma página de criativos da Meta.")
    criativos = pagina.get("ad_creatives", pagina.get("data"))
    if not isinstance(criativos, list):
        raise ValueError("Lista de criativos ausente.")
    resultado = []
    for criativo in criativos:
        if (
            not isinstance(criativo, dict)
            or not isinstance(criativo.get("id"), str)
            or not criativo["id"].isascii()
            or not criativo["id"].isdigit()
        ):
            raise ValueError("ID textual de criativo ausente ou inválido.")
        dados = (criativo.get("object_story_spec") or {}).get("link_data") or {}
        principal = {
            numero_oferecido(url)
            for url in (criativo.get("link_url"), dados.get("link"))
        }
        cartoes = set()
        for origem in (criativo, dados):
            for indice, cartao in enumerate(origem.get("child_attachments") or [], 1):
                numero = numero_oferecido(cartao.get("link"))
                if numero:
                    cartoes.add((indice, numero))
        resultado.append(
            {
                "criativo": criativo["id"],
                "numeros_no_link_principal": sorted(n for n in principal if n),
                "numeros_nos_cartoes": [
                    {"posicao": indice, "numero_oferecido": numero}
                    for indice, numero in sorted(cartoes)
                ],
            }
        )
    return {
        "ha_proxima_pagina": bool(
            pagina.get("next_cursor") or (pagina.get("paging") or {}).get("next")
        ),
        "criativos": resultado,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(conferir(json.load(sys.stdin)), ensure_ascii=False, indent=2))
    except (ValueError, AttributeError, TypeError):
        sys.exit("Página de criativos inválida. Confira o formato da exportação.")
