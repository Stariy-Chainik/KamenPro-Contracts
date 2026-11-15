"""Compatibility import for the local harness; generation lives in the app module."""

from backends.python.django.contracts.engine import (
    METHODS,
    SCHEMES,
    all_paragraphs,
    amount_text,
    build_archive,
    build_docx,
    convert_pdf,
    money,
    number_words,
    payment_from_fields,
    payments,
    prepare_template,
    replace_paragraph,
    validate,
)
