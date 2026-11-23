"""Display values for CRM calendar dates and measurement addresses."""

import re
from datetime import date, datetime


def iso_date(value):
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        try:
            return datetime.strptime(text, "%d.%m.%Y").date().isoformat()
        except ValueError:
            return ""


def postal_address(value):
    text = str(value or "").partition("|;|")[0]
    # Bitrix location metadata, map links and coordinate pairs are not postal addresses.
    text = re.sub(r"(?:https?://\S+|\bgeo:\S+)", "", text, flags=re.I)
    text = re.sub(r"(?<![\d.])[-+]?\d{1,2}\.\d{3,}\s*[,; ]\s*[-+]?\d{1,3}\.\d{3,}(?![\d.])", "", text)
    return text.strip(" \t\n,;|")
