"""Small Word (OOXML) helpers shared by template preparation, layout repairs and filling."""

from copy import deepcopy

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from .text_slots import replace_matches


def node_text(node):
    """Visible text of any OOXML element, trimmed (plain lxml elements included)."""
    return "".join(n.text or "" for n in node.iter(qn("w:t"))).strip()


def has_drawing(node, *, pictures=False):
    """The element holds an image (DrawingML; with `pictures`, legacy VML too)."""
    tags = (qn("w:drawing"), qn("w:pict")) if pictures else (qn("w:drawing"),)
    return any(True for _ in node.iter(*tags))


def is_blank_paragraph(node, *, pictures=False):
    """A paragraph with no text and no image: source spacing used for pagination."""
    return node.tag == qn("w:p") and not node_text(node) and not has_drawing(node, pictures=pictures)


def set_flag(properties, name):
    """Turn on an empty OOXML switch such as w:cantSplit."""
    if properties.find(qn(name)) is None:
        properties.append(OxmlElement(name))


def is_spacer(element):
    return (
        element is not None
        and element.tag == qn("w:p")
        and not node_text(element)
        and not element.xpath(
            ".//w:drawing | .//w:pict | .//w:fldSimple | .//w:instrText | .//w:sectPr"
        )
    )


def remove_spacers(element, *, before):
    """Drop blank paragraphs next to `element`; return the first neighbour that stays."""
    neighbour = element.getprevious() if before else element.getnext()
    while is_spacer(neighbour):
        following = neighbour.getprevious() if before else neighbour.getnext()
        neighbour.getparent().remove(neighbour)
        neighbour = following
    return neighbour


def keep_row(row):
    for cell in row.cells:
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.keep_with_next = True


def replace_paragraph(paragraph, text):
    """Preserve paragraph and first run formatting of the original slot."""
    props = (
        deepcopy(paragraph.runs[0]._r.rPr)
        if paragraph.runs and paragraph.runs[0]._r.rPr is not None
        else None
    )
    paragraph.clear()
    run = paragraph.add_run(text)
    if props is not None:
        run._r.insert(0, props)


def all_paragraphs(document):
    """Every paragraph, including table cells, nested cells, text boxes, headers and footers."""
    for part in [document.part] + [
        r.target_part
        for r in document.part.rels.values()
        if not r.is_external and r.reltype.endswith(("/header", "/footer"))
    ]:
        for node in part.element.iter(qn("w:p")):
            yield Paragraph(node, document)


def page_number_to_footer(number, section):
    """A hand-typed page number «1» at the end of `number` becomes a PAGE field in the
    first-page footer. Returns False when the paragraph has no such number."""
    if not number.text.rstrip().endswith("1"):
        return False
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
    return True
