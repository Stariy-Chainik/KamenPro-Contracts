"""Structured CRM payment labels and selectable contract inputs."""

import re

from .materials import REFERENCE_PROFILES


def payment_from_fields(fields):
    label = str(fields.get("payment_terms") or "").strip()
    prefix = re.split(r"\s*\(|\s*(?=%)|\s+(?=[^\d\s/:–—-])", label, maxsplit=1)[0].strip()
    parts = re.split(r"(?:\s*[/：:\-–—]\s*|\s+)", prefix)
    if parts in (["100"], ["100", "0"], ["100", "0", "0"]):
        return "100"
    schedule = "/".join(parts)
    if schedule in ("50/20/20/10", "50/20/20", "50/20/30"):
        return "50/20/30"
    return schedule if schedule in ("70/30", "80/20", "50/0/50", "50/50/0") else ""


def display_terms(label):
    if payment_from_fields({"payment_terms": label}) == "50/20/30":
        return "50/20/30 (предварительный договор)"
    return label


def method_code(label):
    value = str(label).strip().casefold().replace("ё", "е")
    if "эквайринг" in value or "онлайн" in value or "сбп" in value:
        return "online"
    if "налич" in value and "безнал" not in value:
        return "cash"
    if "безнал" in value or "счет" in value or "по реквизитам" in value:
        return "bank"
    return ""


def payment_options():
    return {
        "terms": [{"label": display_terms(label), "code": payment_from_fields({"payment_terms": label})}
                  for label in REFERENCE_PROFILES["payment_terms"]["labels"].values()],
        "methods": [{"label": label, "code": method_code(label)}
                    for label in REFERENCE_PROFILES["method"]["labels"].values()],
    }


def check_card_payment(card, supplied):
    for key in ("scheme", "method"):
        if card.get(key) and card[key] != supplied.get(key):
            raise ValueError("Проверьте условия и вид оплаты из карточки")
