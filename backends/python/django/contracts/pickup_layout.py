"""Retain pickup signatures and stamps before customer slots are cleared."""

from copy import deepcopy

from docx.oxml.ns import qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

from .flow_layout import _table_flow, normalize_source_layout
from .docx_tools import node_text
from .text_slots import replace_range


def normalize_pickup_source(document, profile):
    paragraphs = [
        p for p in document.paragraphs
        if "Подпись Заказчика" in p.text and "Подпись Подрядчика" in p.text
    ]
    anchors = document.element.body.xpath(".//wp:anchor")
    expected = {key for group in profile["images"] for key in group}
    if (
        len(paragraphs) != len(profile["images"])
        or [(len(t.rows), len(t.columns)) for t in document.tables]
        != [tuple(shape) for shape in profile["pickup_tables"]]
        or len(anchors) != len(expected)
        or {a.find(qn("wp:docPr")).get("id") for a in anchors} != expected
        or any(len([p for p in document.paragraphs if p.text.startswith(prefix)]) != 1
               for prefix in profile["boundaries"])
        or any(p._p.xpath(".//w:bookmarkStart | .//w:bookmarkEnd | .//w:sdt | .//w:fldSimple")
               for p in paragraphs)
    ):
        raise ValueError("Изменилась структура самовывоза; требуется проверка вёрстки")
    requisites = document.tables[0]
    if not node_text(requisites._tbl).startswith("Заказчик:"):
        raise ValueError("Не найдены реквизиты самовывоза")

    for paragraph in paragraphs:
        drawings = paragraph._p.xpath(".//w:drawing")
        for drawing in drawings:
            drawing.getparent().remove(drawing)
        position = paragraph.text.index("Подпись Подрядчика")
        table = document.add_table(rows=1, cols=2)
        paragraph._p.addprevious(table._tbl)
        for index, cell in enumerate(table.rows[0].cells):
            node = deepcopy(paragraph._p)
            copy = Paragraph(node, cell)
            if index:
                replace_range(copy, 0, position, "")
            else:
                replace_range(copy, position, len(copy.text), "")
            for old in list(cell.paragraphs):
                cell._tc.remove(old._p)
            cell._tc.append(node)
            copy.paragraph_format.left_indent = Pt(0)
            copy.paragraph_format.right_indent = Pt(0)
            copy.paragraph_format.first_line_indent = Pt(0)
            copy.paragraph_format.tab_stops.clear_all()
        for drawing in drawings:
            table.rows[0].cells[1].paragraphs[0].add_run()._r.append(drawing)
        paragraph._p.getparent().remove(paragraph._p)
    normalize_source_layout(document, profile)
    section = document.sections[0]
    _table_flow(requisites, section.page_width - section.left_margin - section.right_margin)
    for paragraph in document.paragraphs:
        if paragraph.text.strip() == "ВНИМАНИЕ!":
            paragraph.paragraph_format.keep_with_next = True
