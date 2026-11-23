"""Formatting regression checks use synthetic documents, without client records."""

from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase
from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from PIL import Image

from .definitions import definition
from .engine import build_docx
from .preparation import prepare_document
from .test_templates import family_form, source_document
from .text_slots import replace_matches


class TextSlotTests(SimpleTestCase):
    def test_split_marker_keeps_styles_tabs_breaks_bookmarks_and_picture(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            picture = root / "stamp.png"
            Image.new("RGB", (10, 10), "blue").save(picture)
            document = Document()
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.left_indent = Pt(12)
            paragraph.paragraph_format.tab_stops.add_tab_stop(Pt(120))
            paragraph.add_run("Заказчик:\t").bold = True
            first = paragraph.add_run("{{cus")
            first.italic = True
            first.font.size = Pt(11)
            paragraph.add_run("tomer}}")
            last = paragraph.add_run("\nПодрядчик")
            last.bold = True
            last.add_picture(str(picture))
            bookmark = OxmlElement("w:bookmarkStart")
            bookmark.set(qn("w:id"), "7")
            bookmark.set(qn("w:name"), "unchanged")
            paragraph._p.append(bookmark)
            before = last._r.xml
            replace_matches(paragraph, r"\{\{customer\}\}", lambda _: "Тестовый Заказчик")
            self.assertEqual(paragraph.text, "Заказчик:\tТестовый Заказчик\nПодрядчик")
            self.assertEqual(last._r.xml, before)
            self.assertTrue(first.italic)
            self.assertEqual(first.font.size, Pt(11))
            self.assertEqual(paragraph.paragraph_format.left_indent, Pt(12))
            self.assertIs(bookmark.getparent(), paragraph._p)
            self.assertEqual(len(document.inline_shapes), 1)

    def test_replacement_values_remain_literal_with_multiple_slots(self):
        document = Document()
        paragraph = document.add_paragraph("{{a}}\t{{b}}\nEnd")
        values = {"a": r"A\1", "b": "B\nC"}
        replace_matches(paragraph, r"\{\{(\w+)\}\}", lambda m: values[m[1]])
        self.assertEqual(paragraph.text, "A\\1\tB\nC\nEnd")

    def test_preparation_and_generation_keep_date_position_and_vendor_emphasis(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_document(root / "source.docx", definition("preliminary-acrylic"))
            document = Document(root / "source.docx")
            date = document.paragraphs[1]
            date.text = "г. Москва" + " " * 117 + "_______ 2026 г."
            intro = document.paragraphs[2]
            intro.clear()
            intro.add_run("Гражданин(ка) РФ ")
            intro.add_run("______").italic = True
            intro.add_run(", именуемый Заказчик, и ")
            vendor = intro.add_run("Тестовый подрядчик.")
            vendor.bold = True
            vendor.font.size = Pt(12)
            vendor_xml = vendor._r.xml
            document.save(root / "source.docx")
            prepare_document(root / "source.docx", root / "prepared.docx", "preliminary-acrylic")
            data = {
                **family_form("preliminary-acrylic"),
                "date": "2026-11-16",
                "customer": "Тестовый Заказчик",
            }
            build_docx(root / "prepared.docx", data, [], root / "result.docx", passport_pending=True)
            result = Document(root / "result.docx")
            date = next(p for p in result.paragraphs if p.text.startswith("г. Москва"))
            self.assertEqual(date.text, "г. Москва\t16.11.2026")
            tab = date.paragraph_format.tab_stops[0]
            self.assertEqual(tab.alignment, WD_TAB_ALIGNMENT.RIGHT)
            section = result.sections[0]
            self.assertEqual(tab.position, section.page_width - section.left_margin - section.right_margin)
            intro = next(p for p in result.paragraphs if p.text.startswith("Гражданин"))
            vendor = next(r for r in intro.runs if r.text == "Тестовый подрядчик.")
            self.assertEqual(vendor._r.xml, vendor_xml)
            self.assertTrue(next(r for r in intro.runs if r.text == data["customer"]).italic)
