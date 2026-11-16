"""Flow layout for the two exact reviewed turnkey acrylic sources.

Run before placeholder preparation: in variant 2 replacing a payment paragraph
otherwise deletes its anchored stamp and inherits the drawing run's 6-point style.
"""

from copy import deepcopy
import re

from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

from .signature_layout import _flag, _keep_row, _remove_spacers, _text
from .text_slots import replace_matches


SOURCE_SHA256 = "0348e26da10d505ffd6722f66d0d489f922d0337c7280b5f4129104e18ddfd89"
# Drawing IDs are locators in this one SHA-256-pinned source, not a classifier.
IMAGE_GROUPS = (
    ("760582040", "3"),
    ("1448788701", "1056493239"),
    ("2139181669", "836229729"),
    ("2065403820", "2123937224"),
    ("1347825160", "1983299030"),
)
DUPLICATE_STAMP = "6"
VARIANT_1_SHA256 = "dfffb66a32edca8da12a413d5266fe278710505f5eb33ed41797d062ff4ffffa"
SOURCE_PROFILES = {
    SOURCE_SHA256: {
        "images": IMAGE_GROUPS,
        "duplicate": DUPLICATE_STAMP,
        "requisites_rows": 15,
        "price_columns": [5, 7],
        "comment_columns": [3, 3],
    },
    VARIANT_1_SHA256: {
        "images": (
            ("3",), ("258822178",), ("705476991",), ("974008633",), ("1242918735",),
        ),
        "duplicate": None,
        "requisites_rows": 13,
        "price_columns": [6, 5],
        "comment_columns": [4, 3],
    },
}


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
        _flag(trpr, "w:cantSplit")
        for cell in row.cells:
            start = cell._tc.grid_offset
            cell.width = sum(widths[start : start + cell._tc.grid_span])
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.widow_control = True


def normalize_turnkey_source(document, source_hash=SOURCE_SHA256):
    """Normalize retained source blocks; reject a changed layout before mutation."""
    profile = SOURCE_PROFILES.get(source_hash)
    if profile is None:
        raise ValueError("Непроверенная версия шаблона под ключ")
    groups = profile["images"]
    duplicate_id = profile["duplicate"]
    anchors = list(document.element.body.iter(qn("wp:anchor")))
    by_id = {a.find(qn("wp:docPr")).get("id"): a for a in anchors}
    signatures = [
        table for table in document.tables
        if _text(table.rows[-1].cells[0]._tc).startswith("Подпись Заказчика")
        and _text(table.rows[-1].cells[-1]._tc).startswith("Подпись Подрядчика")
    ]
    prices = [t for t in document.tables if "наименование" in _text(t._tbl)[:700]]
    headings = [p for p in document.paragraphs if p.text.startswith("4. ПРАВА")]
    expected = {i for group in groups for i in group}
    if duplicate_id:
        expected.add(duplicate_id)
    if (
        len(anchors) != len(expected) or set(by_id) != expected
        or [len(t.rows) for t in signatures] != [1, profile["requisites_rows"], 1, 1, 1]
        or [len(t.rows) for t in prices] != [22, 16] or len(headings) != 1
        or any(len(t.columns) != 2 for t in signatures)
        or [len(t.columns) for t in prices] != profile["price_columns"]
        or any(
            a.find(qn("a:graphic")) is None or a.find(qn("wp:extent")) is None
            for a in anchors
        )
    ):
        raise ValueError("Изменилась структура шаблона под ключ; требуется проверка вёрстки")
    if duplicate_id:
        duplicate, original = by_id[duplicate_id], by_id[groups[1][0]]
        if (
            duplicate.xpath(".//a:blip")[0].get(qn("r:embed")) != original.xpath(".//a:blip")[0].get(qn("r:embed"))
            or dict(duplicate.find(qn("wp:extent")).attrib) != dict(original.find(qn("wp:extent")).attrib)
        ):
            raise ValueError("Изменилась повторная печать в реквизитах")
        # Keep one occurrence of this same stamp in the requisites signature block.
        _detach(duplicate)
    section = document.sections[0]
    width = section.page_width - section.left_margin - section.right_margin
    for table, group in zip(signatures, groups):
        labels = table.rows[-1]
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
        _keep_row(image_row)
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
                    if len(cell.paragraphs) > 1 and not _text(p._p) and not p._p.xpath(".//w:drawing"):
                        cell._tc.remove(p._p)

    # Keep the payment section continuous; its signature block ends the section.
    headings[0]._p.addprevious(signatures[0]._tbl)
    headings[0].paragraph_format.page_break_before = True
    number = signatures[0].rows[-1].cells[-1].paragraphs[-1]
    if number.text.rstrip().endswith("1"):
        replace_matches(number, r"\s+1\s*$", "")
        footer = section.first_page_footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), "PAGE")
        run, text = OxmlElement("w:r"), OxmlElement("w:t")
        text.text = "1"
        run.append(text)
        field.append(run)
        footer._p.append(field)
        if not number.text.strip() and len(number._p.getparent()) > 1:
            number._p.getparent().remove(number._p)

    for p in document.paragraphs:
        p.paragraph_format.widow_control = True
        title = p.text.strip()
        if re.match(r"^\d+\.\s*[А-ЯЁ][А-ЯЁ\s]+$", title) or re.match(r"^\d+\.\d+\..*:$", title):
            p.paragraph_format.keep_with_next = True
        if title.casefold().startswith("приложение"):
            p.paragraph_format.page_break_before = True
            p.paragraph_format.keep_with_next = True
            _remove_spacers(p._p, before=True)
            following = _remove_spacers(p._p, before=False)
            if following is not None and following.tag == qn("w:p"):
                _remove_spacers(following, before=False)

    for table in signatures:
        previous = _remove_spacers(table._tbl, before=True)
        if previous is not None and previous.tag == qn("w:p"):
            Paragraph(previous, document).paragraph_format.keep_with_next = True
        if previous is not None and previous.tag == qn("w:tbl"):
            spacer = OxmlElement("w:p")
            table._tbl.addprevious(spacer)
            p = Paragraph(spacer, document)
            p.paragraph_format.line_spacing = Pt(1)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.keep_with_next = True
    for table, column in zip(prices, profile["comment_columns"]):
        _table_flow(table, width, comment_column=column)
        for row in table.rows[:2 if "Перечень" in _text(table.rows[0]._tr) else 1]:
            _flag(row._tr.get_or_add_trPr(), "w:tblHeader")
        for row in table.rows[-3:]:
            _keep_row(row)
    _remove_spacers(prices[1]._tbl, before=True)
    page = OxmlElement("w:p")
    prices[1]._tbl.addprevious(page)
    paragraph = Paragraph(page, document)
    paragraph.paragraph_format.page_break_before = True
    paragraph.paragraph_format.line_spacing = Pt(1)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.keep_with_next = True
