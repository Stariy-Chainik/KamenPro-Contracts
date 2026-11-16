"""Synthetic layout regression fixtures; no customer contracts or stamps."""

from collections import Counter
from io import BytesIO

from django.test import SimpleTestCase
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches
from PIL import Image

from .signature_layout import repair_signature_layout


def layout_fixture():
    document = Document()
    document.sections[0].different_first_page_header_footer = True
    stamps, signatures = [], []

    def stamp(paragraph):
        stream = BytesIO()
        Image.new("RGB", (4, 4), (len(stamps) * 40, 80, 120)).save(stream, format="PNG")
        stream.seek(0)
        drawing = paragraph.add_run().add_picture(stream, width=Inches(1.6))._inline
        drawing.tag = qn("wp:anchor")
        stamps.append(drawing)

    def signature(rows=1):
        table = document.add_table(rows=rows, cols=2)
        table.rows[-1].cells[0].text = "Подпись Заказчика___________________"
        table.rows[-1].cells[1].text = "Подпись Подрядчика___________________"
        signatures.append(table)
        return table

    stamp(document.add_paragraph("2. СРОКИ"))
    document.add_paragraph("2.1. Начало пункта")
    signature().cell(0, 1).paragraphs[0].add_run("    1")
    document.add_paragraph("Продолжение пункта 2.1.")
    document.add_paragraph("2.3. Последний пункт раздела")
    document.add_paragraph("3. ЦЕНА ДОГОВОРА")
    document.add_paragraph("3.5. Последний пункт раздела")
    stamp(document.add_paragraph("4. ПРАВА И ОБЯЗАННОСТИ"))
    document.add_paragraph("4.1.2. Начало пункта")
    signature()
    document.add_paragraph("Продолжение пункта 4.1.2.")
    document.add_paragraph("13. РЕКВИЗИТЫ")
    requisites = signature(15)
    requisites.cell(0, 1).text = "Контакт подрядчика"
    stamp(requisites.rows[-1].cells[1].add_paragraph())
    document.add_paragraph("{{ATTACHMENTS}}")
    document.add_paragraph("Приложение к Договору")
    document.add_paragraph()
    document.add_paragraph("Дополнительные условия")
    stamp(document.add_paragraph("Последнее условие"))
    document.add_paragraph()
    signature()
    prices = []
    for index in range(2):
        if not index:
            document.add_paragraph("Приложение к Договору")
        stamp(document.add_paragraph())
        table = document.add_table(rows=8, cols=2)
        table.cell(0, 0).text = "Перечень" if not index else "наименование"
        table.cell(1, 0).text = "наименование" if not index else "Работа"
        for row_index, row in enumerate(table.rows[2:], 1):
            row.cells[0].text = f"Работа {index}-{row_index}"
            row.cells[1].text = "100"
        prices.append(table)
        document.add_paragraph()
        signature()
    document.add_paragraph()
    document.add_paragraph("Приложение к Договору")
    document.add_paragraph("Уход без изменений")
    return document, stamps, signatures, prices


def words(document):
    parts = [document.part] + [
        rel.target_part
        for rel in document.part.rels.values()
        if not rel.is_external and rel.reltype.endswith(("/footer", "/header"))
    ]
    return Counter(
        " ".join(" ".join(part.element.xpath(".//w:t/text()")) for part in parts).split()
    )


class SignatureLayoutTests(SimpleTestCase):
    def test_stamps_reserve_space_with_their_signatures_and_keep_image_identity(self):
        document, stamps, signatures, prices = layout_fixture()
        before_words = words(document)
        before_images = [
            stamp.xpath(".//a:blip")[0].get(qn("r:embed")) for stamp in stamps
        ]
        before_extents = [dict(stamp.find(qn("wp:extent")).attrib) for stamp in stamps]
        original_contact = signatures[2].cell(0, 1)._tc.xml
        repair_signature_layout(document, "preliminary-acrylic", "1")
        self.assertFalse(list(document.element.body.iter(qn("wp:anchor"))))
        self.assertEqual(words(document), before_words)
        self.assertEqual(signatures[2].cell(0, 1)._tc.xml, original_contact)
        for table, image_id, extent in zip(signatures, before_images, before_extents):
            row = table.rows[-1]
            self.assertEqual(len(row._tr.xpath(".//wp:inline")), 1)
            self.assertIsNotNone(row._tr.trPr.find(qn("w:cantSplit")))
            inline = row._tr.xpath(".//wp:inline")[0]
            self.assertEqual(inline.xpath(".//a:blip")[0].get(qn("r:embed")), image_id)
            self.assertEqual(dict(inline.find(qn("wp:extent")).attrib), extent)
            self.assertEqual(table._tbl.getprevious().tag, qn("w:p"))
        for table, heading in zip(signatures[:2], ("3. ЦЕНА", "4. ПРАВА")):
            following_text = "".join(table._tbl.getnext().xpath(".//w:t/text()"))
            self.assertTrue(following_text.startswith(heading))
        self.assertTrue(prices[0].rows[0]._tr.xpath("./w:trPr/w:tblHeader"))
        self.assertTrue(prices[1].rows[0]._tr.xpath("./w:trPr/w:tblHeader"))
        self.assertTrue(
            document.sections[0].first_page_footer._element.xpath(
                ".//w:fldSimple[@w:instr='PAGE']"
            )
        )

    def test_repair_is_idempotent(self):
        document, *_ = layout_fixture()
        repair_signature_layout(document, "preliminary-acrylic", "1")
        before = document.element.xml
        repair_signature_layout(document, "preliminary-acrylic", "1")
        self.assertEqual(document.element.xml, before)

    def test_unreviewed_templates_are_untouched(self):
        for template, variant in [("preliminary-acrylic", "2"), ("preliminary-quartz", "1")]:
            document, *_ = layout_fixture()
            before = document.element.xml
            repair_signature_layout(document, template, variant)
            self.assertEqual(document.element.xml, before)

    def test_changed_structure_is_rejected_before_mutation(self):
        document, stamps, *_ = layout_fixture()
        stamps[0].getparent().remove(stamps[0])
        before = document.element.xml
        with self.assertRaisesMessage(ValueError, "структура подписей"):
            repair_signature_layout(document, "preliminary-acrylic", "1")
        self.assertEqual(document.element.xml, before)
