"""Synthetic regression coverage for both reviewed turnkey acrylic layouts."""

from copy import deepcopy
from io import BytesIO

from django.test import SimpleTestCase
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from PIL import Image

from .docx_tools import replace_paragraph
from .test_signature_layout import words
from .turnkey_layout import (
    IMAGE_GROUPS,
    SOURCE_SHA256,
    SOURCE_PROFILES,
    VARIANT_1_SHA256,
    normalize_turnkey_source,
)


def fixture(source_hash=SOURCE_SHA256):
    profile = SOURCE_PROFILES[source_hash]
    groups = profile["images"]
    document = Document()
    document.sections[0].different_first_page_header_footer = True
    pictures = {}

    def picture(paragraph, identifier, *, rotated=False):
        stream = BytesIO()
        Image.new("RGB", (10, 30) if rotated else (20, 20), "blue").save(stream, "PNG")
        stream.seek(0)
        run = paragraph.add_run()
        run.font.size = Pt(6)
        inline = run.add_picture(stream, width=Inches(0.6 if rotated else 1.6))._inline
        inline.tag = qn("wp:anchor")
        inline.find(qn("wp:docPr")).set("id", identifier)
        if rotated:
            inline.xpath(".//a:xfrm")[0].set("rot", "16199969")
        pictures[identifier] = inline

    def signature(rows, group):
        table = document.add_table(rows=rows, cols=2)
        labels = table.rows[-1]
        labels.cells[0].text = "Подпись Заказчика________________"
        labels.cells[1].text = "Подпись Подрядчика________________"
        if len(group) > 1:
            picture(labels.cells[1].paragraphs[0], group[1], rotated=True)
        for row in table.rows:
            height = OxmlElement("w:trHeight")
            height.set(qn("w:val"), "200")
            height.set(qn("w:hRule"), "exact")
            row._tr.get_or_add_trPr().append(height)
        return table

    payment = document.add_paragraph()
    picture(payment, groups[0][0])
    payment.add_run("3.3.2. Доплата {{balance}} рублей.").font.size = Pt(10.5)
    signatures = [signature(1, groups[0])]
    signatures[0].cell(0, 1).add_paragraph("   1")
    document.add_paragraph("3.5.5. Последний пункт оплаты.")
    document.add_paragraph("4. ПРАВА И ОБЯЗАТЕЛЬСТВА СТОРОН")
    document.add_paragraph("4.1. Текст обязательств без изменений.")
    document.add_paragraph("13. РЕКВИЗИТЫ И ПОДПИСИ СТОРОН")
    requisites = signature(profile["signature_rows"][1], groups[1])
    requisites.cell(0, 1).text = "Контакт подрядчика"
    picture(requisites.cell(1, 1).paragraphs[0], groups[1][0])
    if profile["duplicate"]:
        duplicate = deepcopy(pictures[groups[1][0]])
        duplicate.find(qn("wp:docPr")).set("id", profile["duplicate"])
        drawing = OxmlElement("w:drawing")
        drawing.append(duplicate)
        requisites.cell(2, 1).paragraphs[0].add_run()._r.append(drawing)
    signatures.append(requisites)
    document.add_paragraph("{{ATTACHMENTS}}")
    document.add_paragraph("Приложение к Договору")
    picture(document.add_paragraph("Дополнительные условия"), groups[2][0])
    signatures.append(signature(1, groups[2]))
    prices = []
    for i, size in enumerate((22, 16)):
        group = groups[i + 3]
        if not i:
            document.add_paragraph("Приложение к Договору")
        picture(document.add_paragraph(), group[0])
        table = document.add_table(rows=size, cols=profile["price_columns"][i])
        if source_hash == SOURCE_SHA256 and i:
            # The second source table has narrow grid columns under merged cells.
            table.cell(0, 4).merge(table.cell(0, 5))
        if source_hash == VARIANT_1_SHA256 and not i:
            table.cell(0, 2).merge(table.cell(0, 3))
        table.cell(0, 0).text = "наименование"
        table.cell(0, profile["comment_columns"][i]).text = "комментарии"
        table.cell(size - 1, 0).text = "Работа без изменений"
        prices.append(table)
        signatures.append(signature(1, group))
        document.add_paragraph().add_run().add_break()
        document.add_paragraph()
    return document, payment, pictures, signatures, prices


