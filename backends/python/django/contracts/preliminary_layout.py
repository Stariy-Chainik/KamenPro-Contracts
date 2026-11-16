"""Preparation profile for the reviewed preliminary acrylic variant 2 source."""

from .flow_layout import normalize_source_layout


SOURCE_SHA256 = "69baa2917b0667af87f01b21900ef0465d09218e21b5252f4ae716ef68414b5a"
PROFILE = {
    "images": (
        ("267200560", "522022157"),
        ("1233100737",),
        ("642192336", "1056493239"),
        ("126075557", "1587643895"),
        ("1063517391", "1064528658"),
        ("717328326", "1761103794"),
    ),
    # The requisites repeat the same bitmap at sizes differing by 454 EMU.
    "duplicate": "6",
    "duplicate_group": 2,
    "duplicate_tolerance": 500,
    "signature_rows": [1, 1, 15, 1, 1, 1],
    "boundaries": ("3. ЦЕНА", "4. ПРАВА"),
    "price_columns": [6, 5],
    "comment_columns": [4, 3],
}


def normalize_preliminary_source(document):
    normalize_source_layout(document, PROFILE)
