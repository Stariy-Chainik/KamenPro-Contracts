"""Fill an explicitly prepared Word template and append selected image files."""

from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
import os
import re
import signal
import shutil
import subprocess
import tempfile
import zipfile

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.text.paragraph import Paragraph
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from PIL import Image

from .card_fields import postal_address
from .docx_tools import all_paragraphs, node_text, replace_paragraph  # re-exported for the local contract worker
from .definitions import COMPANY_FIELDS, definition
from .payment_rules import payment_from_fields  # re-export for the local contract worker
from .package_fidelity import preserve_package_parts
from .preparation import ATTACHMENTS_SLOT, prepare_document
from .signature_layout import repair_signature_layout
from .text_slots import replace_matches

SCHEMES = {"70/30": (70, 0, 30), "80/20": (80, 0, 20), "50/20/30": (50, 20, 30), "100": (100, 0, 0)}
METHODS = {
    "online": "Онлайн по персональной ссылке или QR-коду",
    "cash": "Наличными",
    "bank": "По счёту на расчётный счёт",
}
BASE_REQUIRED = ("number", "date", "customer", "phone")
PASSPORT_FIELDS = ("passport", "issued_by", "issued_date", "registration")
REQUIRED = BASE_REQUIRED + PASSPORT_FIELDS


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
    remaining = total
    amounts = []
    for percent in SCHEMES[scheme][:-1]:
        amount = min((total * percent / 100).quantize(Decimal(".01"), rounding=ROUND_HALF_UP), remaining)
        amounts.append(amount)
        remaining -= amount
    return (*amounts, remaining)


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
    entry = definition(data.get("template"))
    if data.get("template_confirmed") is not True:
        raise ValueError("Выберите и подтвердите шаблон")
    if data.get("variant") not in entry["sources"]:
        raise ValueError("Вариант оформления недоступен для выбранного шаблона")
    if (
        data.get("scheme") not in entry["payment_schedules"]
        or data.get("method") not in entry["payment_methods"]
    ):
        raise ValueError("Выберите условия оплаты, предусмотренные шаблоном")
    required = list(BASE_REQUIRED if passport_pending else REQUIRED)
    if entry["customer_type"] == "company":
        required.remove("customer")
        required.extend(COMPANY_FIELDS)
    if entry.get("pickup_power_of_attorney"):
        if data.get("pickup_recipient") not in ("self", "delegate"):
            raise ValueError("Выберите получателя при самовывозе")
        if data["pickup_recipient"] == "delegate":
            required.append("pickup_delegate")
    if entry["customer_type"] == "company":
        for field, length in [
            ("company_ogrn", 13),
            ("company_inn", 10),
            ("company_kpp", 9),
            ("company_bik", 9),
            ("company_account", 20),
            ("company_corr_account", 20),
        ]:
            if not re.fullmatch(r"\d{" + str(length) + "}", str(data.get(field, ""))):
                raise ValueError("Проверьте реквизиты организации")
    if data.get("product") not in ("window", "other"):
        raise ValueError("Укажите наличие подоконников")
    for field in required:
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


def prepare_template(source, target, template_id="preliminary-acrylic"):
    return prepare_document(source, target, template_id)


def format_contract_header(doc):
    section = doc.sections[0]
    width = section.page_width - section.left_margin - section.right_margin
    for paragraph in doc.paragraphs:
        if re.fullmatch(r"\s*г\.\s*Москва\s*\{\{date_display\}\}\s*", paragraph.text, re.I):
            # Keep city/date character styling; a right tab tracks the page margin.
            city_style = next((r._r.rPr for r in paragraph.runs if r.text.strip()), None)
            date_style = next((r._r.rPr for r in reversed(paragraph.runs) if r.text.strip()), None)
            paragraph.clear()
            layout = paragraph.paragraph_format
            layout.alignment = WD_ALIGN_PARAGRAPH.LEFT
            layout.left_indent = layout.right_indent = layout.first_line_indent = Pt(0)
            layout.tab_stops.clear_all()
            layout.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
            for text, style in (("г. Москва", city_style), ("\t{{date_display}}", date_style)):
                run = paragraph.add_run(text)
                if style is not None:
                    run._r.insert(0, deepcopy(style))
            break


def build_docx(template, data, assets, target, *, passport_pending=False):
    data = {**data, **{key: postal_address(data.get(key)) for key in ("company_address", "registration")}}
    validate(data, passport_pending=passport_pending)
    if passport_pending:
        data = {**data, **{name: "____________________" for name in PASSPORT_FIELDS}}
    entry = definition(data["template"])
    doc = Document(template)
    repair_signature_layout(doc, data["template"], data["variant"])
    format_contract_header(doc)
    _drop_object_address(doc)
    if entry.get("pickup_power_of_attorney") and data["pickup_recipient"] == "self":
        _drop_power_of_attorney(doc)
    anchor = _fill_slots(doc, slot_values(data, entry, passport_pending=passport_pending))
    _insert_attachments(doc, anchor, assets)
    doc.save(target)
    preserve_package_parts(template, target)


