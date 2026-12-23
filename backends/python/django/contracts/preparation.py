"""Prepare exact reviewed sources; keep legal text outside explicit variable slots."""

import hashlib
import json
from pathlib import Path
import re
import shutil

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

from .definitions import DEFINITIONS, definition
from .docx_tools import all_paragraphs, is_blank_paragraph, node_text, replace_paragraph
from .package_fidelity import preserve_package_parts
from .source_layouts import normalize_reviewed_source
from .text_slots import replace_matches, replace_range

ATTACHMENTS_SLOT = "{{ATTACHMENTS}}"
TRIAL_HEADER = "ПРОБНЫЙ ДОГОВОР — ДЛЯ ПРОВЕРКИ"
COMPANY_CUSTOMER_LINES = [
    "Заказчик:",
    "{{company_name}}",
    "ОГРН: {{company_ogrn}}",
    "ИНН: {{company_inn}}",
    "КПП: {{company_kpp}}",
    "Адрес: {{company_address}}",
    "Генеральный директор: {{company_director}}",
    "Банк: {{company_bank}}",
    "Р/с: {{company_account}}",
    "БИК: {{company_bik}}",
    "К/с: {{company_corr_account}}",
    "Телефон: {{phone}}",
    "Эл. почта: {{email}}",
]
PERSON_CUSTOMER_LINES = [
    "Заказчик:",
    "ФИО: {{customer}}",
    "Паспорт: {{passport}}",
    "Дата выдачи: {{issued_date_display}}",
    "Выдан органом: {{issued_by}}",
    "Адрес регистрации: {{registration}}",
    "Эл. почта: {{email}}",
    "Конт. телефон: {{phone}}",
    "Доп. конт. телефон: {{extra_phone}}",
]


def prepare_document(source, target, template_id):
    """Turn one reviewed source contract into a template with {{slots}}."""
    entry = definition(template_id)
    source_hash = hashlib.sha256(Path(source).read_bytes()).hexdigest()
    doc = Document(source)
    body = doc.element.body
    _remove_replaced_appendices(body, entry)
    _insert_attachments_anchor(body)
    normalize_reviewed_source(doc, template_id, source_hash)
    # One list for the whole preparation: later steps remove nodes but look slots up here.
    paragraphs = list(all_paragraphs(doc))
    _mark_preamble_slots(paragraphs, entry)
    _mark_payment_slots(body, paragraphs, entry)
    _mark_customer_requisites(doc, body, entry)
    requisites_heading = _single(paragraphs, "13. РЕКВИЗИТЫ")
    # Filled requisites and the source signature must fit together, without a split row.
    requisites_heading.paragraph_format.page_break_before = True
    _mark_repeated_slots(doc)
    if entry.get("pickup_power_of_attorney"):
        _mark_power_of_attorney(doc)
    if template_id == "pickup-quartz":
        _paginate_quartz_pickup(doc, body)
    _keep_appendix_titles_with_content(doc, body)
    _add_trial_header(doc)
    _wrap_text_around_floating_images(body, requisites_heading)
    _drop_unused_images(doc)
    doc.core_properties.author = ""
    doc.core_properties.last_modified_by = ""
    doc.core_properties.comments = ""
    doc.save(target)
    preserve_package_parts(source, target)


def _single(paragraphs, prefix):
    found = [p for p in paragraphs if p.text.strip().startswith(prefix)]
    if len(found) != 1:
        raise ValueError(f"Неоднозначная структура шаблона: {prefix}")
    return found[0]


def _appendix_kinds(texts):
    """(index, kind) of every appendix title: the typed specification and the scheme are replaced."""
    markers = []
    for i, text in enumerate(texts):
        if not text.casefold().startswith("приложение"):
            continue
        following = next((t for t in texts[i + 1 :] if t), "")
        if re.search(r"техническое\s+задание", text, re.I):
            kind = "specification"
        elif (
            re.match(r"Приложение\s*№", text, re.I)
            and markers
            and markers[-1][1] == "specification"
        ):
            kind = "specification"
        elif following.startswith("Схема подготовки основания"):
            kind = "scheme"
        else:
            kind = "retained"
        markers.append((i, kind))
    return markers


def _remove_replaced_appendices(body, entry):
    """The specification and scheme come from the card's files, not from the source."""
    elements = list(body)
    texts = [node_text(node) for node in elements]
    markers = _appendix_kinds(texts)
    if not any(kind == "specification" for _, kind in markers):
        raise ValueError("В исходнике не найден блок ТЗ")
    for position, (start, kind) in enumerate(markers):
        if kind not in ("specification", "scheme"):
            continue
        if entry["kind"] == "pickup" and kind == "specification":
            while start > 0 and (
                not texts[start - 1] or texts[start - 1].casefold() == "техническое задание"
            ):
                start -= 1
        end = markers[position + 1][0] if position + 1 < len(markers) else len(elements) - 1
        for node in elements[start:end]:
            if node.getparent() is body:
                body.remove(node)