class TurnkeyLayoutTests(SimpleTestCase):
    def test_variant_one_keeps_stamps_and_merged_currency_columns(self):
        document, payment, pictures, signatures, prices = fixture(VARIANT_1_SHA256)
        before = words(document)
        shapes = {
            identifier: dict(image.find(qn("wp:extent")).attrib)
            for identifier, image in pictures.items()
        }
        spans = [[cell._tc.grid_span for cell in table.rows[0].cells] for table in prices]
        normalize_turnkey_source(document, VARIANT_1_SHA256)
        self.assertEqual(words(document), before)
        self.assertEqual(len(document.element.body.xpath(".//wp:inline")), 5)
        self.assertFalse(document.element.body.xpath(".//wp:anchor"))
        replace_paragraph(payment, "3.3.2. Доплата 999 рублей.")
        self.assertEqual(payment.runs[0].font.size, Pt(10.5))
        for table, group in zip(signatures, SOURCE_PROFILES[VARIANT_1_SHA256]["images"]):
            image = table.rows[-2]._tr.xpath(".//wp:inline")[0]
            self.assertEqual(dict(image.find(qn("wp:extent")).attrib), shapes[group[0]])
            self.assertEqual(image.find(qn("wp:docPr")).get("id"), group[0])
        for table, column, old_spans in zip(prices, [4, 3], spans):
            self.assertGreaterEqual(table.columns[column].width, Pt(88))
            self.assertEqual([cell._tc.grid_span for cell in table.rows[0].cells], old_spans)
        self.assertLess(prices[0].columns[3].width, Pt(88))

    def test_source_profile_cannot_be_applied_to_another_structure(self):
        for source_hash in ("unknown", SOURCE_SHA256):
            document, *_ = fixture(VARIANT_1_SHA256)
            before = document.element.xml
            with self.subTest(source_hash=source_hash), self.assertRaises(ValueError):
                normalize_turnkey_source(document, source_hash)
            self.assertEqual(document.element.xml, before)

    def test_images_survive_payment_replacement_with_original_geometry_and_text_font(self):
        document, payment, pictures, signatures, _ = fixture()
        before = words(document)
        identities = {
            identifier: (
                image.xpath(".//a:blip")[0].get(qn("r:embed")),
                dict(image.find(qn("wp:extent")).attrib),
                image.xpath(".//a:xfrm")[0].xml,
            )
            for identifier, image in pictures.items()
        }
        normalize_turnkey_source(document)
        self.assertEqual(words(document), before)
        self.assertFalse(document.element.body.xpath(".//wp:anchor"))
        self.assertEqual(len(document.element.body.xpath(".//wp:inline")), 10)
        replace_paragraph(payment, "3.3.2. Доплата 999 рублей.")
        self.assertEqual(payment.runs[0].font.size, Pt(10.5))
        self.assertEqual(len(document.element.body.xpath(".//wp:inline")), 10)
        for table, group in zip(signatures, IMAGE_GROUPS):
            images = table.rows[-2]._tr.xpath(".//wp:inline")
            self.assertEqual(len(images), 2)
            for image, identifier in zip(images, group):
                actual = (
                    image.xpath(".//a:blip")[0].get(qn("r:embed")),
                    dict(image.find(qn("wp:extent")).attrib),
                    image.xpath(".//a:xfrm")[0].xml,
                )
                self.assertEqual(actual, identities[identifier])

    def test_expanding_rows_and_signature_groups_have_safe_breaks(self):
        document, _, _, signatures, prices = fixture()
        normalize_turnkey_source(document)
        self.assertTrue("4. ПРАВА" in "".join(signatures[0]._tbl.getnext().xpath(".//w:t/text()")))
        for table in signatures + prices:
            for row in table.rows:
                self.assertIsNone(row._tr.trPr.find(qn("w:trHeight")))
                self.assertIsNotNone(row._tr.trPr.find(qn("w:cantSplit")))
        for table in signatures:
            self.assertTrue(table.rows[-2].cells[-1].paragraphs[0].paragraph_format.keep_with_next)
        for table in prices:
            self.assertIsNotNone(table.rows[0]._tr.trPr.find(qn("w:tblHeader")))
        self.assertEqual(prices[1]._tbl.getprevious().getprevious(), signatures[3]._tbl)
        self.assertEqual(len(signatures[0].rows[-1].cells[-1].paragraphs), 1)

    def test_changed_source_shape_is_rejected_before_any_mutation(self):
        for change in ("missing_drawing", "different_duplicate", "changed_grid"):
            document, _, pictures, _, _ = fixture()
            if change == "missing_drawing":
                image = pictures[IMAGE_GROUPS[0][0]]
                image.getparent().remove(image)
            elif change == "different_duplicate":
                duplicate = document.element.body.xpath('.//wp:anchor[wp:docPr/@id="6"]')[0]
                duplicate.xpath(".//a:blip")[0].set(qn("r:embed"), "unexpected")
            else:
                price = document.tables[-2]
                price._tbl.tblGrid.remove(price._tbl.tblGrid[-1])
            before = document.element.xml
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize_turnkey_source(document)
            self.assertEqual(document.element.xml, before)
