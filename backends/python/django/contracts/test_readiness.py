from unittest.mock import Mock

from django.test import SimpleTestCase

from .card_fields import postal_address
from .customer import LINK_FIELDS, identity_fields
from .readiness import customer_statuses


class ReadinessTests(SimpleTestCase):
    def test_explicit_customer_and_link_form_are_checked_for_each_refresh(self):
        reader = Mock()
        reader.account.domain = "kamenpro.bitrix24.ru"
        person = {"ID": "10", "NAME": "Имя", "LAST_NAME": "Фамилия", "PHONE": [{"VALUE": "111"}]}
        records = {"crm.contact.list": [person], "crm.requisite.list": []}
        reader.call.side_effect = lambda method, params: records[method]
        customers = [("field", None, ""), ("field", "C_10", ""), ("field", "CO_11", "100")]
        self.assertEqual(customer_statuses(reader, customers), ["not_selected", "partial", "company"])
        person.update(dict(zip(LINK_FIELDS, ["0000 000000", "Тестовый орган 02.01.2020", "Город, д. 5|;|55.123, 37.456"])))
        self.assertEqual(customer_statuses(reader, customers), ["not_selected", "ready", "company"])
        person[LINK_FIELDS[2]] = "55.12345, 37.54321"
        self.assertEqual(customer_statuses(reader, customers)[1], "partial")

    def test_unexpected_records_and_unavailable_reads_do_not_report_missing(self):
        reader = Mock()
        reader.account.domain = "kamenpro.bitrix24.ru"
        reader.call.return_value = [{"ID": "11"}]
        self.assertEqual(customer_statuses(reader, [("field", "C_10", "")]), ["unavailable"])

    def test_contact_form_cannot_supply_another_passports_address(self):
        contact = dict(zip(LINK_FIELDS, ["1111 222222", "Орган 02.01.2020", "Город"]))
        record = {"RQ_IDENT_DOC_SER": "3333", "RQ_IDENT_DOC_NUM": "444444"}
        self.assertFalse(identity_fields("kamenpro.bitrix24.ru", contact, record, [])["registration"])
        self.assertEqual(postal_address("ул. Тестовая, д. 3|;|55.74000, 37.61000"), "ул. Тестовая, д. 3")
