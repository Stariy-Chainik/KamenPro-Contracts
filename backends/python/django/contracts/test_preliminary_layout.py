"""Synthetic preliminary acrylic v2 layout; no customer contracts or signatures."""

from copy import deepcopy
from io import BytesIO

from django.test import SimpleTestCase
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches
from PIL import Image

from .preliminary_layout import PROFILE, normalize_preliminary_source
from .test_signature_layout import words


def fixture():
    document = Document()
    document.sections[0].different_first_page_header_footer = True
    pictures, signatures, prices = {}, [], []

    def picture(paragraph, identifier, *, rotated=False):
        stream = BytesIO()
        Image.new("RGB", (10, 30) if rotated else (20, 20), "blue").save(stream, "PNG")
        stream.seek(0)
        drawing = paragraph.add_run().add_picture(stream, width=Inches(0.6 if rotated else 1.6))._inline
        drawing.tag = qn("wp:anchor")
        drawing.find(qn("wp:docPr")).set("id", identifier)
        if rotated:
            drawing.xpath(".//a:xfrm")[0].set("rot", "16199969")
        pictures[identifier] = drawing

    def signature(index):
        table = document.add_table(rows=PROFILE["signature_rows"][index], cols=2)
        table.rows[-1].cells[0].text = "Подпись Заказчика________________"
        table.rows[-1].cells[1].text = "Подпись Подрядчика________________"
        picture(table.rows[-1].cells[1].paragraphs[0], PROFILE["images"][index][-1], rotated=True)
        signatures.append(table)
        return table

    picture(document.add_paragraph("2. СРОКИ ВЫПОЛНЕНИЯ РАБОТ"), PROFILE["images"][0][0])
    document.add_paragraph("2.1. Начало пункта")
    signature(0).rows[-1].cells[1].add_paragraph("   1")
    document.add_paragraph("Продолжение пункта 2.1.")
    document.add_paragraph("2.3. Последний пункт раздела")
    document.add_paragraph("3. ЦЕНА ДОГОВОРА")
    document.add_paragraph("3.5. Последний пункт раздела")
    document.add_paragraph("4. ПРАВА И ОБЯЗАТЕЛЬСТВА СТОРОН")
    document.add_paragraph("4.1. Начало пункта")
    signature(1)
    document.add_paragraph("Продолжение пункта 4.1.")
    document.add_paragraph("13. РЕКВИЗИТЫ И ПОДПИСИ СТОРОН")
    requisites = signature(2)
    requisites.cell(0, 1).text = "Контакт подрядчика"
    picture(requisites.cell(1, 1).paragraphs[0], PROFILE["images"][2][0])
    duplicate = deepcopy(pictures[PROFILE["images"][2][0]])
    duplicate.find(qn("wp:docPr")).set("id", PROFILE["duplicate"])
    extent = duplicate.find(qn("wp:extent"))
    extent.set("cx", str(int(extent.get("cx")) + 454))
    drawing = OxmlElement("w:drawing")
    drawing.append(duplicate)
    requisites.cell(2, 1).paragraphs[0].add_run()._r.append(drawing)
    document.add_paragraph("{{ATTACHMENTS}}")
    document.add_paragraph("Приложение к Договору")
    picture(document.add_paragraph("Дополнительные условия"), PROFILE["images"][3][0])
    signature(3)
    for i, size in enumerate((22, 16)):
        if not i:
            document.add_paragraph("Приложение к Договору")
        picture(document.add_paragraph(), PROFILE["images"][i + 4][0])
        table = document.add_table(rows=size, cols=PROFILE["price_columns"][i])
        if not i:
            table.cell(1, 2).merge(table.cell(1, 3))
        table.cell(0, 0).text = "наименование"
        table.cell(size - 1, 0).text = "Работа без изменений"
        prices.append(table)
        signature(i + 4)
        document.add_paragraph().add_run().add_break()
    return document, signatures, prices, pictures


class PreliminaryLayoutTests(SimpleTestCase):
    def test_six_signature_blocks_follow_sections_and_preserve_original_picture_boxes(self):
        document, signatures, prices, pictures = fixture()
        before = words(document)
        extents = {key: dict(image.find(qn("wp:extent")).attrib) for key, image in pictures.items()}
        normalize_preliminary_source(document)
        self.assertEqual(words(document), before)
        self.assertFalse(document.element.body.xpath(".//wp:anchor"))
        self.assertEqual(len(document.element.body.xpath(".//wp:inline")), 11)
        for table, group in zip(signatures, PROFILE["images"]):
            images = table.rows[-2]._tr.xpath(".//wp:inline")
            self.assertEqual([image.find(qn("wp:docPr")).get("id") for image in images], list(group))
            for image, key in zip(images, group):
                self.assertEqual(dict(image.find(qn("wp:extent")).attrib), extents[key])
                self.assertEqual(image.xpath(".//a:xfrm")[0].get("rot"), pictures[key].xpath(".//a:xfrm")[0].get("rot"))
            self.assertTrue(table.rows[-2].cells[1].paragraphs[0].paragraph_format.keep_with_next)
        for table, prefix in zip(signatures[:2], PROFILE["boundaries"]):
            self.assertTrue("".join(table._tbl.getnext().xpath(".//w:t/text()")).startswith(prefix))
        for table in signatures + prices:
            for row in table.rows:
                self.assertIsNotNone(row._tr.trPr.find(qn("w:cantSplit")))
                self.assertIsNone(row._tr.trPr.find(qn("w:trHeight")))
        self.assertEqual(prices[0].cell(1, 2)._tc.grid_span, 2)

    def test_changed_picture_or_missing_section_is_rejected_without_mutation(self):
        for change in ("size", "different_image", "missing_heading"):
            document, *_ = fixture()
            duplicate = document.element.body.xpath('.//wp:anchor[wp:docPr/@id="6"]')[0]
            if change == "size":
                extent = duplicate.find(qn("wp:extent"))
                extent.set("cx", str(int(extent.get("cx")) + 47))
            elif change == "different_image":
                duplicate.xpath(".//a:blip")[0].set(qn("r:embed"), "unexpected")
            else:
                heading = next(p for p in document.paragraphs if p.text.startswith("3. ЦЕНА"))
                document.element.body.remove(heading._p)
            before = document.element.xml
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize_preliminary_source(document)
            self.assertEqual(document.element.xml, before)
