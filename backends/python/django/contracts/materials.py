"""Material names from structured fields and a verified, portal-scoped dictionary.

The current application cannot read lists through REST. This dictionary contains
only material names, verified in the portal UI; it grants no additional access.
"""

import json
from pathlib import Path

PROFILE = json.loads(
    (Path(__file__).parent / "profiles" / "kamenpro-materials.json").read_text(encoding="utf-8")
)


def material_code(label):
    text = str(label).casefold()
    matches = [
        code
        for stem, code in (("акрил", "acrylic"), ("кварц", "quartz"), ("натурал", "natural"))
        if stem in text
    ]
    return matches[0] if len(matches) == 1 else ""


def reference_label(domain, entity_type, field_code, field, value):
    """Never apply an element ID to another portal, field or dictionary."""
    if (
        domain.casefold() != PROFILE["domain"]
        or entity_type != PROFILE["entity_type"]
        or field_code != PROFILE["field"]
        or field.get("type") != "iblock_element"
        or str((field.get("settings") or {}).get("IBLOCK_ID", "")) != PROFILE["iblock_id"]
    ):
        return ""
    return PROFILE["labels"].get(str(value), "")
