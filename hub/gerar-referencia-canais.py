"""Gera o índice de anúncios a partir do catálogo da conta e das páginas autoras."""
import argparse
import json
from pathlib import Path

from nexoflow_hub.delivery_channels import (
    FARMA_PAGE,
    PAGE_BY_SEGMENT,
    PET_LINHAS,
    destination_kind,
    message_channels,
    numero_brasileiro,
)

# Quatro criativos conferidos no catálogo de 03/12/2026. O destino de conjunto é
# UNDEFINED; o URL do botão e a página autora fornecem a prova do destino de tráfego.
INSTAGRAM_FARMA = "http://instagram.com/farmaliderfarmacias"
SITE_FARMA = "https://www.farmaliderfarmacias.com/"
LINKS_CONFERIDOS = {
    "120218745302980073": ("667611942349369", "LEARN_MORE", INSTAGRAM_FARMA),
    "120220796556120073": ("1304284844198627", "APPLY_NOW", INSTAGRAM_FARMA),
    "120221376715930073": ("1599752097351042", "LEARN_MORE", INSTAGRAM_FARMA),
    "120221580456600073": ("1716067058987806", "LEARN_MORE", SITE_FARMA),
}


def link_conferido(ad, group):
    expected = LINKS_CONFERIDOS.get(ad["ad_id"])
    if expected is None:
        return False
    creative, cta, url = expected
    return (str(ad.get("pagina_id")) == FARMA_PAGE and ad.get("creative_id") == creative
            and group.get("tipo_destino") == "UNDEFINED" and group.get("otimizacao") == "LINK_CLICKS"
            and ad.get("cta") == cta and ad.get("link_criativo") == url and ad.get("links") == [url]
            and not ad.get("links_cartoes") and not ad.get("numeros_whatsapp_em_links")
            and ad.get("sinais_canal") == (["Site"] if url == SITE_FARMA else ["Perfil do Instagram"]))


def digits(value):
    return numero_brasileiro(value)


def classify_catalog(catalog, segmento="FARMA"):
    marca = {"FARMA": "FarmaLíder", "PET": "Pets Líder"}[segmento]
    pagina = PAGE_BY_SEGMENT[segmento]
    if str(catalog["conta"]["id"]) != "898435729140540":
        raise ValueError("Conta Meta divergente")
    official = {digits(line["numero_normalizado"]) for project in catalog["telefones_weni"]["projetos"]
                if project["projeto"] == "Delivery " + marca for line in project["linhas"]}
    index = {}
    for campaign in catalog["campanhas"]:
        groups = {g["adset_id"]: g for g in campaign["conjuntos"]}
        for ad in campaign["anuncios"]:
            group = groups.get(ad["adset_id"], {})
            brand = ad.get("segmento_associado")
            phones = {digits(x) for x in ad.get("numeros_whatsapp_em_links") or [] if x}
            page = str(ad.get("pagina_id") or "")
            kind = destination_kind(page, group.get("tipo_destino"), cta=ad.get("cta"),
                                    goal=group.get("otimizacao"), official_target=bool(phones & official),
                                    conflicting_target=bool(phones - official), segmento=segmento)
            if segmento == "PET" and phones:
                canais = message_channels(group.get("tipo_destino"))
                so_whatsapp = canais == {"WHATSAPP"} or (not canais and ad.get("cta") in {"WHATSAPP_MESSAGE", "MESSAGE_WHATSAPP"})
                if so_whatsapp and all(PET_LINHAS.get(n) == "banho_e_tosa" for n in phones):
                    kind = "outro"
                elif so_whatsapp and all(PET_LINHAS.get(n) in {"weni_delivery","celular_delivery"} for n in phones):
                    kind = "confirmado" if page == pagina or bool(phones & official) else "pendente"
            if kind == "pendente" and segmento == "FARMA" and link_conferido(ad, group):
                kind = "outro"
            if page != pagina and brand not in {None, "", marca, "A conferir", "Indeterminado"} and not phones & official:
                kind = "outro"
            if ad["ad_id"] in index:
                raise ValueError("Anúncio duplicado")
            index[ad["ad_id"]] = [kind, ad["adset_id"], campaign["campaign_id"]]
    return index


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("catalogo", type=Path)
    parser.add_argument("destino", type=Path)
    parser.add_argument("--segmento", choices=("FARMA","PET"), default="FARMA")
    args = parser.parse_args()
    result = classify_catalog(json.loads(args.catalogo.read_text()), args.segmento)
    args.destino.write_text(json.dumps(result, sort_keys=True))
