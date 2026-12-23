"""Shared flow layout for explicitly reviewed contract source profiles."""

from copy import deepcopy
import re

from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

from .docx_tools import keep_row, node_text, page_number_to_footer, remove_spacers, set_flag


def _inline(anchor):
    """Let the document renderer reserve the original transformed picture box."""
    inline = OxmlElement("wp:inline")
    for name in ("wp:extent", "wp:effectExtent", "wp:docPr", "wp:cNvGraphicFramePr", "a:graphic"):
        child = anchor.find(qn(name))
        if child is not None:
            inline.append(deepcopy(child))
    effect = inline.find(qn("wp:effectExtent"))
    if effect is not None:
        for side in ("l", "t", "r", "b"):
            effect.set(side, "0")
    return inline


def _detach(anchor):
    drawing = anchor.getparent()
    run = drawing.getparent()
    run.remove(drawing)
    if all(child.tag == qn("w:rPr") for child in run):
        run.getparent().remove(run)


def _table_flow(table, width, *, comment_column=None):
    props = table._tbl.tblPr
    for floating in list(props.findall(qn("w:tblpPr"))):
        props.remove(floating)
    table.autofit = False
    old = [column.width for column in table.columns]
    total = sum(old)
    widths = [round(width * value / total) for value in old]
    if comment_column is not None:
        # Keep «комментарии» on one line without shrinking its source font.
        extra = max(0, Pt(88) - widths[comment_column])
        widths[0] -= extra
        widths[comment_column] += extra
    for column, value in zip(table.columns, widths):
        column.width = value
    for row in table.rows:
        trpr = row._tr.get_or_add_trPr()
        for height in list(trpr.findall(qn("w:trHeight"))):
            trpr.remove(height)
        set_flag(trpr, "w:cantSplit")
        for cell in row.cells:
            start = cell._tc.grid_offset
            cell.width = sum(widths[start : start + cell._tc.grid_span])
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.widow_control = True


def normalize_source_layout(document, profile):
    """Validate the entire reviewed shape before moving any source elements."""
    by_id, signatures, prices, headings = _checked_shape(document, profile)
    if profile["duplicate"]:
        _drop_duplicate_stamp(by_id, profile)
    section = document.sections[0]
    width = section.page_width - section.left_margin - section.right_margin
    for table, group in zip(signatures, profile["images"]):
        _stamps_into_signature(table, group, by_id, width)
    # Place signatures after complete sections rather than inside a clause.
    for table, group in zip(signatures, headings):
        heading = group[0]
        heading._p.addprevious(table._tbl)
        heading.paragraph_format.page_break_before = True
    _first_page_number_to_footer(signatures[0], section)
    _paginate_sections(document)
    _separate_signatures(document, signatures)
    _flow_price_tables(document, prices, profile, width)


def _checked_shape(document, profile):
    """Images by drawing id, signature and price tables, section headings: exactly as reviewed."""
    groups = profile["images"]
    duplicate_id = profile["duplicate"]
    anchors = list(document.element.body.iter(qn("wp:anchor")))
    by_id = {a.find(qn("wp:docPr")).get("id"): a for a in anchors}
    signatures = [
        table for table in document.tables
        if node_text(table.rows[-1].cells[0]._tc).startswith("Подпись Заказчика")
        and node_text(table.rows[-1].cells[-1]._tc).startswith("Подпись Подрядчика")
    ]
    prices = [t for t in document.tables if "наименование" in node_text(t._tbl)[:700]]
    headings = [
        [p for p in document.paragraphs if p.text.startswith(prefix)]
        for prefix in profile["boundaries"]
    ]
    expected = {i for group in groups for i in group}
    if duplicate_id:
        expected.add(duplicate_id)
    if (
        len(anchors) != len(expected) or set(by_id) != expected
        or [len(t.rows) for t in signatures] != profile["signature_rows"]
        or [len(t.rows) for t in prices] != profile.get("price_rows", [22, 16])
        or any(len(group) != 1 for group in headings)
        or any(len(t.columns) != 2 for t in signatures)
        or [len(t.columns) for t in prices] != profile["price_columns"]
        or any(
            a.find(qn("a:graphic")) is None or a.find(qn("wp:extent")) is None
            for a in anchors
        )
    ):
        raise ValueError("Изменилась структура шаблона; требуется проверка вёрстки")
    return by_id, signatures, prices, headings