def _insert_attachments_anchor(body):
    """All selected files go immediately after the contract, before retained appendices."""
    first_appendix = next(
        node for node in body if node_text(node).casefold().startswith("приложение")
    )
    previous = first_appendix.getprevious()
    while previous is not None and is_blank_paragraph(previous):
        following = previous.getprevious()
        body.remove(previous)
        previous = following
    anchor = OxmlElement("w:p")
    run, text = OxmlElement("w:r"), OxmlElement("w:t")
    text.text = ATTACHMENTS_SLOT
    run.append(text)
    anchor.append(run)
    first_appendix.addprevious(anchor)


def _mark_preamble_slots(paragraphs, entry):
    """Number, date, customer in the preamble, price and production terms."""
    title = _single(paragraphs, "ДОГОВОР ПОДРЯДА №")
    replace_range(title, title.text.index("№") + 1, len(title.text), " {{number}}")
    date_paragraph = _single(paragraphs, "г. Москва")
    date_start = re.match(r"г\. Москва\s*", date_paragraph.text).end()
    replace_range(date_paragraph, date_start, len(date_paragraph.text), "{{date_display}}")
    if entry["customer_type"] == "company":
        intro = _single(paragraphs, "Общество с ограниченной ответственностью")
        replace_matches(
            intro, r"^Общество с ограниченной ответственностью\s+_+", "{{company_name}}", count=1
        )
        for slot in ("company_ogrn", "company_director_genitive"):
            count = replace_matches(intro, r"_{3,}", "{{" + slot + "}}", count=1)
            if count != 1:
                raise ValueError("Не найдены реквизиты юрлица в преамбуле")
    else:
        intro = _single(paragraphs, "Гражданин(ка) РФ")
        customer = re.search(r"Гражданин\(ка\) РФ\s*(.*?)(?=,\s*именуемый)", intro.text)
        replace_range(intro, customer.start(1), customer.end(1), "{{customer}}")
    price = _single(paragraphs, "3.1.")
    amount_start = re.search(r"составляет:\s*", price.text).end()
    tax = re.search(r",?\s*НДС", price.text)
    amount_end = tax.start() if tax else len(price.text.rstrip(".\n "))
    replace_range(price, amount_start, amount_end, "{{total_text}}")
    deadline = _single(paragraphs, "2.1.")
    days = re.search(
        r"от\s+(12\s*\([^)]*\)),?\s*но не позднее\s+(19\s*\([^)]*\))", deadline.text
    )
    if days is None:
        raise ValueError("Сроки исходника требуют отдельного адаптера")
    replace_range(deadline, days.start(2), days.end(2), "{{max_days}}")
    replace_range(deadline, days.start(1), days.end(1), "{{min_days}}")


def _disable_numbering(paragraph):
    # The generated text includes its clause number explicitly.
    paragraph._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 0


def _mark_payment_slots(body, paragraphs, entry):
    """Clause 3.3: the schedule is written from the form, each family has its own source shape."""
    if entry["customer_type"] == "company":
        payment = _single(paragraphs, "3.3.")
        replace_matches(payment, r"_{3,}\s*рублей 00 копеек", "{{total_text}}", count=1)
    elif entry["kind"] == "pickup":
        heading = _single(paragraphs, "Оплата производится в следующем порядке:")
        _disable_numbering(heading)
        replace_paragraph(heading, "{{payment_heading}}")
        replace_paragraph(_single(paragraphs, "3.3.1."), "{{payment_first}}")
        replace_paragraph(_single(paragraphs, "3.3.2."), "{{payment_last}}")
        if any(p.text.strip().startswith("3.4.1.") for p in paragraphs):
            # One quartz source also has the separate 100% bank-payment clause.
            # Keep it consistent with the schedule explicitly selected in the form.
            replace_paragraph(_single(paragraphs, "3.4.1."), "{{payment_bank}}")
    else:
        heading = next(p for p in paragraphs if re.match(r"^3\.3\.\s", p.text.strip()))
        replace_paragraph(heading, "{{payment_heading}}")
        first = next(
            p for p in paragraphs if re.match(r"^(?:3\.3\.1\.\s*)?Предоплату", p.text.strip())
        )
        # This slot is an automatic numbered list in the source turnkey contracts.
        _disable_numbering(first)
        replace_paragraph(first, "{{payment_first}}")
        if entry["kind"] == "preliminary":
            replace_paragraph(_single(paragraphs, "3.3.2."), "{{payment_second}}")
            replace_paragraph(_single(paragraphs, "3.3.3."), "{{payment_last}}")
        else:
            replace_paragraph(_single(paragraphs, "3.3.2."), "{{payment_last}}")
        bank = _single(paragraphs, "3.4.1.")
        replace_paragraph(bank, "{{payment_bank}}")
        # One reviewed source splits the amount across a manual page-signature line.
        following = bank._p.getnext()
        while following is not None and not node_text(following).startswith("3.4.2."):
            next_node = following.getnext()
            if re.match(r"^_+\s*рублей 00 копеек", node_text(following)):
                body.remove(following)
            following = next_node


