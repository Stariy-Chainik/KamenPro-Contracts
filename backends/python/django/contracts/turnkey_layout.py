"""Exact source profiles for the two reviewed turnkey acrylic variants."""

from .flow_layout import normalize_source_layout


SOURCE_SHA256 = "0348e26da10d505ffd6722f66d0d489f922d0337c7280b5f4129104e18ddfd89"
# Drawing IDs are locators in this one SHA-256-pinned source, not a classifier.
IMAGE_GROUPS = (
    ("760582040", "3"),
    ("1448788701", "1056493239"),
    ("2139181669", "836229729"),
    ("2065403820", "2123937224"),
    ("1347825160", "1983299030"),
)
DUPLICATE_STAMP = "6"
VARIANT_1_SHA256 = "dfffb66a32edca8da12a413d5266fe278710505f5eb33ed41797d062ff4ffffa"
SOURCE_PROFILES = {
    SOURCE_SHA256: {
        "images": IMAGE_GROUPS,
        "duplicate": DUPLICATE_STAMP,
        "signature_rows": [1, 15, 1, 1, 1],
        "boundaries": ("4. ПРАВА",),
        "price_columns": [5, 7],
        "comment_columns": [3, 3],
    },
    VARIANT_1_SHA256: {
        "images": (
            ("3",), ("258822178",), ("705476991",), ("974008633",), ("1242918735",),
        ),
        "duplicate": None,
        "signature_rows": [1, 13, 1, 1, 1],
        "boundaries": ("4. ПРАВА",),
        "price_columns": [6, 5],
        "comment_columns": [4, 3],
    },
}


def normalize_turnkey_source(document, source_hash=SOURCE_SHA256):
    profile = SOURCE_PROFILES.get(source_hash)
    if profile is None:
        raise ValueError("Непроверенная версия шаблона под ключ")
    normalize_source_layout(document, profile)
