"""Fill an explicitly prepared Word template and append selected image files."""

from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.shared import Inches, Pt
from PIL import Image

SCHEMES = {"70/30": (70, 0, 30), "80/20": (80, 0, 20), "50/20/30": (50, 20, 30), "100": (100, 0, 0)}
METHODS = {
    "online": "Онлайн по персональной ссылке или QR-коду",
    "cash": "Наличными",
    "bank": "По счёту на расчётный счёт",
}
BASE_REQUIRED = ("number", "date", "customer", "phone", "address")
PASSPORT_FIELDS = ("passport", "issued_by", "issued_date", "registration")
REQUIRED = BASE_REQUIRED + PASSPORT_FIELDS


def payment_from_fields(fields):
    """Only dedicated structured fields; never titles, comments or image text."""
    value = fields.get("payment_terms", "").strip()
    for scheme in sorted(SCHEMES, key=len, reverse=True):
        if re.match(re.escape(scheme) + r"(?:\s|%|$)", value):
            return scheme
    return ""


def money(value):
    try:
        amount = Decimal(str(value).replace(" ", "").replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError("Некорректная стоимость") from exc
    if not amount.is_finite() or amount <= 0 or amount > Decimal("999999999.99"):
        raise ValueError("Стоимость должна быть больше нуля и меньше миллиарда")
    rounded = amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    if rounded <= 0:
        raise ValueError("Стоимость после округления должна быть больше нуля")
    return rounded


def payments(amount, scheme):
    if scheme not in SCHEMES:
        raise ValueError("Выберите условия оплаты")
    total = money(amount)
    a, b, _ = SCHEMES[scheme]
    first = (total * a / 100).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    second = (total * b / 100).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    return first, second, total - first - second


def number_words(number):
    ones = ["", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
    teens = [
        "десять",
        "одиннадцать",
        "двенадцать",
        "тринадцать",
        "четырнадцать",
        "пятнадцать",
        "шестнадцать",
        "семнадцать",
        "восемнадцать",
        "девятнадцать",
    ]
    tens = [
        "",
        "",
        "двадцать",
        "тридцать",
        "сорок",
        "пятьдесят",
        "шестьдесят",
        "семьдесят",
        "восемьдесят",
        "девяносто",
    ]
    hundreds = [
        "",
        "сто",
        "двести",
        "триста",
        "четыреста",
        "пятьсот",
        "шестьсот",
        "семьсот",
        "восемьсот",
        "девятьсот",
    ]

    def group(n, female=False):
        result = [hundreds[n // 100]]
        n %= 100
        if 10 <= n < 20:
            result.append(teens[n - 10])
        else:
            result.extend(
                [
                    tens[n // 10],
                    (["", "одна", "две"] + ones[3:])[n % 10] if female else ones[n % 10],
                ]
            )
        return " ".join(x for x in result if x)

    def form(n, forms):
        return (
            forms[2]
            if 11 <= n % 100 <= 14
            else forms[0]
            if n % 10 == 1
            else forms[1]
            if 2 <= n % 10 <= 4
            else forms[2]
        )

    result = []
    for divisor, forms, female in [
        (1000000, ("миллион", "миллиона", "миллионов"), False),
        (1000, ("тысяча", "тысячи", "тысяч"), True),
    ]:
        n, number = divmod(number, divisor)
        if n:
            result.extend([group(n, female), form(n, forms)])
    if number:
        result.append(group(number))
    return " ".join(result) or "ноль"


def amount_text(amount):
    n = money(amount) if Decimal(str(amount)) > 0 else Decimal("0.00")
    return (
        f"{n:,.2f}".replace(",", " ").replace(".", ",")
        + f" ({number_words(int(n))}) рублей {int(n % 1 * 100):02d} копеек"
    )


def validate(data, *, passport_pending=False):
    if data.get("template") != "preliminary-acrylic" or data.get("template_confirmed") is not True:
        raise ValueError("Выберите и подтвердите шаблон")
    if data.get("product") not in ("window", "other"):
        raise ValueError("Укажите наличие подоконников")
    for field in BASE_REQUIRED if passport_pending else REQUIRED:
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise ValueError(f"Заполните поле: {field}")
        if len(data[field]) > 1000:
            raise ValueError("Слишком длинное значение поля")
    for field in ("date",) if passport_pending else ("date", "issued_date"):
        try:
            date.fromisoformat(data[field])
        except ValueError as exc:
            raise ValueError(f"Некорректная дата: {field}") from exc
    if data.get("variant") not in ("1", "2"):
        raise ValueError("Выберите вариант оформления")
    if data.get("method") not in METHODS:
        raise ValueError("Выберите вид оплаты")
    if data.get("attachments_confirmed") is not True:
        raise ValueError("Подтвердите состав и порядок приложений")
    try:
        low, high = int(data["min_days"]), int(data["max_days"])
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("Укажите минимальный и максимальный сроки") from exc
    if str(data["min_days"]) != str(low) or str(data["max_days"]) != str(high):
        raise ValueError("Сроки указываются в целых рабочих днях")
    if not 1 <= low <= high <= 365:
        raise ValueError("Проверьте сроки изготовления")
    payments(data["amount"], data.get("scheme"))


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
    # Includes table cells, nested cells and text boxes, unlike Document.paragraphs.
    from docx.text.paragraph import Paragraph

    for part in [document.part] + [
        r.target_part
        for r in document.part.rels.values()
        if not r.is_external and r.reltype.endswith(("/header", "/footer"))
    ]:
        for node in part.element.xpath(".//w:p"):
            yield Paragraph(node, document)


def prepare_template(source, target):
    """Restricted adapter for the two reviewed preliminary acrylic templates."""
    doc = Document(source)
    body = doc.element.body
    elements = list(body)
    texts = ["".join(x.xpath(".//w:t/text()")).strip() for x in elements]
    start = next(
        i
        for i, s in enumerate(texts)
        if s.startswith("Приложение к Договору. Техническое задание.")
    )
    end = (
        next(
            i
            for i in range(start + 1, len(texts))
            if texts[i] == "Дополнительные условия к Договору"
        )
        - 2
    )
    assert texts[end].startswith("Приложение к Договору")
    # Remove typed specifications and the spacer paragraphs preceding them.
    while start > 0 and not texts[start - 1]:
        start -= 1
    for node in elements[start:end]:
        body.remove(node)
    body.insert(start, OxmlElement("w:p"))
    body[start].append(OxmlElement("w:r"))
    body[start][0].append(OxmlElement("w:t"))
    body[start][0][0].text = "{{ATTACHMENTS}}"
    # The built-in base scheme is replaced by the manager's selected file,
    # and must never leak into orders without windowsills.
    current = list(body)
    current_texts = ["".join(x.xpath(".//w:t/text()")).strip() for x in current]
    heading = next(
        i
        for i, text in enumerate(current_texts)
        if text == "Схема подготовки основания для установки подоконников"
    )
    scheme_start = max(
        i for i in range(heading) if current_texts[i].startswith("Приложение к Договору")
    )
    scheme_end = next(
        i
        for i in range(heading + 1, len(current_texts))
        if current_texts[i].startswith("Приложение к Договору")
    )
    for node in current[scheme_start:scheme_end]:
        body.remove(node)
    paragraphs = list(all_paragraphs(doc))

    def by_prefix(prefix):
        matches = [p for p in paragraphs if p.text.strip().startswith(prefix)]
        if len(matches) != 1:
            raise ValueError(f"Шаблон не соответствует адаптеру: {prefix}")
        return matches[0]

    replace_paragraph(by_prefix("ДОГОВОР ПОДРЯДА №"), "ДОГОВОР ПОДРЯДА № {{number}}")
    replace_paragraph(
        by_prefix("г. Москва"),
        "г. Москва                                                       {{date_display}}",
    )
    p = by_prefix("Гражданин(ка) РФ")
    replace_paragraph(p, re.sub(r"_{3,}", "{{customer}}", p.text, count=1))
    replace_paragraph(
        by_prefix("3.1."),
        "3.1. Общая стоимость Работ составляет: {{total_text}}, НДС не облагается в связи с применением Подрядчиком АУСН.",
    )
    p = by_prefix("2.1.")
    replace_paragraph(
        p,
        re.sub(
            r"от 12 \(двенадцати\), но не позднее 19 \(девятнадцати\)",
            "от {{min_days}}, но не позднее {{max_days}}",
            p.text,
        ),
    )
    for prefix, slot in [
        ("3.3.", "payment_heading"),
        ("3.3.1.", "payment_first"),
        ("3.3.2.", "payment_second"),
        ("3.3.3.", "payment_last"),
        ("3.4.1.", "payment_bank"),
    ]:
        # Exact numbered prefix avoids matching 3.3.1 for 3.3.
        p = next(p for p in paragraphs if re.match(re.escape(prefix) + r"\s", p.text.strip()))
        replace_paragraph(p, "{{" + slot + "}}")
    prefixes = {
        "ФИО:": "customer",
        "Паспорт:": "passport",
        "Дата выдачи:": "issued_date_display",
        "Выдан органом:": "issued_by",
        "Адрес регистрации:": "registration",
        "Эл. почта:": "email",
        "Конт. телефон:": "phone",
        "Доп. конт. телефон:": "extra_phone",
    }
    for p in paragraphs:
        if p.text.strip() in prefixes:
            replace_paragraph(p, p.text.strip() + " {{" + prefixes[p.text.strip()] + "}}")
        if p.text.strip().startswith("Я, ___"):
            text = p.text
            for name in ("customer", "registration", "passport"):
                text = re.sub(r"_{3,}", "{{" + name + "}}", text, count=1)
            replace_paragraph(p, text)
    for p in paragraphs:
        if re.match(r"^\s*_{5,}\s*2026 г\.", p.text):
            replace_paragraph(
                p,
                "{{date_display}}                       __________________ /____________________________/",
            )
    for p in paragraphs:
        if p.text.strip().startswith("Договор Подряда №"):
            replace_paragraph(p, "Договор Подряда № {{number}} от {{date_display}}")
    # Object address is an explicit additional slot below section 13.
    by_prefix("13. РЕКВИЗИТЫ").insert_paragraph_before("Адрес Объекта: {{address}}")
    # Every generated page is visibly a local trial document.
    header = doc.sections[0].header.paragraphs[0]
    header.text = "ПРОБНЫЙ ДОГОВОР — ДЛЯ ПРОВЕРКИ"
    header.runs[0].font.size = Pt(9)
    # Remove orphan image relationships from the deleted typed specification.
    used = {
        value
        for node in doc.element.iter()
        for key, value in node.attrib.items()
        if key.endswith(("}embed", "}id"))
    }
    for rid, rel in list(doc.part.rels.items()):
        if rel.reltype.endswith("/image") and rid not in used:
            doc.part.drop_rel(rid)
    doc.core_properties.author = ""
    doc.core_properties.last_modified_by = ""
    doc.core_properties.comments = ""
    doc.save(target)


def build_docx(template, data, assets, target, *, passport_pending=False):
    validate(data, passport_pending=passport_pending)
    if passport_pending:
        data = {**data, **{name: "____________________" for name in PASSPORT_FIELDS}}
    doc = Document(template)
    first, second, last = payments(data["amount"], data["scheme"])
    percents = SCHEMES[data["scheme"]]
    values = {k: str(v) for k, v in data.items() if isinstance(v, (str, int))}
    values.update(
        date_display=date.fromisoformat(data["date"]).strftime("%d.%m.%Y"),
        issued_date_display="____________________"
        if passport_pending
        else date.fromisoformat(data["issued_date"]).strftime("%d.%m.%Y"),
        total_text=amount_text(money(data["amount"])),
        extra_phone=data.get("extra_phone", ""),
        email=data.get("email", ""),
    )
    values["payment_heading"] = (
        "3.3. Порядок оплаты. Способ оплаты: " + METHODS[data["method"]] + "."
    )
    values["payment_first"] = (
        f"3.3.1. При подписании Договора Заказчик оплачивает {percents[0]}% от стоимости Договора: {amount_text(first)}."
    )
    values["payment_second"] = (
        f"3.3.2. Перед началом работ, после контрольного замера, Заказчик оплачивает {percents[1]}%: {amount_text(second)}."
        if second
        else "3.3.2. Дополнительная предоплата после контрольного замера не предусмотрена."
    )
    moment = "в момент доставки" if data["method"] == "cash" else "перед доставкой"
    values["payment_last"] = (
        f"3.3.3. Оставшиеся {percents[2]}% от стоимости Договора, {amount_text(last)}, Заказчик оплачивает {moment}."
        if last
        else "3.3.3. Доплата при доставке не предусмотрена: стоимость Договора оплачена полностью по п. 3.3.1."
    )
    values["payment_bank"] = (
        "3.4.1. При оплате по счёту применяется график и суммы, указанные в п. 3.3 настоящего Договора."
    )
    for p in list(all_paragraphs(doc)):
        if "{{ATTACHMENTS}}" in p.text:
            anchor = p
            continue
        if "{{" in p.text:
            result = re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m[1], m[0]), p.text)
            if "{{" in result:
                raise ValueError("В шаблоне остались незаполненные поля")
            replace_paragraph(p, result)
    # Image bytes are inserted directly. No OCR, cropping, rotation or text comparison.
    section = doc.sections[0]
    width = section.page_width - section.left_margin - section.right_margin
    height = section.page_height - section.top_margin - section.bottom_margin - Inches(0.25)
    for asset in assets:
        p = anchor.insert_paragraph_before()
        p.paragraph_format.page_break_before = True
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        with Image.open(asset) as im:
            iw, ih = im.size
        scale = min(width / iw, height / ih, 9525)  # no enlargement beyond 96 dpi
        p.add_run().add_picture(str(asset), width=int(iw * scale), height=int(ih * scale))
    # The next retained appendix starts on a new page, after the last image.
    sibling = anchor._p.getnext()
    while sibling is not None and not "".join(sibling.xpath(".//w:t/text()")).strip():
        following = sibling.getnext()
        if sibling.tag.endswith("}p"):
            sibling.getparent().remove(sibling)
        sibling = following
    if sibling is not None and sibling.tag.endswith("}p"):
        from docx.text.paragraph import Paragraph

        Paragraph(sibling, doc).paragraph_format.page_break_before = True
    anchor._p.getparent().remove(anchor._p)
    doc.save(target)


def convert_pdf(docx, target):
    executable = shutil.which("soffice")
    if not executable:
        raise ValueError("Для PDF требуется LibreOffice (soffice)")
    with tempfile.TemporaryDirectory(prefix="kamenpro-convert-") as tmp:
        profile = Path(tmp) / "profile"
        result = subprocess.run(
            [
                executable,
                "-env:UserInstallation=" + profile.as_uri(),
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                tmp,
                str(Path(docx).resolve()),
            ],
            capture_output=True,
            timeout=120,
        )
        pdf = Path(tmp) / (Path(docx).stem + ".pdf")
        if result.returncode or not pdf.exists():
            raise ValueError("Не удалось сформировать PDF")
        shutil.copyfile(pdf, target)


def build_archive(template, data, assets, *, passport_pending=False):
    with tempfile.TemporaryDirectory(prefix="kamenpro-contract-") as tmp:
        docx, pdf = Path(tmp) / "contract.docx", Path(tmp) / "contract.pdf"
        build_docx(template, data, assets, docx, passport_pending=passport_pending)
        convert_pdf(docx, pdf)
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(docx, "Договор.docx")
            archive.write(pdf, "Договор.pdf")
        return buf.getvalue()
