"""Names from structured fields and reference values verified in the portal UI."""

import json
from pathlib import Path

PROFILE = json.loads(
    (Path(__file__).parent / "profiles" / "kamenpro-materials.json").read_text(encoding="utf-8")
)
DELIVERY_PROFILE = json.loads(
    (Path(__file__).parent / "profiles" / "kamenpro-delivery.json").read_text(encoding="utf-8")
)


def material_code(label):
    text = str(label).casefold()
    matches = [
        code
        for stem, code in (("акрил", "acrylic"), ("кварц", "quartz"), ("натурал", "natural"))
        if stem in text
    ]
    return matches[0] if len(matches) == 1 else ""


def reference_label(domain, entity_type, field_code, field, value, profile=PROFILE):
    """Never apply an element ID to another portal, field or dictionary."""
    if (
        domain.casefold() != profile["domain"]
        or entity_type != profile["entity_type"]
        or field_code != profile["field"]
        or field.get("type") != "iblock_element"
        or str((field.get("settings") or {}).get("IBLOCK_ID", "")) != profile["iblock_id"]
    ):
        return ""
    return profile["labels"].get(str(value), "")
