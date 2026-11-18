"""Reviewed template families; source hashes identify exact, private Word versions."""

import json
from pathlib import Path

from .payment_rules import payment_options

DEFINITIONS = json.loads(Path(__file__).with_name("template_definitions.json").read_text())
COMPANY_FIELDS = (
    "company_name",
    "company_ogrn",
    "company_inn",
    "company_kpp",
    "company_address",
    "company_director",
    "company_director_genitive",
    "company_bank",
    "company_account",
    "company_bik",
    "company_corr_account",
)


def matches_card_material(template_material, card_material):
    return card_material not in ("acrylic", "quartz") or template_material == card_material


def definition(identifier, *, card_material=""):
    entry = next((entry for entry in DEFINITIONS if entry["id"] == identifier), None)
    if entry is None:
        raise ValueError("Шаблон не входит в проверенный набор")
    if not matches_card_material(entry["material"], card_material):
        raise ValueError("Выберите шаблон для материала из карточки")
    return entry


def public_definition(entry, available_variants, material="", *, pickup=False):
    return {
        key: entry[key]
        for key in (
            "id",
            "label",
            "material",
            "kind",
            "customer_type",
            "min_days",
            "max_days",
            "payment_schedules",
            "payment_methods",
        )
    } | {
        "document_payment_schedule": entry.get("document_payment_schedule", ""),
        "recommended": entry["material"] == material and (not pickup or entry["kind"] == "pickup"),
        "available_variants": sorted(set(available_variants) & set(entry["sources"])),
        "pickup_power_of_attorney": entry.get("pickup_power_of_attorney", False),
        "balance_moments": {
            variant: moment
            for variant, moment in entry.get("balance_moments", {}).items()
            if variant in available_variants
        },
    }


def template_choices(entries, material, delivery_type="", scheme=""):
    pickup = str(delivery_type).strip().casefold() == "самовывоз"
    specific_schedule = scheme in ("100", "50/20/20/10")
    templates = [
        public_definition(definition(entry["id"]), entry["variants"], material, pickup=pickup and not specific_schedule)
        for entry in entries
    ]
    templates = [template for template in templates if template["available_variants"]
                 and matches_card_material(template["material"], material)
                 and (not scheme or scheme in template["payment_schedules"])]
    templates.sort(key=lambda template: not template["recommended"])
    recommended = [template["id"] for template in templates if template["recommended"]]
    return {
        "templates": templates,
        "payment_options": payment_options(),
        "suggested_template": recommended[0] if (pickup or specific_schedule) and len(recommended) == 1 else "",
    }
