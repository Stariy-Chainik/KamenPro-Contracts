"""Which reviewed layout repair a Word source gets, by its exact SHA-256.

Each repair belongs to one visually reviewed source version. A source without
a profile is prepared as it is; a remaining-family profile refuses a foreign template.
"""

from .preliminary_layout import SOURCE_SHA256 as PRELIMINARY_SHA256, normalize_preliminary_source
from .remaining_layout import PROFILES as REMAINING_PROFILES, normalize_remaining_source
from .turnkey_layout import SOURCE_PROFILES as TURNKEY_PROFILES, normalize_turnkey_source


def normalize_reviewed_source(document, template_id, source_hash):
    if template_id == "turnkey-acrylic":
        if source_hash in TURNKEY_PROFILES:
            normalize_turnkey_source(document, source_hash)
    elif template_id == "preliminary-acrylic" and source_hash == PRELIMINARY_SHA256:
        normalize_preliminary_source(document)
    elif source_hash in REMAINING_PROFILES:
        normalize_remaining_source(document, template_id, source_hash)
