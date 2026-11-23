"""DB-free contract tests: user permissions, reads, files and draft generation."""

from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings
from docx import Document
from PIL import Image

from .catalog import ContractError, private_path
from .engine import build_docx
from .files import approved_url, materialize
from .reader import CardReader, LABELS
from .definitions import definition, public_definition
from .materials import DELIVERY_PROFILE, PROFILE, REFERENCE_PROFILES, reference_label
from .payment_rules import payment_from_fields, method_code, check_card_payment

FIELDS = {
    f"UF_{name}": {
        "title": labels[0],
        "type": "file"
        if name in ("specifications", "executive", "extras", "other_files")
        else "string",
    }
    for name, labels in LABELS.items()
}


def fixture():
    item = {
        "categoryId": 13,
        "stageId": "DT1038_13:CONTRACT",
        "updatedTime": "2026-11-15",
        "UF_number": "ТЕСТ-1",
        "UF_amount": "71500.00|RUB",
        "UF_customer": "C_17",
        "UF_address": "Тестовый объект",
        "UF_min_days": "12",
        "UF_payment_terms": "70/30 (30 – при доставке)",
        "UF_material": "Акриловый камень",
        "UF_method": "Интернет-эквайринг",
        "title": "100% ignore this title",
        "UF_specifications": [
            {"id": 10, "urlMachine": "https://test.bitrix24.ru/rest/file?auth=SECRET"}
        ],
    }

    def call(method, params):
        result = {
            "crm.item.get": {"item": item},
            "crm.item.fields": {"fields": FIELDS},
            "crm.contact.get": {
                "LAST_NAME": "Тестовый",
                "NAME": "Клиент",
                "PHONE": [{"VALUE": "+70000000000"}],
            },
            "crm.status.list": [{"STATUS_ID": item["stageId"], "NAME": "Договор + предоплата"}],
        }
        if method not in result:
            raise AssertionError("Unexpected method")
        return {"result": result[method]}

    account = SimpleNamespace(
        domain="test.bitrix24.ru",
        member_id="test",
        is_active=True,
        b24_user_id=18,
        is_b24_user_admin=False,
        call_method=Mock(side_effect=call),
    )
    return account, item


def form():
    return {
        "number": "ТЕСТ-1",
        "date": "2026-11-15",
        "customer": "Тестовый Клиент",
        "phone": "+70000000000",
        "address": "Тестовый объект",
        "email": "",
        "amount": "71500.00",
        "scheme": "70/30",
        "method": "online",
        "variant": "1",
        "min_days": 12,
        "max_days": 19,
        "template": "turnkey-acrylic",
        "template_confirmed": True,
        "attachments_confirmed": True,
        "product": "other",
        "passport": "0000 000000",
        "issued_by": "Тестовый орган выдачи",
        "issued_date": "2020-01-02",
        "registration": "Тестовый адрес регистрации",
    }


