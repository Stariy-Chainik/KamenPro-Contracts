"""Reviewed template families; source hashes identify exact, private Word versions."""

import json
from pathlib import Path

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


def definition(identifier):
    entry = next((entry for entry in DEFINITIONS if entry["id"] == identifier), None)
    if entry is None:
        raise ValueError("Шаблон не входит в проверенный набор")
    return entry


def public_definition(entry, available_variants, material=""):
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
        "recommended": entry["material"] == material,
        "available_variants": sorted(set(available_variants) & set(entry["sources"])),
        "pickup_power_of_attorney": entry.get("pickup_power_of_attorney", False),
        "balance_moments": {
            variant: moment
            for variant, moment in entry.get("balance_moments", {}).items()
            if variant in available_variants
        },
    }