def _drop_duplicate_stamp(by_id, profile):
    """Keep one occurrence of the same stamp in the requisites signature block."""
    groups = profile["images"]
    duplicate, original = by_id[profile["duplicate"]], by_id[groups[profile.get("duplicate_group", 1)][0]]
    if (
        duplicate.xpath(".//a:blip")[0].get(qn("r:embed")) != original.xpath(".//a:blip")[0].get(qn("r:embed"))
        or any(
            abs(int(duplicate.find(qn("wp:extent")).get(axis))
                - int(original.find(qn("wp:extent")).get(axis)))
            > profile.get("duplicate_tolerance", 0)
            for axis in ("cx", "cy")
        )
    ):
        raise ValueError("Изменилась повторная печать в реквизитах")
    _detach(duplicate)


def _stamps_into_signature(table, group, by_id, width):
    """Floating stamps become inline pictures in a row of their own above the signature labels."""
    labels = table.rows[-1]
    if group:
        image_row = table.add_row()
        labels._tr.addprevious(image_row._tr)
        paragraph = image_row.cells[-1].paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        paragraph.paragraph_format.space_before = Pt(6)
        paragraph.paragraph_format.space_after = Pt(3)
        paragraph.paragraph_format.keep_with_next = True
        paragraph.paragraph_format.line_spacing = 1
        for index, image_id in enumerate(group):
            anchor = by_id[image_id]
            if index:
                paragraph.add_run(" ").font.size = Pt(6)
            drawing = OxmlElement("w:drawing")
            drawing.append(_inline(anchor))
            paragraph.add_run()._r.append(drawing)
            _detach(anchor)
        keep_row(image_row)
    _table_flow(table, width)
    for cell in labels.cells:
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.BOTTOM
        for p in cell.paragraphs:
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.keep_with_next = False
    for row in table.rows:
        for cell in row.cells:
            for p in list(cell.paragraphs):
                if len(cell.paragraphs) > 1 and not node_text(p._p) and not p._p.xpath(".//w:drawing"):
                    cell._tc.remove(p._p)


def _first_page_number_to_footer(signature, section):
    number = signature.rows[-1].cells[-1].paragraphs[-1]
    if page_number_to_footer(number, section):
        if not number.text.strip() and len(number._p.getparent()) > 1:
            number._p.getparent().remove(number._p)


def _paginate_sections(document):
    """Headings stay with their text; every appendix starts on a page of its own."""
    for p in document.paragraphs:
        p.paragraph_format.widow_control = True
        title = p.text.strip()
        if re.match(r"^\d+\.\s*[А-ЯЁ][А-ЯЁ\s]+$", title) or re.match(r"^\d+\.\d+\..*:$", title):
            p.paragraph_format.keep_with_next = True
        if title.casefold().startswith("приложение"):
            p.paragraph_format.page_break_before = True
            p.paragraph_format.keep_with_next = True
            remove_spacers(p._p, before=True)
            following = remove_spacers(p._p, before=False)
            if following is not None and following.tag == qn("w:p"):
                remove_spacers(following, before=False)


def _separate_signatures(document, signatures):
    for table in signatures:
        previous = remove_spacers(table._tbl, before=True)
        if previous is not None and previous.tag == qn("w:p"):
            Paragraph(previous, document).paragraph_format.keep_with_next = True
        if previous is not None and previous.tag == qn("w:tbl"):
            spacer = OxmlElement("w:p")
            table._tbl.addprevious(spacer)
            p = Paragraph(spacer, document)
            p.paragraph_format.line_spacing = Pt(1)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.keep_with_next = True


def _flow_price_tables(document, prices, profile, width):
    """Price tables fit the page, repeat their header and keep the totals together."""
    for table, column in zip(prices, profile["comment_columns"]):
        _table_flow(table, width, comment_column=column)
        for row in table.rows[:2 if "Перечень" in node_text(table.rows[0]._tr) else 1]:
            set_flag(row._tr.get_or_add_trPr(), "w:tblHeader")
        for row in table.rows[-3:]:
            keep_row(row)
    if len(prices) > 1:
        remove_spacers(prices[1]._tbl, before=True)
        page = OxmlElement("w:p")
        prices[1]._tbl.addprevious(page)
        paragraph = Paragraph(page, document)
        paragraph.paragraph_format.page_break_before = True
        paragraph.paragraph_format.line_spacing = Pt(1)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.keep_with_next = True