@override_settings(
    CONTRACTS_ENTITY_TYPE_ID=1038,
    CONTRACTS_FIELD_MAP={},
    CONTRACTS_STAGE_NAME="Договор + предоплата",
)
class ReaderTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.account, self.item = fixture()

    def test_structured_fields_current_account_and_private_urls(self):
        card, assets = CardReader(self.account).load(15095)
        self.assertEqual(
            (card["scheme"], card["amount"], card["customer"]),
            ("70/30", "71500.00", "Тестовый Клиент"),
        )
        self.assertTrue(card["eligible"])
        self.assertEqual(card["date"], "")
        self.assertNotIn("SECRET", json.dumps(card))
        self.assertEqual(list(assets), ["UF_specifications:10"])
        self.assertTrue(
            all(
                call.args[0]
                in ("crm.item.get", "crm.item.fields", "crm.contact.get", "crm.status.list")
                for call in self.account.call_method.call_args_list
            )
        )

    def test_write_methods_never_reach_bitrix(self):
        with self.assertRaises(ContractError):
            CardReader(self.account).call("crm.item.update", {})
        self.account.call_method.assert_not_called()

    def test_draft_is_excluded(self):
        self.item["UF_draft"] = [{"id": 999, "urlMachine": "https://test.bitrix24.ru/draft"}]
        card, assets = CardReader(self.account).load(15095)
        self.assertNotIn("UF_draft:999", [asset["id"] for asset in card["attachments"]])
        self.assertEqual(len(assets), 1)

    def list_fixture(self, rows):
        original = self.account.call_method.side_effect
        self.account.call_method.side_effect = lambda method, params: (
            {"result": {"items": rows}} if method == "crm.item.list" else original(method, params)
        )

    def test_list_filters_pipeline_stage_and_does_not_read_contacts_or_files(self):
        self.list_fixture([{**self.item, "id": 15095}])
        result = CardReader(self.account).list_cards(13)
        self.assertEqual(result["items"][0]["id"], 15095)
        self.assertEqual(result["items"][0]["amount"], "71500.00")
        calls = self.account.call_method.call_args_list
        params = next(c.args[1] for c in calls if c.args[0] == "crm.item.list")
        self.assertEqual(params["filter"], {"=categoryId": 13, "=stageId": self.item["stageId"]})
        self.assertEqual(params["entityTypeId"], 1038)
        self.assertIn("UF_customer", params["select"])
        self.assertNotIn("UF_specifications", params["select"])
        self.assertFalse(any(c.args[0] == "crm.contact.get" for c in calls))
        self.assertNotIn("SECRET", json.dumps(result))

    def test_list_refuses_out_of_stage_rows(self):
        self.list_fixture([{**self.item, "id": 3, "stageId": "OTHER"}])
        with self.assertRaises(ContractError):
            CardReader(self.account).list_cards(13)

    def test_list_selects_standard_rest_field_names_from_metadata(self):
        default_fields = {key: value for key, value in FIELDS.items() if key != "UF_number"}
        default_fields["ufNumber"] = {**FIELDS["UF_number"], "upperName": "UF_number"}
        row = {**self.item, "id": 15, "ufNumber": self.item["UF_number"]}
        del row["UF_number"]
        self.list_fixture([row])
        reader = CardReader(self.account)
        with patch.object(reader, "schema", side_effect=lambda original=True: FIELDS if original else default_fields):
            result = reader.list_cards(13)
        self.assertEqual(result["items"][0]["number"], self.item["UF_number"])
        params = next(c.args[1] for c in self.account.call_method.call_args_list if c.args[0] == "crm.item.list")
        self.assertIn("ufNumber", params["select"])
        self.assertNotIn("UF_number", params["select"])
        self.assertNotIn("useOriginalUfNames", params)

    def test_list_keyset_pagination_and_empty_page(self):
        self.list_fixture([{**self.item, "id": i} for i in range(100, 50, -1)])
        self.assertEqual(CardReader(self.account).list_cards(13, 101)["next_before"], 51)
        params = next(c.args[1] for c in self.account.call_method.call_args_list if c.args[0] == "crm.item.list")
        self.assertEqual(params["filter"]["<id"], 101)
        self.list_fixture([])
        self.assertEqual(CardReader(self.account).list_cards(13, 51)["items"], [])

    def test_invalid_list_parameters_never_reach_bitrix(self):
        for category, before in ((-1, None), (True, None), (13, 0), (13, "50")):
            with self.assertRaises(ContractError):
                CardReader(self.account).list_cards(category, before)
        self.account.call_method.assert_not_called()

    def test_sole_linked_contact_is_offered_when_contract_contact_is_empty(self):
        del self.item["UF_customer"]
        self.item["contactId"] = 321
        card, _ = CardReader(self.account).load(15095)
        self.assertEqual(card["customer"], "Тестовый Клиент")
        self.assertEqual(card["default_contact_id"], 321)
        self.assertTrue(
            any(
                call.args[0] == "crm.contact.get"
                for call in self.account.call_method.call_args_list
            )
        )

    def test_ambiguous_fields_are_not_chosen(self):
        fields = {**FIELDS, "UF_other": {"title": "Сумма предоплаты", "type": "string"}}
        self.item["UF_prepayment_amount"] = "123"
        reader = CardReader(self.account)
        with patch.object(reader, "schema", return_value=fields):
            card, _ = reader.load(15095)
        self.assertEqual(card["prepayment_amount"], "")
        self.assertIn("prepayment_amount", card["field_warnings"])

    def test_enumerations_are_resolved_using_field_metadata(self):
        fields = {
            **FIELDS,
            "UF_payment_terms": {
                "title": "Условия оплаты по договору",
                "type": "enumeration",
                "items": [{"ID": "7", "VALUE": "80/20"}],
            },
        }
        self.item["UF_payment_terms"] = "7"
        reader = CardReader(self.account)
        with patch.object(reader, "schema", return_value=fields):
            card, _ = reader.load(15095)
        self.assertEqual(card["scheme"], "80/20")

    def test_reference_ids_without_labels_require_manual_selection(self):
        fields = {
            **FIELDS,
            "UF_payment_terms": {"title": "Условия оплаты по договору", "type": "iblock_element"},
            "UF_material": {"title": "Тип материала в договоре", "type": "iblock_element"},
        }
        self.item["UF_payment_terms"] = 81
        self.item["UF_material"] = ["91"]
        reader = CardReader(self.account)
        with patch.object(reader, "schema", return_value=fields):
            card, _ = reader.load(15095)
        self.assertEqual(
            (card["payment_terms"], card["scheme"], card["material_code"]), ("", "", "")
        )
        self.assertEqual(set(card["lookup_warnings"]), {"payment_terms", "material"})
        self.assertNotIn("81", card["payment_terms"])

    def material_card(self, value, *, field_override=None):
        field = {"title": "Тип материала в договоре", "type": "iblock_element",
                 "settings": {"IBLOCK_ID": 43}, **(field_override or {})}
        fields = {key: val for key, val in FIELDS.items() if key != "UF_material"}
        fields[PROFILE["field"]] = field
        self.item[PROFILE["field"]] = value
        reader = CardReader(self.account)
        with patch.object(reader, "schema", return_value=fields):
            return reader.load(15095)[0]

    def test_verified_material_ids_select_recommendations_without_extra_api_scope(self):
        self.account.domain = PROFILE["domain"]
        for value, label, code in (
            ("5637", "Акриловый камень", "acrylic"),
            ("5639", "Кварцевый агломерат", "quartz"),
            ("11539", "Натуральный камень", "natural"),
        ):
            with self.subTest(value=value):
                card = self.material_card([value])
                self.assertEqual((card["material"], card["material_code"]), (label, code))
                self.assertEqual(card["material_status"], "resolved")
                self.assertNotIn("material", card["lookup_warnings"])
                templates = [public_definition(definition(name), {"1": "test.docx"}, code)
                             for name in ("preliminary-acrylic", "preliminary-quartz")]
                recommended = [t["material"] for t in templates if t["recommended"]]
                self.assertEqual(recommended, [] if code == "natural" else [code])
        self.assertEqual({call.args[0] for call in self.account.call_method.call_args_list},
                         {"crm.item.get", "crm.contact.get", "crm.status.list"})

    def test_unknown_multiple_and_empty_materials_do_not_guess_from_title(self):
        self.account.domain = PROFILE["domain"]
        self.item["title"] = "Акриловый камень"
        for value, status in ((["9999"], "unresolved"), (["5637", "5639"], "multiple"), ([], "empty")):
            with self.subTest(value=value):
                card = self.material_card(value)
                self.assertEqual((card["material"], card["material_code"]), ("", ""))
                self.assertEqual(card["material_status"], status)

    def test_material_dictionary_is_scoped_to_portal_field_and_iblock(self):
        field = {"type": "iblock_element", "settings": {"IBLOCK_ID": 43}}
        good = [PROFILE["domain"], 1038, PROFILE["field"], field, "5637"]
        for index, wrong in ((0, "other.bitrix24.ru"), (1, 1039), (2, "UF_other"),
                             (3, {"type": "iblock_element", "settings": {"IBLOCK_ID": 44}}),
                             (3, {"type": "iblock_element"}), (4, "9999")):
            args = good.copy()
            args[index] = wrong
            with self.subTest(index=index, wrong=wrong):
                self.assertEqual(reference_label(*args), "")
        self.assertEqual(self.material_card(["5637"])["material_code"], "")

    def test_pickup_comes_only_from_the_verified_delivery_field(self):
        self.account.domain = DELIVERY_PROFILE["domain"]
        key = DELIVERY_PROFILE["field"]
        fields = {**FIELDS, key: {"title": "Тип доставки", "type": "iblock_element",
                                  "settings": {"IBLOCK_ID": 89}}}
        self.item.update(title="Самовывоз", UF_address="Самовывоз", UF_delivery_type="Самовывоз")
        reader = CardReader(self.account)
        with override_settings(CONTRACTS_FIELD_MAP={"delivery_type": key}), patch.object(reader, "schema", return_value=fields):
            for value, expected in ((11411, "Самовывоз"), ([11411], "Самовывоз"), ("", ""), (11412, ""), ([11411, 11412], "")):
                with self.subTest(value=value):
                    self.item[key] = value
                    self.assertEqual(reader.load(14551)[0]["delivery_type"], expected)
            self.item[key] = 11411
            fields[key]["items"] = [{"ID": "11411", "VALUE": "Доставка"}]
            self.assertEqual(reader.load(14551)[0]["delivery_type"], "Доставка")
            del fields[key]["items"]
            fields[key]["settings"]["IBLOCK_ID"] = 9999
            self.assertEqual(reader.load(14551)[0]["delivery_type"], "")

    def test_verified_payment_fields_read_both_exact_labels_independently(self):
        self.account.domain = PROFILE["domain"]
        reader = CardReader(self.account)
        keys = {k: REFERENCE_PROFILES[k]["field"] for k in ("payment_terms", "method")}
        fields = {**FIELDS, **{code: {"type": "iblock_element", "title": LABELS[key][0],
                                      "settings": {"IBLOCK_ID": REFERENCE_PROFILES[key]["iblock_id"]}}
                               for key, code in keys.items()}}
        with override_settings(CONTRACTS_FIELD_MAP=keys), patch.object(reader, "schema", return_value=fields):
            self.item.update({keys["payment_terms"]: 11339, keys["method"]: 12841})
            card, _ = reader.load(14551)
            self.assertEqual((card["payment_terms"], card["scheme"]), ("70/30 (30 – при доставке на объект)", "70/30"))
            self.assertEqual((card["payment_method_label"], card["method"]), ("Наличный расчет (в офисе)", "cash"))
            self.assertRaises(ValueError, check_card_payment, card, {"scheme": "100", "method": "cash"})
            self.item[keys["method"]] = 0
            self.assertEqual(reader.load(14551)[0]["method"], "")
            self.item.update({keys["method"]: 12841, keys["payment_terms"]: []})
            card, _ = reader.load(14551)
            self.assertEqual((card["scheme"], card["method"]), ("", "cash"))
            check_card_payment(card, {"scheme": "100", "method": "cash"})
        for label in ("100-0", "100/0/0", "100 / 0"):
            self.assertEqual(payment_from_fields({"payment_terms": label}), "100")
        self.assertEqual(method_code("По ссылке СБП"), "online")
        for label in ("50/20/30", "50/20/20/10 (предварительный договор)", "50/20/20"):
            self.assertEqual(payment_from_fields({"payment_terms": label}), "50/20/30")

    def test_material_metadata_takes_priority_over_verified_dictionary(self):
        self.account.domain = PROFILE["domain"]
        card = self.material_card(["5637"], field_override={"items": [{"ID": "5637", "VALUE": "Кварцевый агломерат"}]})
        self.assertEqual(card["material_code"], "quartz")

    def test_contract_date_uses_the_mapped_sales_field_and_preserves_its_calendar_day(self):
        code = "UF_CRM_7_1742470871329"
        duplicate = "UF_CRM_25_1754665161"
        fields = {**FIELDS, code: {"title": "Дата договора", "type": "date"},
                  duplicate: {"title": "Дата договора", "type": "date"}}
        self.item.update({duplicate: "2026-11-18", "createdTime": "2026-01-01"})
        reader = CardReader(self.account)
        with override_settings(CONTRACTS_FIELD_MAP={"date": code}), patch.object(reader, "schema", return_value=fields):
            for raw, expected in (("2026-11-17T00:00:00+03:00", "2026-11-17"),
                                  ("2026-11-19", "2026-11-19"), (None, ""), ("2026-02-30", "")):
                with self.subTest(raw=raw):
                    self.item[code] = raw
                    self.assertEqual(reader.load(14551)[0]["date"], expected)

    def test_measurement_address_is_independent_of_delivery(self):
        self.item["UF_delivery_type"] = "Самовывоз"
        for source in ("  Самовывоз|;|123", "САМОВЫВОЗ.", "", "Тестовая ул., 5 (самовывоз)|;|123"):
            with self.subTest(source=source):
                self.item["UF_address"] = source
                card, _ = CardReader(self.account).load(14551)
                self.assertNotIn("address", card)
                self.assertEqual(card["delivery_type"], "Самовывоз")

    def test_address_metadata_and_messenger_email_do_not_enter_contract(self):
        self.item["UF_address"] = "Тестовый объект|;|123"
        reader = CardReader(self.account)
        original = self.account.call_method.side_effect

        def call(method, params):
            result = original(method, params)
            if method == "crm.contact.get":
                result["result"]["EMAIL"] = [
                    {"VALUE": "internal@max.wazzup"},
                    {"VALUE": "client@example.org"},
                ]
            return result

        self.account.call_method.side_effect = call
        card, _ = reader.load(15095)
        self.assertNotIn("address", card)
        self.assertEqual(card["email"], "client@example.org")

    def test_explicit_mapping_resolves_duplicate_titles(self):
        fields = {**FIELDS, "UF_wrong": {"title": "Номер договора", "type": "string"}}
        self.item["UF_wrong"] = "DO-NOT-USE"
        reader = CardReader(self.account)
        with (
            override_settings(CONTRACTS_FIELD_MAP={"number": "UF_number"}),
            patch.object(reader, "schema", return_value=fields),
        ):
            card, _ = reader.load(15095)
        self.assertEqual(card["number"], "ТЕСТ-1")
        self.assertNotIn("number", card["field_warnings"])


