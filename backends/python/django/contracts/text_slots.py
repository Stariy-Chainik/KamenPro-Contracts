"""Replace text spans without rebuilding Word runs or touching adjacent layout."""

import re

from docx.oxml import OxmlElement
from docx.oxml.ns import qn


def _spans(paragraph):
    result, offset = [], 0
    # Only rendered run content, not tab-stop definitions or nested text boxes.
    # This mirrors python-docx paragraph.text, including hyperlink runs.
    for node in paragraph._p.xpath("./w:r/* | ./w:hyperlink/w:r/*"):
        if node.tag == qn("w:t"):
            text = node.text or ""
        elif node.tag == qn("w:tab"):
            text = "\t"
        elif node.tag == qn("w:cr") or (
            node.tag == qn("w:br") and node.get(qn("w:type"), "textWrapping") == "textWrapping"
        ):
            text = "\n"
        else:
            continue
        result.append((node, text, offset, offset + len(text)))
        offset += len(text)
    if "".join(text for _, text, _, _ in result) != paragraph.text:
        raise ValueError("Структура поля Word требует отдельного адаптера")
    return result


def _write_text(node, text):
    if node.tag == qn("w:t") and not any(char in text for char in "\t\n\r"):
        node.text = text
        node.set(qn("xml:space"), "preserve")
        return
    for chunk in re.split(r"([\t\n])", text.replace("\r", "\n")):
        if not chunk:
            continue
        new = OxmlElement("w:tab" if chunk == "\t" else "w:br" if chunk == "\n" else "w:t")
        if new.tag == qn("w:t"):
            new.text = chunk
            new.set(qn("xml:space"), "preserve")
        node.addprevious(new)
    node.getparent().remove(node)


def replace_range(paragraph, start, end, value):
    """Use the slot's first character style; keep all runs and non-text children."""
    if not 0 <= start <= end <= len(paragraph.text):
        raise ValueError("Некорректная граница поля Word")
    spans = _spans(paragraph)
    if start == end:
        candidate = next((item for item in spans if item[2] <= start < item[3]), None)
        candidate = candidate or next((item for item in reversed(spans) if item[3] == start), None)
        if candidate is None:
            paragraph.add_run(value)
        else:
            node, text, left, _ = candidate
            _write_text(node, text[: start - left] + value + text[start - left :])
        return
    selected = [item for item in spans if item[2] < end and item[3] > start]
    for index, (node, text, left, right) in enumerate(selected):
        prefix = text[: max(0, start - left)]
        suffix = text[max(0, end - left) :] if end < right else ""
        _write_text(node, prefix + (value if index == 0 else "") + suffix)


def replace_matches(paragraph, pattern, replacement, *, count=0, flags=0):
    """Apply matches backwards so offsets and untouched formatting remain stable."""
    matches = list(re.finditer(pattern, paragraph.text, flags))
    if count:
        matches = matches[:count]
    for match in reversed(matches):
        value = replacement(match) if callable(replacement) else match.expand(replacement)
        replace_range(paragraph, match.start(), match.end(), value)
    return len(matches)