def _mark_customer_requisites(doc, body, entry):
    """Replace customer cells only. Contractor cells and their requisites stay intact."""
    table = next(
        t
        for t in doc.tables
        if t.cell(0, 0).paragraphs[0].text.strip() == "Заказчик:"
        and "Паспорт:" in " ".join(c.text for row in t.rows for c in row.cells)
    )
    lines = COMPANY_CUSTOMER_LINES if entry["customer_type"] == "company" else PERSON_CUSTOMER_LINES
    if len(table.rows) == 1:
        # Quartz pickup keeps all customer details in one multiline cell.
        # Replace every old value, including filled client data and extra phone lines.
        cell = table.cell(0, 0)
        if len(cell.paragraphs) < len(lines):
            raise ValueError("Недостаточно строк для реквизитов заказчика")
        for i, paragraph in enumerate(cell.paragraphs):
            replace_paragraph(paragraph, lines[i] if i < len(lines) else "")
    else:
        if len(table.rows) < len(lines) + 1:
            raise ValueError("Недостаточно строк для реквизитов заказчика")
        for i, row in enumerate(table.rows):
            cell = row.cells[0]
            if i < len(lines):
                value = lines[i]
            elif i == len(table.rows) - 1 and entry["kind"] != "pickup":
                value = "Подпись Заказчика: ________________________"
            else:
                value = ""
            replace_paragraph(cell.paragraphs[0], value)
            for paragraph in cell.paragraphs[1:]:
                paragraph._p.getparent().remove(paragraph._p)
    if entry["kind"] == "pickup":
        # Source spacing can push the signature alone onto a page after filled requisites.
        following = table._tbl.getnext()
        while following is not None and is_blank_paragraph(following):
            previous = following
            following = following.getnext()
            body.remove(previous)


def _mark_repeated_slots(doc):
    """The customer's statement, page headers with the contract number and signature dates."""
    for p in list(all_paragraphs(doc)):
        if re.match(r"Я,\s*_", p.text.strip()):
            for slot in ("customer", "registration", "passport"):
                replace_matches(p, r"_{3,}", "{{" + slot + "}}", count=1)
        elif (
            p._p.getroottree().getroot().tag in (qn("w:hdr"), qn("w:ftr"))
            and p.text.strip().casefold().startswith("договор подряда №")
        ):
            replace_paragraph(p, "Договор Подряда № {{number}} от {{date_display}}")
        elif re.match(r"^\s*_{5,}\s*20\d\d\s*г\.", p.text):
            replace_paragraph(
                p,
                "{{date_display}}                       __________________ /____________________________/",
            )


def _mark_power_of_attorney(doc):
    power = next(i for i, p in enumerate(doc.paragraphs) if p.text.strip() == "ДОВЕРЕННОСТЬ")
    for p in doc.paragraphs[power:]:
        t = p.text.strip()
        if t.startswith("Приложение"):
            break
        if t == "Я, (ФИО полностью)":
            replace_paragraph(p, "Я, {{customer}}")
        elif t.startswith("ПОРУЧАЮ:"):
            replace_paragraph(p, "ПОРУЧАЮ: {{pickup_delegate}}")
        elif re.match(r"«_+».*20\d\d\s*г", t):
            replace_paragraph(p, "«____» ________________ ______ г.")
        elif "изготовленные по Договору №" in t:
            replace_paragraph(
                p,
                re.sub(
                    r"по Договору №.*?изделия",
                    "по Договору № {{number}} от {{date_display}} изделия",
                    p.text,
                ),
            )


