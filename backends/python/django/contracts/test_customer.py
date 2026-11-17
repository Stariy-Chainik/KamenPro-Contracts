"""Identity workflow uses fictional data and enforces contact/requisite ownership."""

from copy import deepcopy
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from . import customer
from .catalog import ContractError
from .reader import CardReader
from .tests import fixture


@override_settings(CONTRACTS_ENTITY_TYPE_ID=1038, CONTRACTS_FIELD_MAP={}, CONTRACTS_STAGE_NAME="Договор + предоплата")
class CustomerTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.account, self.item = fixture()
        self.item["contactIds"] = [17, 18]
        self.record = {"ID": "23", "ENTITY_TYPE_ID": "3", "ENTITY_ID": "17", "NAME": "Тестовые реквизиты",
                       "RQ_IDENT_DOC": "Паспорт РФ", "RQ_IDENT_DOC_SER": "0000", "RQ_IDENT_DOC_NUM": "000000",
                       "RQ_IDENT_DOC_DATE": "02.01.2020", "RQ_IDENT_DOC_ISSUED_BY": "Тестовый орган"}
        self.records = [self.record]
        self.addresses = [{"ENTITY_TYPE_ID": "8", "ENTITY_ID": "23", "TYPE_ID": "4",
                           "COUNTRY": "Россия", "CITY": "Тестовый город", "ADDRESS_1": "Тестовый адрес"}]
        original = self.account.call_method.side_effect
        def call(method, params):
            if method == "crm.requisite.list": return {"result": self.records}
            if method == "crm.address.list": return {"result": self.addresses}
            return original(method, params)
        self.account.call_method.side_effect = call
        self.reader = CardReader(self.account)

    def load(self, contact=17, requisite=0):
        return customer.load(self.reader, 15095, contact, requisite)

    def test_multiple_contacts_require_choice_and_do_not_fetch_passports_on_card_load(self):
        self.item["UF_customer"] = None
        card, _ = self.reader.load(15095)
        self.assertIsNone(card["default_contact_id"])
        self.assertEqual(card["customer"], "")
        self.assertEqual([c["id"] for c in card["contacts"]], [17, 18])
        self.assertFalse(any(c.args[0] == "crm.requisite.list" for c in self.account.call_method.call_args_list))

    def test_explicit_contract_customer_precedes_other_linked_contacts(self):
        card, _ = self.reader.load(15095)
        self.assertEqual(card["default_contact_id"], 17)

    def test_inaccessible_contact_is_not_replaced_by_another_customer(self):
        original_card, _ = self.reader.load(15095)
        original = self.account.call_method.side_effect
        def call(method, params):
            if method == "crm.contact.get" and params["id"] == 17:
                raise RuntimeError("SECRET")
            return original(method, params)
        self.account.call_method.side_effect = call
        card, _ = self.reader.load(15095)
        self.assertIsNone(card["default_contact_id"])
        self.assertEqual(card["customer"], "")
        self.assertEqual([c["id"] for c in card["contacts"]], [18])
        self.assertTrue(card["contacts_incomplete"])
        self.assertNotIn("SECRET", str(card))
        self.assertEqual(original_card["revision"], card["revision"])

    def test_contact_link_order_does_not_change_card_revision(self):
        first, _ = self.reader.load(15095)
        self.item["contactIds"].reverse()
        second, _ = CardReader(self.account).load(15095)
        self.assertEqual(first["revision"], second["revision"])

    def test_passport_fields_and_registration_are_read_from_selected_requisite(self):
        data = self.load()
        self.assertEqual(data["passport"], "0000 000000")
        self.assertEqual(data["issued_date"], "2020-01-02")
        self.assertEqual(data["registration"], "Россия, Тестовый город, Тестовый адрес")
        self.assertEqual(data["passport_status"], "complete")
        self.assertNotEqual(data["registration"], self.item["UF_address"])
        calls = self.account.call_method.call_args_list
        self.assertEqual(next(c.args[1] for c in calls if c.args[0] == "crm.requisite.list")["filter"], {"ENTITY_TYPE_ID": 3, "ENTITY_ID": 17})
        self.assertEqual(next(c.args[1] for c in calls if c.args[0] == "crm.address.list")["filter"]["TYPE_ID"], 4)

    def test_foreign_contact_is_rejected_before_reading_contact_or_passport(self):
        with self.assertRaises(ContractError): self.load(999)
        self.assertFalse(any(c.args[0] in ("crm.contact.get", "crm.requisite.list") for c in self.account.call_method.call_args_list))

    def test_foreign_requisite_or_address_is_rejected(self):
        self.record["ENTITY_ID"] = "18"
        with self.assertRaises(ContractError): self.load()
        self.record["ENTITY_ID"] = "17"
        self.addresses[0]["ENTITY_ID"] = "999"
        with self.assertRaises(ContractError): self.load()

    def test_missing_passport_returns_contact_and_empty_manual_fields(self):
        self.records.clear()
        result = self.load()
        self.assertEqual(result["passport_status"], "missing")
        self.assertTrue(result["customer"])
        self.assertTrue(all(not result[k] for k in customer.PASSPORT_FIELDS))

    def test_multiple_requisites_are_not_chosen_automatically(self):
        self.records.append({**self.record, "ID": "24", "NAME": "Вторые тестовые реквизиты"})
        result = self.load()
        self.assertEqual(result["passport_status"], "choose_requisite")
        self.assertEqual(result["passport"], "")
        self.assertEqual(self.load(requisite=23)["requisite_id"], 23)
        with self.assertRaises(ContractError): self.load(requisite=999)

    def test_unavailable_requisites_fall_back_to_manual_without_error_payload(self):
        original = self.account.call_method.side_effect
        def call(method, params):
            if method == 'crm.requisite.list': raise RuntimeError('SECRET_TOKEN')
            return original(method, params)
        self.account.call_method.side_effect = call
        result = self.load()
        self.assertEqual(result["passport_status"], "unavailable")
        self.assertNotIn('SECRET', str(result))

    def test_another_document_is_not_inserted_as_passport(self):
        self.record["RQ_IDENT_DOC"] = "Водительское удостоверение"
        result = self.load()
        self.assertEqual(result["passport_status"], "other_document")
        self.assertEqual(result["passport"], "")

    def test_invalid_date_and_ambiguous_registration_require_manual_completion(self):
        self.record["RQ_IDENT_DOC_DATE"] = "32.13.2020"
        self.addresses.append(deepcopy(self.addresses[0]))
        result = self.load()
        self.assertEqual(result["issued_date"], "")
        self.assertEqual(result["registration"], "")
        self.assertEqual(result["passport_status"], "incomplete")

    def test_changed_identity_is_rejected_before_document_generation(self):
        result = self.load()
        supplied = {"contact_id": 17, "requisite_id": 23, "customer_revision": result["customer_revision"]}
        customer.check_selection(self.reader, 15095, supplied)
        self.record["RQ_IDENT_DOC_NUM"] = "111111"
        with self.assertRaises(ContractError) as err: customer.check_selection(self.reader, 15095, supplied)
        self.assertEqual(err.exception.code, "customer_changed")

    def test_manual_customer_requires_no_requisite_reads(self):
        customer.check_selection(self.reader, 15095, {"contact_id": 0, "requisite_id": 0})
        self.account.call_method.assert_not_called()
