"""Destinos de conversa incluídos na apuração de mídia do Delivery."""

import re

# O cadastro da Weni e a associação comercial informada pelo segmento têm origens distintas.
PET_LINHAS = {
    "559140081030": "weni_delivery",
    "5591981543221": "celular_delivery",
    "5591981120084": "funcao_em_analise",
    "5591984028635": "banho_e_tosa",
    "559186374234": "canal_em_analise",
}


def numero_brasileiro(valor):
    digitos = re.sub(r"\D", "", str(valor or ""))
    if len(digitos) in (10, 11):
        return "55" + digitos
    return digitos


RULE = "weni_multicanal_v1"
FARMA_PAGE = "1644344475834589"
PET_PAGE = "108949468217867"
PAGE_BY_SEGMENT = {"FARMA": FARMA_PAGE, "PET": PET_PAGE}
CHANNELS = {"WHATSAPP", "INSTAGRAM_DIRECT", "MESSENGER"}
NON_MESSAGE = {
    "INSTAGRAM_PROFILE", "INSTAGRAM_PROFILE_AND_FACEBOOK_PAGE", "FACEBOOK_PAGE", "ON_PAGE",
    "ON_VIDEO", "ON_POST", "WEBSITE", "PHONE_CALL", "APP", "SHOP_AUTOMATIC", "SHOP",
}
CTA_CHANNEL = {
    "WHATSAPP_MESSAGE": "WHATSAPP", "MESSAGE_WHATSAPP": "WHATSAPP",
    "INSTAGRAM_MESSAGE": "INSTAGRAM_DIRECT", "OPEN_MESSENGER": "MESSENGER",
    "MESSAGE_PAGE": "MESSENGER",
}
NON_MESSAGE_GOALS = {
    "VISIT_INSTAGRAM_PROFILE", "PROFILE_VISIT", "PROFILE_AND_PAGE_ENGAGEMENT",
    "POST_ENGAGEMENT", "THRUPLAY", "LANDING_PAGE_VIEWS",
}


def message_channels(destination):
    """Aceita somente enumerações formadas inteiramente pelos três canais atendidos."""
    value = str(destination or "").upper()
    if value in CHANNELS:
        return {value}
    if not value.startswith("MESSAGING_"):
        return set()
    parts = value.removeprefix("MESSAGING_").replace("INSTAGRAM_DIRECT", "DIRECT").split("_")
    channels = {"INSTAGRAM_DIRECT" if item == "DIRECT" else item for item in parts}
    if not channels <= CHANNELS or len(channels) != len(parts):
        return set()
    return channels


def destination_kind(page, destination, *, cta=None, goal=None, official_target=False, conflicting_target=False, segmento="FARMA"):
    """Confere o autor e o destino. A receita exige prova separada da conversa na Weni."""
    pagina_do_segmento = PAGE_BY_SEGMENT[segmento]
    destination = str(destination or "").upper()
    channels = message_channels(destination)
    if not channels and destination in {"", "UNDEFINED", "MESSAGING"}:
        if goal not in NON_MESSAGE_GOALS and cta in CTA_CHANNEL:
            channels = {CTA_CHANNEL[cta]}
    if channels:
        if "WHATSAPP" in channels and conflicting_target:
            return "pendente"
        if str(page or "") == pagina_do_segmento or (official_target and channels == {"WHATSAPP"}):
            return "multi" if len(channels) > 1 else "confirmado"
        return "pendente"
    if destination in NON_MESSAGE or (not destination or destination == "UNDEFINED") and (
            cta == "VIEW_INSTAGRAM_PROFILE" or goal in NON_MESSAGE_GOALS):
        return "outro"
    return "pendente"
