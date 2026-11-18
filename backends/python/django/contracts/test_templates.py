"""Synthetic source fixtures verify family rules without committing customer contracts."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from django.test import SimpleTestCase
from docx import Document
from PIL import Image

from .definitions import DEFINITIONS, definition, public_definition, template_choices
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
        if entry["id"] == "pickup-quartz":
            document.add_paragraph("3.4.1. Аванс 100%: ______ рублей в течение 1 дня.")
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
    if entry["id"] == "pickup-quartz":
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Заказчик:"
        for text in [
            "",
            "Старый клиент",
            "Паспорт: старый",
            *["Старые реквизиты"] * 10,
        ]:
            table.cell(0, 0).add_paragraph(text)
    else:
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
    if entry.get("pickup_power_of_attorney"):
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
        "scheme": entry["payment_schedules"][0],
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
    def test_pickup_preselection_requires_available_material_and_delivery_match(self):
        entries = [{"id": prefix + material, "variants": {"1": "example.docx"}}
                   for prefix in ("turnkey-", "pickup-") for material in ("acrylic", "quartz")]
        for material in ("acrylic", "quartz"):
            result = template_choices(entries, material, "Самовывоз")
            self.assertEqual(result["suggested_template"], "pickup-" + material)
            self.assertEqual([t["id"] for t in result["templates"] if t["recommended"]], ["pickup-" + material])
            self.assertEqual(result["templates"][0]["id"], result["suggested_template"])
            self.assertEqual({t["id"] for t in result["templates"]}, {"turnkey-" + material, "pickup-" + material})
        for delivery in ("", "Доставка", "Доставка или самовывоз"):
            result = template_choices(entries, "quartz", delivery)
            self.assertEqual(result["suggested_template"], "")
            self.assertEqual([t["id"] for t in result["templates"] if t["recommended"]], ["turnkey-quartz", "pickup-quartz"])
        entries[-1]["variants"] = {}
        for material in ("", "quartz", "natural"):
            result = template_choices(entries, material, "Самовывоз")
            self.assertEqual(result["suggested_template"], "")
            self.assertFalse(any(t["recommended"] for t in result["templates"]))

    def test_payment_terms_filter_templates_before_material_and_pickup(self):
        entries = [{"id": d["id"], "variants": d["sources"]} for d in DEFINITIONS]
        for scheme, expected in [("100", "company-quartz"), ("50/20/20/10", "preliminary-quartz"),
                                 ("70/30", "pickup-quartz")]:
            choices = template_choices(entries, "quartz", "Самовывоз", scheme)
            self.assertEqual(choices["suggested_template"], expected)
            self.assertEqual([item["id"] for item in choices["templates"] if item["recommended"]], [expected])
            self.assertTrue(all(scheme in item["payment_schedules"] and item["material"] == "quartz"
                                for item in choices["templates"]))
            if scheme != "50/20/20/10":
                self.assertFalse(any(t["kind"] == "preliminary" for t in choices["templates"]))
        for tpl, scheme in [("preliminary-acrylic", "70/30"), ("pickup-quartz", "100"),
                            ("company-quartz", "50/20/20/10")]:
            with self.assertRaises(ValueError):
                validate({**family_form(tpl), "scheme": scheme}, passport_pending=True)

    def test_missing_material_keeps_manual_selection_and_missing_match_has_no_fallback(self):
        entries = [{"id": "pickup-acrylic", "variants": {"1": "available.docx"}}]
        self.assertEqual(template_choices(entries, "quartz", "Самовывоз", "70/30")["templates"], [])
        manual = template_choices(entries, "", "Самовывоз", "70/30")
        self.assertEqual([item["id"] for item in manual["templates"]], ["pickup-acrylic"])
        self.assertEqual(manual["suggested_template"], "")

    def test_only_reviewed_families_and_source_variants_are_registered(self):
        self.assertEqual(len(DEFINITIONS), 8)
        self.assertEqual(sum(len(entry["sources"]) for entry in DEFINITIONS), 15)
        self.assertEqual(list(definition("pickup-quartz")["sources"]), ["1", "2"])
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
        for identifier in (
            "turnkey-acrylic",
            "turnkey-quartz",
            "pickup-acrylic",
            "pickup-quartz",
        ):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                validate(
                    {**family_form(identifier), "scheme": "50/20/30"},
                    passport_pending=True,
                )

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
                        prepared,
                        family_form(entry["id"]),
                        [],
                        result,
                        passport_pending=True,
                    )
                    document = Document(result)
                    text = "\n".join(p.text for p in document.paragraphs)
                    self.assertNotIn("{{", text)
                    if entry["kind"] == "preliminary":
                        self.assertIn("Оставшиеся 30%", text)
                        self.assertIn("оплачивает 50%", text)
                        self.assertIn("оплачивает 20%", text)
                    all_text = (
                        text
                        + "\n"
                        + "\n".join(
                            c.text for t in document.tables for row in t.rows for c in row.cells
                        )
                    )
                    self.assertNotIn("Старые реквизиты", all_text)
                    self.assertNotIn("Старый клиент", all_text)
                    self.assertNotIn("Старый клиент", text)
                    self.assertNotIn("Старая схема", text)
                    self.assertNotIn("ТЕХНИЧЕСКОЕ ЗАДАНИЕ", text)
                    self.assertNotIn("_________ рублей 00 копеек в течение 1 дня.", text)
                    self.assertIn(
                        "ПРОБНЫЙ ДОГОВОР",
                        document.sections[0].first_page_header.paragraphs[0].text,
                    )
                    self.assertIn(
                        "Договор Подряда № ТЕСТ-1 от",
                        document.sections[0].header.paragraphs[0].text,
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

    def test_quartz_pickup_balance_follows_variant_and_cannot_be_overridden(self):
        entry = definition("pickup-quartz")
        public = public_definition(entry, ["1", "2"])
        self.assertEqual(public["balance_moments"], {"1": "acceptance", "2": "before_shipment"})
        self.assertFalse(public["pickup_power_of_attorney"])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_document(root / "source.docx", entry)
            prepare_document(root / "source.docx", root / "prepared.docx", entry["id"])
            for variant, expected, absent in [
                ("1", "в момент приёмки Работ", "перед отгрузкой"),
                (
                    "2",
                    "перед отгрузкой изделий со склада Поставщика",
                    "в момент приёмки",
                ),
            ]:
                for schedule in ("70/30", "80/20"):
                    for method in ("cash", "bank"):
                        with self.subTest(variant=variant, schedule=schedule, method=method):
                            data = {
                                **family_form(entry["id"]),
                                "variant": variant,
                                "scheme": schedule,
                                "method": method,
                                "pickup_recipient": "",
                                "pickup_delegate": "",
                                "balance_moment": "forged",
                            }
                            build_docx(
                                root / "prepared.docx",
                                data,
                                [],
                                root / "result.docx",
                                passport_pending=True,
                            )
                            document = Document(root / "result.docx")
                            text = "\n".join(p.text for p in document.paragraphs)
                            payment = next(
                                p.text for p in document.paragraphs if p.text.startswith("3.3.2.")
                            )
                            self.assertNotIn(absent, payment)
                            self.assertNotIn("ДОВЕРЕННОСТЬ", text)
                            self.assertNotIn("forged", text)
                            self.assertIn("применяется график и суммы, указанные в п. 3.3", text)
                            self.assertNotIn("Аванс 100%:", text)
                            self.assertIn(expected, payment)
                            self.assertIn("30%" if schedule == "70/30" else "20%", payment)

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
                root / "prepared.docx",
                data,
                [],
                root / "result.docx",
                passport_pending=True,
            )
            text = "\n".join(p.text for p in Document(root / "result.docx").paragraphs)
            self.assertNotIn("ДОВЕРЕННОСТЬ", text)
            self.assertIn("СОГЛАСИЕ", text)
            self.assertIn("приёмки Работ", text)
            self.assertEqual(len(Document(root / "result.docx").inline_shapes), 1)
