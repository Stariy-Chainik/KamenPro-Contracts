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

from .definitions import DEFINITIONS, definition
from .package_fidelity import preserve_package_parts
from .text_slots import replace_matches, replace_range


def node_text(node):
    return "".join(n.text or "" for n in node.iter(qn("w:t"))).strip()


def prepare_document(source, target, template_id):
    from .engine import all_paragraphs, replace_paragraph
    from .turnkey_layout import SOURCE_PROFILES, normalize_turnkey_source
    from .preliminary_layout import (
        SOURCE_SHA256 as PRELIMINARY_SHA256,
        normalize_preliminary_source,
    )
    from .remaining_layout import PROFILES, normalize_remaining_source

    entry = definition(template_id)
    source_hash = hashlib.sha256(Path(source).read_bytes()).hexdigest()
    doc = Document(source)
    body = doc.element.body
    elements = list(body)
    texts = [node_text(node) for node in elements]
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
    # All selected files go immediately after the contract, before retained appendices.
    first_appendix = next(
        node for node in body if node_text(node).casefold().startswith("приложение")
    )
    previous = first_appendix.getprevious()
    while (
        previous is not None
        and previous.tag == qn("w:p")
        and not node_text(previous)
        and not list(previous.iter(qn("w:drawing")))
    ):
        following = previous.getprevious()
        body.remove(previous)
        previous = following
    anchor = OxmlElement("w:p")
    run, text = OxmlElement("w:r"), OxmlElement("w:t")
    text.text = "{{ATTACHMENTS}}"
    run.append(text)
    anchor.append(run)
    first_appendix.addprevious(anchor)
    if template_id == "turnkey-acrylic":
        if source_hash in SOURCE_PROFILES:
            normalize_turnkey_source(doc, source_hash)
    elif (
        template_id == "preliminary-acrylic"
        and source_hash == PRELIMINARY_SHA256
    ):
        normalize_preliminary_source(doc)
    elif source_hash in PROFILES:
        normalize_remaining_source(doc, template_id, source_hash)
    paragraphs = list(all_paragraphs(doc))

    def one(prefix):
        found = [p for p in paragraphs if p.text.strip().startswith(prefix)]
        if len(found) != 1:
            raise ValueError(f"Неоднозначная структура шаблона: {prefix}")
        return found[0]

    title = one("ДОГОВОР ПОДРЯДА №")
    replace_range(title, title.text.index("№") + 1, len(title.text), " {{number}}")
    date_paragraph = one("г. Москва")
    date_start = re.match(r"г\. Москва\s*", date_paragraph.text).end()
    replace_range(date_paragraph, date_start, len(date_paragraph.text), "{{date_display}}")
    if entry["customer_type"] == "company":
        intro = one("Общество с ограниченной ответственностью")
        replace_matches(
            intro, r"^Общество с ограниченной ответственностью\s+_+", "{{company_name}}", count=1
        )
        for slot in ("company_ogrn", "company_director_genitive"):
            count = replace_matches(intro, r"_{3,}", "{{" + slot + "}}", count=1)
            if count != 1:
                raise ValueError("Не найдены реквизиты юрлица в преамбуле")
    else:
        intro = one("Гражданин(ка) РФ")
        customer = re.search(r"Гражданин\(ка\) РФ\s*(.*?)(?=,\s*именуемый)", intro.text)
        replace_range(intro, customer.start(1), customer.end(1), "{{customer}}")
    price = one("3.1.")
    amount_start = re.search(r"составляет:\s*", price.text).end()
    tax = re.search(r",?\s*НДС", price.text)
    amount_end = tax.start() if tax else len(price.text.rstrip(".\n "))
    replace_range(price, amount_start, amount_end, "{{total_text}}")
    deadline = one("2.1.")
    days = re.search(
        r"от\s+(12\s*\([^)]*\)),?\s*но не позднее\s+(19\s*\([^)]*\))", deadline.text
    )
    if days is None:
        raise ValueError("Сроки исходника требуют отдельного адаптера")
    replace_range(deadline, days.start(2), days.end(2), "{{max_days}}")
    replace_range(deadline, days.start(1), days.end(1), "{{min_days}}")
    if entry["customer_type"] == "company":
        payment = one("3.3.")
        replace_matches(payment, r"_{3,}\s*рублей 00 копеек", "{{total_text}}", count=1)
    elif entry["kind"] == "pickup":
        heading = one("Оплата производится в следующем порядке:")
        heading._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 0
        replace_paragraph(heading, "{{payment_heading}}")
        replace_paragraph(one("3.3.1."), "{{payment_first}}")
        replace_paragraph(one("3.3.2."), "{{payment_last}}")
        if any(p.text.strip().startswith("3.4.1.") for p in paragraphs):
            # One quartz source also has the separate 100% bank-payment clause.
            # Keep it consistent with the schedule explicitly selected in the form.
            replace_paragraph(one("3.4.1."), "{{payment_bank}}")
    else:
        heading = next(p for p in paragraphs if re.match(r"^3\.3\.\s", p.text.strip()))
        replace_paragraph(heading, "{{payment_heading}}")
        first = next(
            p for p in paragraphs if re.match(r"^(?:3\.3\.1\.\s*)?Предоплату", p.text.strip())
        )
        # This slot is an automatic numbered list in the source turnkey contracts.
        # The generated text includes its number explicitly, so disable that list here.
        first._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 0
        replace_paragraph(first, "{{payment_first}}")
        if entry["kind"] == "preliminary":
            replace_paragraph(one("3.3.2."), "{{payment_second}}")
            replace_paragraph(one("3.3.3."), "{{payment_last}}")
        else:
            replace_paragraph(one("3.3.2."), "{{payment_last}}")
        bank = one("3.4.1.")
        replace_paragraph(bank, "{{payment_bank}}")
        # One reviewed source splits the amount across a manual page-signature line.
        following = bank._p.getnext()
        while following is not None and not node_text(following).startswith("3.4.2."):
            next_node = following.getnext()
            if re.match(r"^_+\s*рублей 00 копеек", node_text(following)):
                body.remove(following)
            following = next_node
    # Replace customer cells only. Contractor cells and their requisites stay intact.
    table = next(
        t
        for t in doc.tables
        if t.cell(0, 0).paragraphs[0].text.strip() == "Заказчик:"
        and "Паспорт:" in " ".join(c.text for row in t.rows for c in row.cells)
    )
    if entry["customer_type"] == "company":
        customer_lines = [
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
    else:
        customer_lines = [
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
    if len(table.rows) == 1:
        # Quartz pickup keeps all customer details in one multiline cell.
        # Replace every old value, including filled client data and extra phone lines.
        cell = table.cell(0, 0)
        if len(cell.paragraphs) < len(customer_lines):
            raise ValueError("Недостаточно строк для реквизитов заказчика")
        for i, paragraph in enumerate(cell.paragraphs):
            replace_paragraph(paragraph, customer_lines[i] if i < len(customer_lines) else "")
    elif len(table.rows) < len(customer_lines) + 1:
        raise ValueError("Недостаточно строк для реквизитов заказчика")
    for i, row in enumerate(table.rows if len(table.rows) > 1 else []):
        cell = row.cells[0]
        value = (
            customer_lines[i]
            if i < len(customer_lines)
            else "Подпись Заказчика: ________________________"
            if i == len(table.rows) - 1 and entry["kind"] != "pickup"
            else ""
        )
        replace_paragraph(cell.paragraphs[0], value)
        for paragraph in cell.paragraphs[1:]:
            paragraph._p.getparent().remove(paragraph._p)
    if entry["kind"] == "pickup":
        # Source spacing can push the signature alone onto a page after filled requisites.
        following = table._tbl.getnext()
        while (
            following is not None
            and following.tag == qn("w:p")
            and not node_text(following)
            and not list(following.iter(qn("w:drawing")))
        ):
            previous = following
            following = following.getnext()
            body.remove(previous)
    address = one("13. РЕКВИЗИТЫ").insert_paragraph_before("Адрес Объекта: {{address}}")
    # Filled requisites and the source signature must fit together, without a split row.
    address.paragraph_format.page_break_before = True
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
    if entry.get("pickup_power_of_attorney"):
        power = next(i for i, p in enumerate(doc.paragraphs) if p.text.strip() == "ДОВЕРЕННОСТЬ")
        power_paragraphs = doc.paragraphs[power:]
        for p in power_paragraphs:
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
    # Do not leave an appendix label at the foot of the preceding page.
    from docx.text.paragraph import Paragraph

    if template_id == "pickup-quartz":
        # These sources use blank paragraphs for pagination. After removing the old
        # specification, keep care and consent as complete, separately started sections.
        for paragraph in doc.paragraphs:
            title = paragraph.text.strip()
            if title == "СОГЛАСИЕ" or title.startswith("Инструкция по эксплуатации и уходу"):
                previous = paragraph._p.getprevious()
                while previous is not None and previous.tag == qn("w:p") and not node_text(previous):
                    if list(previous.iter(qn("w:drawing"))) or list(previous.iter(qn("w:pict"))):
                        break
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
            header.text = "ПРОБНЫЙ ДОГОВОР — ДЛЯ ПРОВЕРКИ"
            header.runs[0].font.size = Pt(9)
    # Filled text must flow around the original floating signatures/stamps.
    # Preserve their pixels and size; the source wrapNone lets text run underneath.
    for node in body:
        if node is address._p:
            break
        for anchor in node.iter(qn("wp:anchor")):
            wrap = anchor.find(qn("wp:wrapNone"))
            if wrap is not None:
                anchor.replace(wrap, OxmlElement("wp:wrapTopAndBottom"))
                anchor.set("behindDoc", "0")
    used = {
        value
        for node in doc.element.iter()
        for key, value in node.attrib.items()
        if key.endswith(("}embed", "}id"))
    }
    for rid, relationship in list(doc.part.rels.items()):
        if relationship.reltype.endswith("/image") and rid not in used:
            doc.part.drop_rel(rid)
    doc.core_properties.author = ""
    doc.core_properties.last_modified_by = ""
    doc.core_properties.comments = ""
    doc.save(target)
    preserve_package_parts(source, target)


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
