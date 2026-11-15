"""Synthetic source fixtures verify family rules without committing customer contracts."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from django.test import SimpleTestCase
from docx import Document
from PIL import Image

from .definitions import DEFINITIONS, definition
from .engine import build_docx, validate
from .preparation import prepare_available, prepare_document
from .tests import form


def source_document(path, entry):
    document = Document()
    for text in [
        "ДОГОВОР ПОДРЯДА № ______",
        "г. Москва 2026 г.",
        "Общество с ограниченной ответственностью ______, ОГРН ______, в лице Генерального директора ______, действующего на основании Устава, и Тестовый подрядчик."
        if entry["customer_type"] == "company"
        else "Гражданин(ка) РФ ______, именуемый Заказчик, и Тестовый подрядчик.",
        "2.1. Работы от 12 (двенадцати), но не позднее 19 (девятнадцати) рабочих дней.",
        "3.1. Общая стоимость Работ составляет: ______ рублей 00 копеек, НДС не облагается.",
    ]:
        document.add_paragraph(text)
    if entry["customer_type"] == "company":
        document.add_paragraph("3.3. Предоплата 100%: ______ рублей 00 копеек, в течение 1 дня.")
    elif entry["kind"] == "pickup":
        document.add_paragraph("Оплата производится в следующем порядке:")
        document.add_paragraph("3.3.1. Предоплату ______ рублей вносит Заказчик.")
        document.add_paragraph("3.3.2. Остаток ______ рублей при приёмке.")
    else:
        document.add_paragraph("3.3. Оплата:")
        if entry["kind"] == "turnkey":
            first = document.add_paragraph("Предоплату ______ рублей вносит Заказчик.")
            first._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 1
        else:
            document.add_paragraph("3.3.1. Предоплату ______ рублей вносит Заказчик.")
        document.add_paragraph("3.3.2. Доплату ______ рублей вносит Заказчик.")
        if entry["kind"] == "preliminary":
            document.add_paragraph("3.3.3. Остаток ______ рублей.")
        document.add_paragraph("3.4.1. Предоплата 100% по счёту: ______ рублей.")
        document.add_paragraph("_________ рублей 00 копеек в течение 1 дня.")
        document.add_paragraph("3.4.2. Днём оплаты считается поступление средств.")
    document.add_paragraph("13. РЕКВИЗИТЫ И ПОДПИСИ СТОРОН")
    table = document.add_table(rows=15, cols=2)
    table.cell(0, 0).text = "Заказчик:"
    table.cell(1, 0).text = "Паспорт:"
    for i, row in enumerate(table.rows):
        row.cells[1].text = f"Тестовый подрядчик — строка {i}"
    if entry["kind"] == "pickup":
        document.add_paragraph("ТЕХНИЧЕСКОЕ ЗАДАНИЕ")
    for text in [
        "Приложение к Договору. Техническое задание. Стр. 1/2",
        "Старый клиент",
        "Приложение к Договору",
        "Схема подготовки основания для установки подоконников",
        "Старая схема",
        "Приложение к Договору",
        "Дополнительные условия к Договору",
        "Перечень дополнительных услуг",
        "Инструкция по уходу",
    ]:
        document.add_paragraph(text)
    if entry["kind"] == "pickup":
        for text in [
            "ДОВЕРЕННОСТЬ",
            "Я, (ФИО полностью)",
            "ПОРУЧАЮ: ______",
            "Принять изготовленные по Договору № от 2025 г. изделия.",
        ]:
            document.add_paragraph(text)
        map_path = path.parent / "transport-map.png"
        Image.new("RGB", (20, 20), "white").save(map_path)
        document.add_picture(str(map_path))
    document.add_paragraph("Приложение к Договору")
    document.add_paragraph("СОГЛАСИЕ")
    document.add_paragraph("Я, ______, адрес ______, паспорт ______.")
    document.sections[0].different_first_page_header_footer = True
    document.sections[0].header.paragraphs[0].text = "Договор подряда № от ______ 2026 г."
    document.save(path)


def family_form(identifier):
    entry = definition(identifier)
    values = {
        **form(),
        "template": identifier,
        "pickup_recipient": "delegate",
        "pickup_delegate": "Тестовый Получатель",
    }
    if entry["customer_type"] == "company":
        values.update(
            scheme="100",
            method="bank",
            company_name="ООО Тест",
            company_ogrn="0" * 13,
            company_inn="0" * 10,
            company_kpp="0" * 9,
            company_address="Тестовый адрес",
            company_director="Тестов Тест Тестович",
            company_director_genitive="Тестова Теста Тестовича",
            company_bank="Тестовый банк",
            company_account="0" * 20,
            company_bik="0" * 9,
            company_corr_account="0" * 20,
        )
    elif entry["kind"] == "pickup":
        values["method"] = "cash"
    return values


class TemplateFamiliesTests(SimpleTestCase):
    def test_only_reviewed_families_and_source_variants_are_registered(self):
        self.assertEqual(len(DEFINITIONS), 7)
        self.assertEqual(sum(len(entry["sources"]) for entry in DEFINITIONS), 13)
        self.assertNotIn("pickup-quartz", [entry["id"] for entry in DEFINITIONS])
        self.assertEqual(list(definition("company-acrylic")["sources"]), ["1"])

    def test_company_policy_and_missing_variant_cannot_be_overridden(self):
        data = family_form("company-acrylic")
        validate(data, passport_pending=True)
        for patch in [
            {"variant": "2"},
            {"scheme": "70/30"},
            {"method": "cash"},
            {"company_name": "", "customer_type": "individual"},
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate({**data, **patch}, passport_pending=True)

    def test_two_stage_templates_do_not_accept_three_stage_schedule(self):
        for identifier in ("turnkey-acrylic", "turnkey-quartz", "pickup-acrylic"):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                validate({**family_form(identifier), "scheme": "50/20/30"}, passport_pending=True)

    def test_unknown_source_is_never_published_as_a_template(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_document(root / "unreviewed.docx", definition("preliminary-acrylic"))
            with self.assertRaises(ValueError):
                prepare_available(root, root / "private")
            self.assertFalse((root / "private/catalog.json").exists())

    def test_family_adapters_keep_vendor_cells_styles_and_retained_appendices(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for entry in DEFINITIONS:
                with self.subTest(template=entry["id"]):
                    original, prepared, result = [
                        root / name for name in ("source.docx", "prepared.docx", "result.docx")
                    ]
                    source_document(original, entry)
                    prepare_document(original, prepared, entry["id"])
                    build_docx(
                        prepared, family_form(entry["id"]), [], result, passport_pending=True
                    )
                    document = Document(result)
                    text = "\n".join(p.text for p in document.paragraphs)
                    self.assertNotIn("{{", text)
                    self.assertNotIn("Старый клиент", text)
                    self.assertNotIn("Старая схема", text)
                    self.assertNotIn("ТЕХНИЧЕСКОЕ ЗАДАНИЕ", text)
                    self.assertNotIn("_________ рублей 00 копеек в течение 1 дня.", text)
                    self.assertIn(
                        "ПРОБНЫЙ ДОГОВОР", document.sections[0].first_page_header.paragraphs[0].text
                    )
                    self.assertIn(
                        "Договор Подряда № ТЕСТ-1 от", document.sections[0].header.paragraphs[0].text
                    )
                    if entry["kind"] == "turnkey" and entry["customer_type"] == "individual":
                        payment = next(
                            p for p in document.paragraphs if p.text.startswith("3.3.1.")
                        )
                        self.assertEqual(payment._p.pPr.numPr.numId.val, 0)
                    for retained in (
                        "Дополнительные условия",
                        "Перечень дополнительных услуг",
                        "Инструкция по уходу",
                        "СОГЛАСИЕ",
                    ):
                        self.assertIn(retained, text)
                    self.assertEqual(
                        [r.cells[1].text for r in document.tables[0].rows],
                        [r.cells[1].text for r in Document(original).tables[0].rows],
                    )
                    with ZipFile(original) as a, ZipFile(result) as b:
                        self.assertEqual(a.read("word/styles.xml"), b.read("word/styles.xml"))
                        self.assertEqual(a.read("word/settings.xml"), b.read("word/settings.xml"))

    def test_pickup_without_delegate_omits_power_of_attorney_but_keeps_consent(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_document(root / "source.docx", definition("pickup-acrylic"))
            prepare_document(root / "source.docx", root / "prepared.docx", "pickup-acrylic")
            data = {
                **family_form("pickup-acrylic"),
                "pickup_recipient": "self",
                "pickup_delegate": "",
            }
            build_docx(
                root / "prepared.docx", data, [], root / "result.docx", passport_pending=True
            )
            text = "\n".join(p.text for p in Document(root / "result.docx").paragraphs)
            self.assertNotIn("ДОВЕРЕННОСТЬ", text)
            self.assertIn("СОГЛАСИЕ", text)
            self.assertIn("приёмки Работ", text)
            self.assertEqual(len(Document(root / "result.docx").inline_shapes), 1)
