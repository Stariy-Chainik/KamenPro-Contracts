"""Exact, individually reviewed source layouts; no filename classification."""

import json
from pathlib import Path

from .flow_layout import normalize_source_layout
from .pickup_layout import normalize_pickup_source


PROFILES = json.loads(Path(__file__).with_name("remaining_layout_profiles.json").read_text())


def normalize_remaining_source(document, template_id, source_hash):
    entry = PROFILES.get(source_hash)
    if entry is None or entry["template"] != template_id:
        raise ValueError("Непроверенный исходник договора")
    profile = entry["profile"]
    if "pickup_tables" in profile:
        normalize_pickup_source(document, profile)
    else:
        normalize_source_layout(document, profile)
