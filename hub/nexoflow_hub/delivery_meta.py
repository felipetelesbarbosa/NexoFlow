"""Inventário de anúncios Meta do Delivery FARMA. O recibo guarda somente agregados."""
import hashlib
import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


from .real_read_probe import ACCOUNT

PHONES = Path("/var/lib/nexoflow-fontes-farma-prod/whatsapp-delivery.sha256")
FIELDS = ("id,name,effective_status,adset{name,end_time,destination_type,promoted_object},"
          "campaign{name},creative{call_to_action_type,object_story_spec,asset_feed_spec,link_url}")
WA_CTA = {"WHATSAPP_MESSAGE", "MESSAGE_WHATSAPP", "SEND_WHATSAPP_MESSAGE"}
PHONE_KEYS = {"whatsapp_phone_number", "whatsapp_number"}
URL_KEYS = {"link", "url", "website_url", "link_url"}


def phone(value):
    if not isinstance(value, str) or not re.fullmatch(r"[+0-9 ()-]+", value):
        return None
    digits = re.sub(r"\D", "", value)
    return hashlib.sha256(digits.encode()).hexdigest() if 8 <= len(digits) <= 15 else None


def wa_link(value):
    if not isinstance(value, str):
        return False, None
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"http", "https"}:
            if parsed.hostname in {"wa.me", "www.wa.me"}:
                return True, phone(parsed.path.strip("/"))
            if parsed.hostname in {"api.whatsapp.com", "web.whatsapp.com", "whatsapp.com", "www.whatsapp.com"}:
                return True, phone(parse_qs(parsed.query).get("phone", [None])[0])
        if parsed.scheme == "whatsapp" and parsed.netloc == "send":
            return True, phone(parse_qs(parsed.query).get("phone", [None])[0])
    except ValueError:
        return False, None
    return False, None


def creative_destinations(obj):
    """Somente campos relativos ao CTA. Não procurar números em texto de anúncio."""
    whats, numbers = False, set()
    if isinstance(obj, list):
        children = obj
    elif isinstance(obj, dict):
        children = obj.values()
        for key, value in obj.items():
            if key in PHONE_KEYS and phone(value):
                whats = True
                numbers.add(phone(value))
            elif key in URL_KEYS:
                linked, target = wa_link(value)
                whats |= linked
                if target:
                    numbers.add(target)
            elif key in {"type", "app_destination", "call_to_action_type"} and isinstance(value, str):
                whats |= value.upper() in WA_CTA | {"WHATSAPP"}
            elif key == "call_to_action_types" and isinstance(value, list):
                whats |= any(t in WA_CTA for t in value if isinstance(t, str))
    else:
        return False, set()
    for child in children:
        if isinstance(child, (list, dict)):
            flag, targets = creative_destinations(child)
            whats |= flag
            numbers.update(targets)
    return whats, numbers


def classify(ad, official):
    group, campaign, creative = (ad.get(k) or {} for k in ("adset", "campaign", "creative"))
    labels = [unicodedata.normalize("NFKD", str(x.get("name") or "")).encode("ascii","ignore").decode().lower()
              for x in (ad, group, campaign)]
    named = any("farmalider" in re.sub(r"[^a-z]", "", label) and "delivery" in label for label in labels)
    dest = str(group.get("destination_type") or "").upper()
    button, targets = creative_destinations(creative)
    group_phone = phone((group.get("promoted_object") or {}).get("whatsapp_phone_number"))
    if not targets and group_phone and (button or dest == "WHATSAPP"):
        targets.add(group_phone)
    return ("confirmado" if named or targets & official else "outro"), named


def current_status(ad, cutoff):
    state = str(ad.get("effective_status") or "").upper()
    until = (ad.get("adset") or {}).get("end_time")
    if until and datetime.fromisoformat(until) <= cutoff:
        return "finalizado"
    if state in {"PAUSED", "CAMPAIGN_PAUSED", "ADSET_PAUSED"}:
        return "pausado"
    if state in {"ARCHIVED", "DELETED", "DISAPPROVED", "WITH_ISSUES"}:
        return "inativo"
    if state == "ACTIVE":
        return "ativo"
    return "em_conferencia"


def observe(client, rows, first, last, cutoff, zone):
    official = set(PHONES.read_text().splitlines())
    if not official or any(not re.fullmatch("[a-f0-9]{64}", v) for v in official):
        raise ValueError("referencia empresarial indisponivel")
    # Varrer a conta inteira inclui anúncios sem a marca no nome.
    catalog = client._pages("act_" + ACCOUNT + "/ads", {"fields": FIELDS}, 100, None)
    if catalog.get("parcial") is not False:
        raise ValueError("inventario parcial")
    matches, counts, status = {}, Counter(), Counter()
    for ad in catalog["dados"]:
        identifier = ad["id"]
        if identifier in matches:
            raise ValueError("anuncio repetido")
        result, named = classify(ad, official)
        matches[identifier] = result
        counts[result] += 1
        if result == "confirmado":
            status[current_status(ad, cutoff)] += 1
            counts["sem_nome"] += int(not named)
    days = {(first + timedelta(days=n)).isoformat(): {"confirmados": 0, "pendentes": 0,
            "impressoes": 0, "investimento_centavos": 0} for n in range((last-first).days+1)}
    for row in rows:
        imp, spend = int(row["impressions"]), Decimal(row["spend"])
        if imp < 0 or not spend.is_finite() or spend < 0 or spend * 100 != (spend * 100).to_integral_value():
            raise ValueError("metrica invalida")
        if not imp and not spend:
            continue
        outcome = matches.get(row["ad_id"])
        if outcome is None:
            historical = {key: {"name": row.get(key + "_name")} for key in ("adset", "campaign")}
            historical["name"] = row.get("ad_name")
            outcome, _ = classify(historical, official)
        day = days[row["date_start"]]
        if outcome == "confirmado":
            day["confirmados"] += 1
            day["impressoes"] += imp
            day["investimento_centavos"] += int(spend * 100)
        elif outcome == "pendente":
            day["pendentes"] += 1
    return {"fonte": "meta_ads", "conta": ACCOUNT, "segmento": "FARMA", "criterio": 2,
            "corte": cutoff.isoformat(), "fuso_midia": zone, "catalogo": len(matches),
            "confirmados": counts["confirmado"], "sem_nome": counts["sem_nome"],
            "destinos_pendentes": counts["pendente"], "status": dict(status), "dias": days}
