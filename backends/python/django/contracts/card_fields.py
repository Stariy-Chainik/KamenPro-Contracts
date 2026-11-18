"""Display values for CRM calendar dates and measurement addresses."""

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


def object_address(value):
    address = str(value or "").partition("|;|")[0].strip()
    if address.casefold().rstrip(".") == "самовывоз":
        return ""
    return address