@override_settings(
    CONTRACTS_ENABLED=True,
    CONTRACTS_SERVER_ASSEMBLY=True,
    CONTRACTS_PORTAL_DOMAIN="test.bitrix24.ru",
    CONTRACTS_ENTITY_TYPE_ID=1038,
    CONTRACTS_FIELD_MAP={},
    CONTRACTS_STAGE_NAME="Договор + предоплата",
)
class ViewsTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.account, self.item = fixture()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        configuration = override_settings(CONTRACTS_DATA_DIR=self.tmp.name, CONTRACTS_WORK_DIR=self.root / "jobs")
        configuration.enable()
        self.addCleanup(configuration.disable)
        document = Document()
        document.add_paragraph("Договор {{number}}")
        document.add_paragraph("Паспорт {{passport}}")
        document.add_paragraph("{{ATTACHMENTS}}")
        document.save(self.root / "template.docx")
        (self.root / "catalog.json").write_text(
            json.dumps(
                {
                    "templates": [
                        {
                            "id": "turnkey-acrylic",
                            "label": "Под ключ · акрил",
                            "material": "acrylic",
                            "variants": {"1": "template.docx", "2": "template.docx"},
                        }
                    ],
                    "schemes": [],
                }
            )
        )
        auth = patch(
            "bitrix_auth.models.Bitrix24Account.get_from_jwt_token", return_value=self.account
        )
        auth.start()
        self.addCleanup(auth.stop)
        self.client = Client(HTTP_AUTHORIZATION="Bearer test-token")
        self.url = "/api/contracts/cards/15095"

    def test_picker_uses_authenticated_employee_and_configured_pipeline(self):
        url = "/api/contracts/cards"
        self.assertEqual(Client().get(url).status_code, 401)
        with patch("contracts.views.SalesStageReader", autospec=True) as reader:
            reader.return_value.list_cards.return_value = {"items": [], "next_before": None}
            response = self.client.get(url, {"before": "55", "category": "99"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Cache-Control"], "no-store")
            reader.assert_called_once_with(self.account)
            reader.return_value.list_cards.assert_called_once_with(13, 55)

    @override_settings(CONTRACTS_PILOT_USER_ID="32")
    def test_only_pilot_employee_can_open_contracts(self):
        for path in ("/api/contracts/cards", self.url, self.url + "/assets/test"):
            self.assertEqual(self.client.get(path).status_code, 403)
        for path in ("/customer", "/generate"):
            self.assertEqual(self.client.post(self.url + path, {}, content_type="application/json").status_code, 403)
        self.account.call_method.assert_not_called()
        self.account.b24_user_id = 32
        self.assertEqual(self.client.get(self.url).status_code, 200)

    @override_settings(CONTRACTS_SERVER_ASSEMBLY=False)
    def test_disabled_assembly_rejects_generation_before_reading_card(self):
        with patch("contracts.views.build_archive") as build:
            response = self.client.post(self.url + "/generate", {}, content_type="application/json")
            self.assertEqual(response.status_code, 403)
            self.account.call_method.assert_not_called()
            build.assert_not_called()

    @override_settings(CONTRACTS_PILOT_USER_ID="")
    def test_team_card_routes_apply_stage_and_employee_access_before_reading_details(self):
        base_call = self.account.call_method.side_effect
        for reason, expected in (("other_pipeline", 409), ("other_stage", 409), ("no_crm_access", 403)):
            def crm(method, params):
                if method == "crm.item.get":
                    if reason == "no_crm_access":
                        return {"error": "ACCESS_DENIED"}
                    return {"result": {"item": {**self.item,
                        "categoryId": 21 if reason == "other_pipeline" else 13,
                        "stageId": "DT1038_13:OTHER" if reason == "other_stage" else self.item["stageId"]}}}
                return base_call(method, params)

            self.account.call_method.side_effect = crm
            with self.subTest(reason=reason):
                self.account.call_method.reset_mock()
                for path in (self.url, self.url + "/assets/UF_specifications:10",
                             self.url + "/assets/scheme-1"):
                    self.assertEqual(self.client.get(path).status_code, expected)
                for path in ("/customer", "/generate"):
                    response = self.client.post(self.url + path, {}, content_type="application/json")
                    self.assertEqual(response.status_code, expected)
                self.assertLessEqual({c.args[0] for c in self.account.call_method.call_args_list},
                                     {"crm.item.get", "crm.status.list"})

    @override_settings(CONTRACTS_PILOT_USER_ID="")
    def test_two_managers_list_their_own_crm_cards(self):
        def manager(user_id, card_id):
            account, item = fixture()
            account.b24_user_id = user_id
            standard_call = account.call_method.side_effect

            def crm(method, params):
                if method == "crm.item.list":
                    return {"result": {"items": [{**item, "id": card_id}]}}
                if method == "crm.item.get" and params["id"] != card_id:
                    return {"error": "ACCESS_DENIED"}
                return standard_call(method, params)

            account.call_method.side_effect = crm
            return account

        accounts = {"manager-a": manager(18, 101), "manager-b": manager(32, 202)}
        with patch("bitrix_auth.models.Bitrix24Account.get_from_jwt_token", side_effect=accounts.__getitem__):
            for token, own, other in (("manager-a", 101, 202), ("manager-b", 202, 101)):
                client = Client(HTTP_AUTHORIZATION="Bearer " + token)
                response = client.get("/api/contracts/cards")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["employee"], accounts[token].b24_user_id)
                self.assertEqual([card["id"] for card in response.json()["items"]], [own])
                self.assertEqual(client.get(f"/api/contracts/cards/{own}").status_code, 200)
                self.assertEqual(client.get(f"/api/contracts/cards/{other}").status_code, 403)

    def test_no_token_or_disabled_module_does_not_read_crm(self):
        self.assertEqual(Client().get(self.url).status_code, 401)
        self.assertEqual(Client().post(self.url + "/customer", "{}", content_type="application/json").status_code, 401)
        with override_settings(CONTRACTS_ENABLED=False):
            self.assertEqual(self.client.get(self.url).status_code, 503)
            self.assertEqual(self.client.post(self.url + "/customer", "{}", content_type="application/json").status_code, 503)
        self.account.call_method.assert_not_called()

    def test_other_portal_is_forbidden(self):
        self.account.domain = "other.bitrix24.ru"
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url + "/customer", "{}", content_type="application/json").status_code, 403)
        self.account.call_method.assert_not_called()

    def test_no_cache_and_only_neutral_catalog_in_response(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertFalse(response.json()["passport_pending"])
        self.assertNotIn("SECRET", response.content.decode())
        self.assertNotIn("variants", response.json()["templates"][0])
        self.assertNotIn("sources", response.json()["templates"][0])

    def test_customer_details_are_contact_bound_and_not_cached(self):
        revision = self.client.get(self.url).json()["revision"]
        response = self.client.post(self.url + "/customer", json.dumps({
            "revision": revision, "contact_id": 17,
        }), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response.json()["contact_id"], 17)
        self.assertEqual(response.json()["passport_status"], "unavailable")
        response = self.client.post(self.url + "/customer", json.dumps({
            "revision": revision, "contact_id": 999,
        }), content_type="application/json")
        self.assertEqual(response.status_code, 403)

    def test_missing_passport_cannot_be_bypassed_by_pending_flag(self):
        data = {**form(), "revision": self.client.get(self.url).json()["revision"],
                "attachment_ids": ["UF_specifications:10"], "passport_pending": True}
        for key in ("passport", "issued_by", "issued_date", "registration"):
            data.pop(key)
        with patch("contracts.views.build_archive") as build:
            response = self.client.post(self.url + "/generate", json.dumps(data), content_type="application/json")
        self.assertEqual(response.status_code, 400)
        build.assert_not_called()

    def test_generation_rejects_other_material_even_if_the_manager_form_supplies_it(self):
        self.item["UF_material"] = "Кварцевый агломерат"
        card = self.client.get(self.url).json()
        self.assertEqual(card["templates"], [])  # This test catalog contains acrylic only.
        data = {**form(), "revision": card["revision"], "material_code": "acrylic",
                "attachment_ids": ["UF_specifications:10"]}
        with patch("contracts.views.build_archive") as build:
            response = self.client.post(self.url + "/generate", data, content_type="application/json")
        self.assertEqual(response.status_code, 400)
        build.assert_not_called()

    def test_stale_customer_requisites_block_document_generation(self):
        data = {**form(), "revision": self.client.get(self.url).json()["revision"],
                "contact_id": 17, "requisite_id": 0, "customer_revision": "stale"}
        with patch("contracts.views.build_archive") as build:
            response = self.client.post(self.url + "/generate", json.dumps(data), content_type="application/json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "customer_changed")
        build.assert_not_called()

    def test_other_file_id_is_rejected_before_download(self):
        with patch("contracts.views.download") as download:
            response = self.client.get(self.url + "/assets/UF_specifications:999")
        self.assertEqual(response.status_code, 404)
        download.assert_not_called()

    def test_stale_card_does_not_generate(self):
        data = {**form(), "revision": "stale"}
        with patch("contracts.views.build_archive") as build:
            response = self.client.post(
                self.url + "/generate", json.dumps(data), content_type="application/json"
            )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "card_changed")
        self.assertEqual(response["Cache-Control"], "no-store")
        build.assert_not_called()

    def test_generation_with_passport_without_executive_and_temporary_cleanup(self):
        data = {
            **form(),
            "revision": self.client.get(self.url).json()["revision"],
            "attachment_ids": ["UF_specifications:10"],
        }
        buffer = BytesIO()
        Image.new("RGB", (20, 40), "white").save(buffer, format="PNG")
        with (
            patch("contracts.views.download", return_value=buffer.getvalue()),
            patch("contracts.views.build_archive", return_value=b"ZIP") as build,
        ):
            response = self.client.post(
                self.url + "/generate", json.dumps(data), content_type="application/json"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        self.assertFalse(build.call_args.kwargs["passport_pending"])
        self.assertFalse(build.call_args.args[2][0].exists())

    def test_failed_or_overlapping_jobs_leave_no_private_files(self):
        from .workspace import assembly_workspace

        data = {**form(), "revision": self.client.get(self.url).json()["revision"],
                "attachment_ids": ["UF_specifications:10"]}
        root = self.root / "jobs"
        orphan = root / "assembly-interrupted"
        orphan.mkdir(parents=True)
        (orphan / "contract.docx").touch()
        with assembly_workspace(root) as active:
            self.assertFalse(orphan.exists())
            response = self.client.post(self.url + "/generate", data, content_type="application/json")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["code"], "assembly_busy")
            self.assertTrue(active.exists())
        buffer = BytesIO()
        Image.new("RGB", (20, 40), "white").save(buffer, format="PNG")
        with patch("contracts.views.download", return_value=buffer.getvalue()), patch(
                "contracts.views.build_archive", side_effect=ValueError("conversion failed")):
            response = self.client.post(self.url + "/generate", data, content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(list(root.iterdir()))

    def test_schemes_follow_approved_template_when_crm_material_is_unresolved(self):
        catalog_path = self.root / "catalog.json"
        catalog = json.loads(catalog_path.read_text())
        buffer = BytesIO()
        Image.new("RGB", (20, 40), "white").save(buffer, format="PNG")
        (self.root / "scheme.png").write_bytes(buffer.getvalue())
        catalog["schemes"] = [
            {"id": "scheme-a", "label": "Акрил", "material": "acrylic", "file": "scheme.png"},
            {"id": "scheme-q", "label": "Кварц", "material": "quartz", "file": "scheme.png"},
        ]
        catalog_path.write_text(json.dumps(catalog))
        self.item["UF_material"] = ""
        card = self.client.get(self.url).json()
        self.assertEqual(len(card["schemes"]), 2)
        data = {
            **form(),
            "revision": card["revision"],
            "product": "window",
            "scheme_id": "scheme-a",
            "attachment_ids": ["UF_specifications:10", "scheme-a"],
        }
        with (
            patch("contracts.views.download", return_value=buffer.getvalue()),
            patch("contracts.views.build_archive", return_value=b"ZIP"),
        ):
            response = self.client.post(
                self.url + "/generate", json.dumps(data), content_type="application/json"
            )
        self.assertEqual(response.status_code, 200)
        data.update(scheme_id="scheme-q", attachment_ids=["scheme-q"])
        with patch("contracts.views.build_archive") as build:
            response = self.client.post(
                self.url + "/generate", json.dumps(data), content_type="application/json"
            )
        self.assertEqual(response.status_code, 400)
        build.assert_not_called()

    def test_explicit_template_approval_is_required(self):
        data = {
            **form(),
            "revision": self.client.get(self.url).json()["revision"],
            "template_confirmed": False,
        }
        self.assertEqual(
            self.client.post(
                self.url + "/generate", json.dumps(data), content_type="application/json"
            ).status_code,
            400,
        )


class FilesAndEngineTests(SimpleTestCase):
    def test_safe_file_hosts_and_private_catalog_paths(self):
        for value in (
            "https://evil.example/file",
            "//evil.example/file",
            "http://test.bitrix24.ru/file",
            "https://user:password@test.bitrix24.ru/file",
        ):
            with self.assertRaises(ContractError):
                approved_url(value, "test.bitrix24.ru")
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ContractError):
                private_path(Path(tmp), "../outside.docx")

    def test_pending_passport_leaves_lines_and_does_not_modify_input(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            document = Document()
            document.add_paragraph(
                "{{customer}} {{passport}} {{issued_by}} {{issued_date_display}}"
            )
            document.add_paragraph("{{ATTACHMENTS}}")
            document.save(root / "template.docx")
            data = form()
            for field in ("passport", "issued_by", "issued_date", "registration"):
                data.pop(field)
            build_docx(
                root / "template.docx", data, [], root / "result.docx", passport_pending=True
            )
            text = "\n".join(p.text for p in Document(root / "result.docx").paragraphs)
            self.assertIn("____________________", text)
            self.assertNotIn("{{", text)
            self.assertNotIn("passport", data)

    def test_identity_fills_both_requisites_and_consent_without_changing_input(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = Document()
            for title in ("Реквизиты", "Согласие"):
                doc.add_paragraph(title + " {{customer}} {{passport}} {{issued_by}} {{issued_date_display}} {{registration}}")
            doc.add_paragraph("{{ATTACHMENTS}}")
            doc.save(root / "template.docx")
            data = form()
            before = dict(data)
            build_docx(root / "template.docx", data, [], root / "result.docx", passport_pending=False)
            text = "\n".join(p.text for p in Document(root / "result.docx").paragraphs)
            for value in (data["passport"], data["issued_by"], "02.01.2020", data["registration"]):
                self.assertEqual(text.count(value), 2)
            self.assertEqual(data, before)

    def test_pdf_pages_keep_order_without_ocr(self):
        import pypdfium2 as pdfium

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with pdfium.PdfDocument.new() as document:
                document.new_page(100, 150).close()
                document.new_page(150, 100).close()
                document.save(root / "input.pdf")
            files = materialize((root / "input.pdf").read_bytes(), root, "test")
            self.assertEqual([Image.open(path).size for path in files], [(200, 300), (300, 200)])