def _drop_object_address(doc):
    """The object address is not printed; its page break moves to the next paragraph."""
    for paragraph in doc.paragraphs:
        if paragraph.text.strip().casefold() == "адрес объекта: {{address}}":
            following = paragraph._p.getnext()
            if following is not None and following.tag == qn("w:p") and paragraph.paragraph_format.page_break_before:
                Paragraph(following, doc).paragraph_format.page_break_before = True
            paragraph._p.getparent().remove(paragraph._p)
            break


def _drop_power_of_attorney(doc):
    """The customer collects the order in person: no power of attorney up to the next appendix or image."""
    removing = False
    for node in list(doc.element.body):
        text = node_text(node)
        if text == "ДОВЕРЕННОСТЬ":
            removing = True
        elif removing and (
            text.casefold().startswith("приложение")
            or list(node.iter(qn("w:drawing")))
            or list(node.iter(qn("w:pict")))
        ):
            removing = False
        if removing:
            doc.element.body.remove(node)


def _balance_moment(entry, data):
    if entry.get("balance_moments", {}).get(data["variant"]) == "before_shipment":
        return "перед отгрузкой изделий со склада Поставщика"
    if entry["kind"] == "pickup":
        return "в момент приёмки Работ и подписания Акта выполненных работ"
    if data["method"] == "cash":
        return "в момент доставки"
    return "перед доставкой"


def slot_values(data, entry, *, passport_pending=False):
    """Text for every {{slot}} of a prepared template."""
    # The CRM schedule selects the family. The reviewed preliminary sources
    # specify three contractual payments in clauses 3.3.1–3.3.3.
    document_scheme = entry.get("document_payment_schedule", data["scheme"])
    first, second, last = payments(data["amount"], document_scheme)
    percents = SCHEMES[document_scheme]
    values = {k: str(v) for k, v in data.items() if isinstance(v, (str, int))}
    if entry["customer_type"] == "company":
        values["customer"] = data["company_director"]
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
    last_number = "3.3.3." if entry["kind"] == "preliminary" else "3.3.2."
    values["payment_last"] = (
        f"{last_number} Оставшиеся {percents[-1]}% от стоимости Договора, {amount_text(last)}, Заказчик оплачивает {_balance_moment(entry, data)}."
        if last
        else f"{last_number} Доплата не предусмотрена: стоимость Договора оплачена полностью по п. 3.3.1."
    )
    values["payment_bank"] = (
        "3.4.1. При оплате по счёту применяется график и суммы, указанные в п. 3.3 настоящего Договора."
    )
    return values


def _fill_slots(doc, values):
    """Replace every {{slot}}; return the paragraph that marks where attachments go."""
    anchor = None
    for p in list(all_paragraphs(doc)):
        if ATTACHMENTS_SLOT in p.text:
            anchor = p
            continue
        if "{{" in p.text:
            result = re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m[1], m[0]), p.text)
            if "{{" in result:
                raise ValueError("В шаблоне остались незаполненные поля")
            replace_matches(p, r"\{\{(\w+)\}\}", lambda m: values[m[1]])
    if anchor is None:
        raise ValueError("В шаблоне нет места для приложений")
    return anchor


def _insert_attachments(doc, anchor, assets):
    """Image bytes are inserted directly. No OCR, cropping, rotation or text comparison."""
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
        Paragraph(sibling, doc).paragraph_format.page_break_before = True
    anchor._p.getparent().remove(anchor._p)


def convert_pdf(docx, target):
    executable = shutil.which("soffice")
    if not executable:
        raise ValueError("Для PDF требуется LibreOffice (soffice)")
    with tempfile.TemporaryDirectory(prefix="kamenpro-convert-", dir=Path(target).parent) as tmp:
        profile = Path(tmp) / "profile"
        with subprocess.Popen(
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
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env={**os.environ, "TMPDIR": tmp, "XDG_CACHE_HOME": tmp},
        ) as process:
            try:
                status = process.wait(timeout=90)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                raise ValueError("Истекло время формирования PDF") from None
        pdf = Path(tmp) / (Path(docx).stem + ".pdf")
        if status or not pdf.exists():
            raise ValueError("Не удалось сформировать PDF")
        shutil.copyfile(pdf, target)


def build_archive(template, data, assets, *, passport_pending=False, work_dir=None):
    with tempfile.TemporaryDirectory(prefix="kamenpro-contract-", dir=work_dir) as tmp:
        docx, pdf = Path(tmp) / "contract.docx", Path(tmp) / "contract.pdf"
        build_docx(template, data, assets, docx, passport_pending=passport_pending)
        convert_pdf(docx, pdf)
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(docx, "Договор.docx")
            archive.write(pdf, "Договор.pdf")
        return buf.getvalue()