def _paginate_quartz_pickup(doc, body):
    """These sources use blank paragraphs for pagination. After removing the old
    specification, keep care and consent as complete, separately started sections."""
    for paragraph in doc.paragraphs:
        title = paragraph.text.strip()
        if title == "СОГЛАСИЕ" or title.startswith("Инструкция по эксплуатации и уходу"):
            previous = paragraph._p.getprevious()
            while previous is not None and is_blank_paragraph(previous, pictures=True):
                sibling = previous.getprevious()
                body.remove(previous)
                previous = sibling
            paragraph.paragraph_format.page_break_before = True
            paragraph.paragraph_format.keep_with_next = True
        elif re.match(r"^\d+\.\s*[А-ЯЁ][А-ЯЁ\s]+$", title) or re.match(r"^\d+\.\d+\..*:$", title):
            paragraph.paragraph_format.keep_with_next = True
    for retained_table in doc.tables:
        for row in retained_table.rows:
            for cell in row.cells:
                if not any(p.text.startswith("Подпись Заказчика, ознакомлен:") for p in cell.paragraphs):
                    continue
                for paragraph in cell.paragraphs[:-1]:
                    if not paragraph.text.strip() and not list(paragraph._p.iter(qn("w:drawing"))):
                        cell._tc.remove(paragraph._p)


def _keep_appendix_titles_with_content(doc, body):
    """Do not leave an appendix label at the foot of the preceding page."""
    for node in body:
        if node.tag != qn("w:p") or not node_text(node).casefold().startswith("приложение"):
            continue
        Paragraph(node, doc).paragraph_format.keep_with_next = True
        following = node.getnext()
        while following is not None and following.tag == qn("w:p"):
            Paragraph(following, doc).paragraph_format.keep_with_next = True
            if node_text(following):
                break
            following = following.getnext()


def _add_trial_header(doc):
    for section in doc.sections:
        headers = [section.header]
        if section.different_first_page_header_footer:
            headers.append(section.first_page_header)
        if doc.settings.odd_and_even_pages_header_footer:
            headers.append(section.even_page_header)
        for header_part in headers:
            header = header_part.paragraphs[0]
            if header.text.strip():
                header = header_part.add_paragraph()
            header.text = TRIAL_HEADER
            header.runs[0].font.size = Pt(9)


def _wrap_text_around_floating_images(body, requisites_heading):
    """Filled text must flow around the original floating signatures/stamps.
    Preserve their pixels and size; the source wrapNone lets text run underneath."""
    for node in body:
        if node is requisites_heading._p:
            break
        for anchor in node.iter(qn("wp:anchor")):
            wrap = anchor.find(qn("wp:wrapNone"))
            if wrap is not None:
                anchor.replace(wrap, OxmlElement("wp:wrapTopAndBottom"))
                anchor.set("behindDoc", "0")


def _drop_unused_images(doc):
    used = {
        value
        for node in doc.element.iter()
        for key, value in node.attrib.items()
        if key.endswith(("}embed", "}id"))
    }
    for rid, relationship in list(doc.part.rels.items()):
        if relationship.reltype.endswith("/image") and rid not in used:
            doc.part.drop_rel(rid)


def prepare_available(source_dir, private_dir):
    """Fail closed on changed sources; never select a version by a vague file name."""
    sources = {
        hashlib.sha256(path.read_bytes()).hexdigest(): path
        for path in Path(source_dir).glob("*.docx")
    }
    destination = Path(private_dir)
    folder = destination / "templates"
    folder.mkdir(parents=True, exist_ok=True)
    entries, manifest = [], []
    for entry in DEFINITIONS:
        variants = {}
        for variant, expected_hash in entry["sources"].items():
            source = sources.get(expected_hash)
            if source is None:
                continue
            target = folder / f"{entry['id']}-v{variant}.docx"
            prepare_document(source, target, entry["id"])
            variants[variant] = str(target.relative_to(destination))
            manifest.append(
                {
                    "template": entry["id"],
                    "variant": variant,
                    "source": source.name,
                    "sha256": expected_hash,
                }
            )
        if variants:
            entries.append({"id": entry["id"], "variants": variants})
    if not entries:
        raise ValueError("Проверенные версии шаблонов не найдены")
    schemes = destination / "schemes"
    schemes.mkdir(exist_ok=True)
    for source in Path(source_dir).glob("*.jpg"):
        shutil.copyfile(source, schemes / source.name)
    catalog = {
        "templates": entries,
        "schemes": [
            {
                "id": f"scheme-{i}",
                "label": path.name,
                "material": "acrylic" if "Акрил" in path.name else "quartz",
                "file": str(path.relative_to(destination)),
            }
            for i, path in enumerate(sorted(schemes.glob("*.jpg")))
        ],
    }
    (destination / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2))
    (destination / "templates.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest
