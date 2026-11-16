"""Synthetic pickup regression cases; no customer documents or signature assets."""

from io import BytesIO

from django.test import SimpleTestCase
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches
from PIL import Image

from .engine import replace_paragraph
from .flow_layout import normalize_source_layout
from .remaining_layout import PROFILES, normalize_remaining_source
from .signature_layout import _text
from .test_signature_layout import words


def pickup_fixture(template="pickup-acrylic", variant="2"):
    source_hash, entry = next(
        (key, item) for key, item in PROFILES.items()
        if item["template"] == template and item["variant"] == variant
    )
    profile = entry["profile"]
    document = Document()
    payment = document.add_paragraph("3.3.1. Предоплата {{first}} рублей.")
    signatures = []
    for _ in profile["images"]:
        signatures.append(document.add_paragraph(
            "Подпись Заказчика: __________________ Подпись Подрядчика: __________________"
        ))
    document.add_paragraph(profile["boundaries"][0] + "ЛОГИЯ")
    requisites = None
    for rows, columns in profile["pickup_tables"]:
        table = document.add_table(rows=rows, cols=columns)
        if requisites is None:
            requisites = table
            table.cell(0, 0).text = "Заказчик: старые данные"
            table.cell(0, 1).text = "Подрядчик: неизменяемые реквизиты"
    pictures = {}
    for group_index, group in enumerate(profile["images"]):
        for index, identifier in enumerate(group):
            # This stamp was anchored in a client cell later cleared by preparation.
            paragraph = requisites.cell(0, 0).paragraphs[0] if group_index == 1 and not index else signatures[group_index]
            stream = BytesIO()
            Image.new("RGB", (10, 20), "blue").save(stream, "PNG")
            stream.seek(0)
            image = paragraph.add_run().add_picture(stream, width=Inches(0.6))._inline
            image.tag = qn("wp:anchor")
            image.find(qn("wp:docPr")).set("id", identifier)
            image.xpath(".//a:xfrm")[0].set("rot", "16199969")
            pictures[identifier] = image
    return document, source_hash, payment, requisites, pictures


class RemainingLayoutTests(SimpleTestCase):
    def test_pickup_stamp_survives_client_and_payment_replacement(self):
        document, source_hash, payment, requisites, pictures = pickup_fixture()
        before = words(document)
        geometry = {
            key: (dict(p.find(qn("wp:extent")).attrib), p.xpath(".//a:xfrm")[0].xml)
            for key, p in pictures.items()
        }
        vendor_text = requisites.cell(0, 1).text
        normalize_remaining_source(document, "pickup-acrylic", source_hash)
        self.assertEqual(words(document), before)
        self.assertEqual(requisites.cell(0, 1).text, vendor_text)
        vendor = requisites.cell(0, 1)._tc.xml
        replace_paragraph(payment, "3.3.1. Предоплата 999 рублей.")
        for row in requisites.rows:
            row.cells[0].text = "Новые данные заказчика с переносом строки\nТестовый адрес"
        self.assertEqual(requisites.cell(0, 1)._tc.xml, vendor)
        self.assertFalse(document.element.body.xpath(".//wp:anchor"))
        images = document.element.body.xpath(".//wp:inline")
        self.assertEqual(len(images), 4)
        for image in images:
            identifier = image.find(qn("wp:docPr")).get("id")
            self.assertEqual(
                (dict(image.find(qn("wp:extent")).attrib), image.xpath(".//a:xfrm")[0].xml),
                geometry[identifier],
            )

    def test_source_without_signature_images_gets_no_invented_image_rows(self):
        document, source_hash, *_ = pickup_fixture("pickup-quartz", "1")
        before = words(document)
        normalize_remaining_source(document, "pickup-quartz", source_hash)
        self.assertEqual(words(document), before)
        self.assertFalse(document.element.body.xpath(".//w:drawing"))
        signatures = [t for t in document.tables if _text(t.rows[-1].cells[0]._tc).startswith("Подпись Заказчика")]
        self.assertEqual([len(t.rows) for t in signatures], [1, 1, 1])

    def test_changed_pickup_shape_or_wrong_family_fails_before_mutation(self):
        for change in ("shape", "drawing", "heading", "family", "unknown"):
            document, source_hash, _, requisites, pictures = pickup_fixture()
            template = "pickup-acrylic"
            if change == "shape":
                requisites.add_row()
            elif change == "drawing":
                image = next(iter(pictures.values()))
                image.getparent().remove(image)
            elif change == "heading":
                p = next(p for p in document.paragraphs if p.text.startswith("5. ТЕХНО"))
                p._p.getparent().remove(p._p)
            elif change == "family":
                template = "pickup-quartz"
            else:
                source_hash = "unknown"
            before = document.element.xml
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize_remaining_source(document, template, source_hash)
            self.assertEqual(document.element.xml, before)

    def test_quartz_price_rows_and_customer_acknowledgment_keep_their_structure(self):
        document = Document()
        document.add_paragraph("4. ПРАВА И ОБЯЗАТЕЛЬСТВА")
        signature = document.add_table(rows=1, cols=2)
        signature.cell(0, 0).text = "Подпись Заказчика: ______"
        signature.cell(0, 1).text = "Подпись Подрядчика: ______"
        prices = []
        for size in (24, 15):
            table = document.add_table(rows=size, cols=5)
            table.cell(0, 0).text = "наименование"
            table.cell(0, 3).text = "комментарии"
            table.cell(size - 1, 0).text = "Работа без изменений"
            prices.append(table)
        acknowledgment = document.add_table(rows=1, cols=2)
        acknowledgment.cell(0, 0).text = "Подпись Заказчика: ______"
        before = words(document)
        profile = {"images": [[]], "duplicate": None, "signature_rows": [1],
                   "boundaries": ["4. ПРАВА"], "price_rows": [24, 15],
                   "price_columns": [5, 5], "comment_columns": [3, 3]}
        normalize_source_layout(document, profile)
        self.assertEqual(words(document), before)
        self.assertEqual([len(t.rows) for t in prices], [24, 15])
        self.assertEqual(len(acknowledgment.rows), 1)
        self.assertFalse(acknowledgment._tbl.xpath(".//w:drawing"))
        for table in prices:
            self.assertIsNotNone(table.rows[0]._tr.trPr.find(qn("w:tblHeader")))
            for row in table.rows:
                self.assertIsNotNone(row._tr.trPr.find(qn("w:cantSplit")))
