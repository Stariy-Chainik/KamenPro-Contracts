"""Layout repair for the visually reviewed preliminary acrylic, variant 1.

The legacy source positions six stamps relative to unrelated paragraphs. Keep
their bytes and extents, but let Word reserve space in the signature rows.
Other templates need their own rendered review before using this adapter.
"""

from copy import deepcopy

from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.table import Table
from docx.text.paragraph import Paragraph

from .text_slots import replace_matches


def _text(element):
    return "".join(element.xpath(".//w:t/text()")).strip()


def _flag(properties, name):
    if properties.find(qn(name)) is None:
        properties.append(OxmlElement(name))


def _spacer(element):
    return (
        element is not None
        and element.tag == qn("w:p")
        and not _text(element)
        and not element.xpath(
            ".//w:drawing | .//w:pict | .//w:fldSimple | .//w:instrText | .//w:sectPr"
        )
    )


def _remove_spacers(element, *, before):
    neighbour = element.getprevious() if before else element.getnext()
    while _spacer(neighbour):
        following = neighbour.getprevious() if before else neighbour.getnext()
        neighbour.getparent().remove(neighbour)
        neighbour = following
    return neighbour


def _keep_row(row):
    for cell in row.cells:
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.keep_with_next = True


def _place_stamp(stamp, table):
    for floating in list(table._tbl.tblPr.findall(qn("w:tblpPr"))):
        table._tbl.tblPr.remove(floating)
    row = table.rows[-1]
    for cell in row.cells:
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.BOTTOM
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.keep_with_next = False
    _flag(row._tr.get_or_add_trPr(), "w:cantSplit")
    inline = OxmlElement("wp:inline")
    for name in (
        "wp:extent", "wp:effectExtent", "wp:docPr", "wp:cNvGraphicFramePr", "a:graphic"
    ):
        child = stamp.find(qn(name))
        if child is not None:
            inline.append(deepcopy(child))
    paragraph = row.cells[-1].paragraphs[0].insert_paragraph_before()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.keep_with_next = True
    drawing = OxmlElement("w:drawing")
    drawing.append(inline)
    paragraph.add_run()._r.append(drawing)
    original_drawing = stamp.getparent()
    original_drawing.getparent().remove(original_drawing)


def repair_signature_layout(document, template_id, variant):
    if (template_id, variant) != ("preliminary-acrylic", "1"):
        return
    stamps = list(document.element.body.iter(qn("wp:anchor")))
    if not stamps:  # Already repaired, or a text-only template.
        return
    signatures = [
        table
        for table in document.tables
        if _text(table.rows[-1].cells[0]._tc).startswith("Подпись Заказчика")
        and _text(table.rows[-1].cells[-1]._tc).startswith("Подпись Подрядчика")
    ]
    prices = [
        table
        for table in document.tables
        if "наименование" in _text(table._tbl)[:700]
    ]
    headings = [
        [p for p in document.paragraphs if p.text.startswith(prefix)]
        for prefix in ("3. ЦЕНА", "4. ПРАВА")
    ]
    # Validate the entire known shape before moving anything. Unknown sources
    # must not silently associate a stamp with the wrong signature block.
    if (
        len(stamps) != 6
        or len(signatures) != 6
        or len(prices) != 2
        or any(len(group) != 1 for group in headings)
        or [len(table.rows) for table in signatures] != [1, 1, 15, 1, 1, 1]
        or any(len(table.rows[-1].cells) != 2 for table in signatures)
        or any(
            stamp.find(qn("a:graphic")) is None
            or stamp.find(qn("wp:extent")) is None
            for stamp in stamps
        )
    ):
        raise ValueError("Изменилась структура подписей шаблона; требуется проверка вёрстки")

    for stamp, table in zip(stamps, signatures):
        _place_stamp(stamp, table)
    for table, group in zip(signatures[:2], headings):
        heading = group[0]
        heading._p.addprevious(table._tbl)
        heading.paragraph_format.page_break_before = True
        previous = table._tbl.getprevious()
        if previous is not None and previous.tag == qn("w:p"):
            Paragraph(previous, document).paragraph_format.keep_with_next = True

    for cell in signatures[2].rows[-1].cells:
        for paragraph in list(cell.paragraphs):
            if _spacer(paragraph._p):
                cell._tc.remove(paragraph._p)
    for table in signatures:
        previous = _remove_spacers(table._tbl, before=True)
        if previous is not None and previous.tag == qn("w:p"):
            Paragraph(previous, document).paragraph_format.keep_with_next = True
        elif previous is not None and previous.tag == qn("w:tbl"):
            _keep_row(Table(previous, document).rows[-1])

    appendices = [
        p for p in document.paragraphs if p.text.casefold().startswith("приложение")
    ]
    for paragraph in appendices:
        next_node = _remove_spacers(paragraph._p, before=False)
        if next_node is not None and next_node.tag == qn("w:p"):
            _remove_spacers(next_node, before=False)
        _remove_spacers(paragraph._p, before=True)
        paragraph.paragraph_format.page_break_before = True

    # Repeat price headers and keep several rows with the following signatures.
    for table in prices:
        header_rows = 2 if "Перечень" in table.rows[0].cells[0].text else 1
        for row in table.rows[:header_rows]:
            _flag(row._tr.get_or_add_trPr(), "w:tblHeader")
    for row in prices[0].rows[-4:]:
        _keep_row(row)
    before_price = OxmlElement("w:p")
    prices[1]._tbl.addprevious(before_price)
    Paragraph(before_price, document).paragraph_format.page_break_before = True

    # Adjacent tables otherwise merge into one grid in Word/LibreOffice.
    for table in signatures:
        previous = table._tbl.getprevious()
        if previous is not None and previous.tag == qn("w:tbl"):
            spacer = OxmlElement("w:p")
            table._tbl.addprevious(spacer)
            paragraph = Paragraph(spacer, document)
            paragraph.paragraph_format.line_spacing = Pt(1)
            paragraph.paragraph_format.space_before = Pt(0)
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.paragraph_format.keep_with_next = True
    for table in document.tables:
        for row in table.rows:
            _flag(row._tr.get_or_add_trPr(), "w:cantSplit")

    # A source's literal page number was inside the first signature cell.
    # Preserve the number in its proper first-page footer instead.
    paragraph = signatures[0].rows[0].cells[1].paragraphs[-1]
    if paragraph.text.rstrip().endswith("1"):
        replace_matches(paragraph, r"\s+1\s*$", "")
        footer = document.sections[0].first_page_footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), "PAGE")
        run, text = OxmlElement("w:r"), OxmlElement("w:t")
        text.text = "1"
        run.append(text)
        field.append(run)
        footer._p.append(field)
