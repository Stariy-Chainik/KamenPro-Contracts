"""Explicit read-only REST allowlist. Never use the installing admin's account."""

import hashlib
import json
import re

from django.conf import settings
from django.core.cache import cache

from .card_fields import iso_date
from .catalog import ContractError
from .payment_rules import display_terms, method_code, payment_from_fields
from .materials import REFERENCE_PROFILES, material_code, reference_label
from .customer import context as customer_context, contact_ids
from .readiness import customer_statuses

READ_METHODS = frozenset({"crm.item.get", "crm.item.list", "crm.item.fields", "crm.status.list", "crm.contact.get", "crm.contact.list", "crm.requisite.list", "crm.address.list"})
LABELS = {
    "number": ("Номер договора",),
    "date": ("Дата договора",),
    "amount": ("Стоимость договора",),
    "customer": ("Клиент по договору",),
    "min_days": ("Количество дней на изготовление по договору (минимальное)",),
    "payment_terms": ("Условия оплаты по договору",),
    "prepayment_amount": ("Сумма предоплаты",),
    "method": ("Вид оплаты договора",),
    "material": ("Тип материала в договоре",),
    "delivery_type": ("Тип доставки",),
    "specifications": ("ТЗ спецификация",),
    "executive": ("ТЗ исполнительный чертеж", "ТЗ исполнительный чертёж"),
    "extras": ("Список доп. работ при наличии (скриншот)",),
    "other_files": ("Файлы к договору (фото камня и т.д.)",),
}


def normalize(value):
    return re.sub(r"\s+", " ", str(value).casefold().replace("ё", "е")).strip()


def enum_value(field, value):
    if value in (None, "", False):
        return ""
    options = field.get("items", field.get("list", [])) or []
    if isinstance(options, dict):
        return str(options.get(str(value), ""))
    for item in options:
        if str(item.get("ID", item.get("id"))) == str(value):
            return str(item.get("VALUE", item.get("value", "")))
    # Never guess an unresolved enumeration ID from a title or comment.
    if field.get("type") in ("enumeration", "list", "iblock_element", "iblock_section") or str(
        field.get("type", "")
    ).startswith("rest_"):
        return ""
    return str(value)


class CardReader:
    def __init__(self, account):
        self.account = account
        self.entity_type = settings.CONTRACTS_ENTITY_TYPE_ID
        self.warnings = []
        self._stages = {}  # Stage definitions for this request only.

    def call(self, method, params):
        if method not in READ_METHODS:
            raise ContractError("Метод записи запрещён", 403)
        try:
            result = self.account.call_method(method, params)
            if result.get("error"):
                raise ValueError()
            return result["result"]
        except Exception as exc:
            # No SDK payload, URL or CRM data in responses/logs.
            raise ContractError(
                "Битрикс не вернул данные. Проверьте доступ к карточке.", 403
            ) from exc

    def schema(self, original=True):
        key = f"contracts:fields:{self.account.member_id}:{self.account.b24_user_id}:{self.entity_type}:{original}"
        fields = cache.get(key)
        if fields is None:
            params = {"entityTypeId": self.entity_type}
            if original:
                params["useOriginalUfNames"] = "Y"
            fields = self.call("crm.item.fields", params)["fields"]
            cache.set(key, fields, 300)  # Only field definitions; no card/customer data.
        return fields

    def resolve(self, fields):
        configured = settings.CONTRACTS_FIELD_MAP
        mapping = {}
        for semantic, labels in LABELS.items():
            if semantic in configured:
                code = configured[semantic]
                if code not in fields:
                    raise ContractError(f"Проверьте сопоставление поля: {semantic}", 503)
                mapping[semantic] = code
                continue
            matches = [
                code
                for code, field in fields.items()
                if normalize(field.get("title", "")) in {normalize(label) for label in labels}
            ]
            if len(matches) == 1:
                mapping[semantic] = matches[0]
            elif matches:
                self.warnings.append(semantic)  # Ambiguity must be configured, never choose first.
        return mapping

    def raw_item(self, identifier):
        return self.call(
            "crm.item.get",
            {"entityTypeId": self.entity_type, "id": identifier, "useOriginalUfNames": "Y"},
        )["item"]

    def stages(self, category_id):
        if category_id not in self._stages:
            self._stages[category_id] = self.call("crm.status.list", {
                "filter": {"ENTITY_ID": f"DYNAMIC_{self.entity_type}_STAGE_{category_id}"},
            })
        return self._stages[category_id]

    def contract_stage_id(self, category_id):
        matches = [stage["STATUS_ID"] for stage in self.stages(category_id)
                   if normalize(stage.get("NAME", "")) == normalize(settings.CONTRACTS_STAGE_NAME)]
        if len(matches) != 1 or not matches[0]:
            raise ContractError("Не удалось однозначно определить этап договоров")
        return matches[0]

    def list_cards(self, category_id, before_id=None):
        """One bounded page from the configured pipeline, with customer readiness and no attachment reads."""
        if type(category_id) is not int or category_id < 0:
            raise ContractError("Не настроена воронка отдела продаж")
        if before_id is not None and (type(before_id) is not int or before_id < 1):
            raise ContractError("Некорректная страница списка")
        stage_id = self.contract_stage_id(category_id)
        fields = self.schema()
        mapping = self.resolve(fields)
        # list uses the standard REST names. Obtain them from metadata rather than
        # guessing the camel-case spelling of configured original UF names.
        list_fields = self.schema(original=False)
        list_mapping = {}
        for semantic, code in mapping.items():
            candidates = [name for name, field in list_fields.items()
                          if name == code or field.get("upperName") == code]
            if len(candidates) == 1:
                list_mapping[semantic] = candidates[0]
        select = ["id", "title", "stageId", "categoryId"] + [
            list_mapping[key] for key in ("number", "amount", "material", "customer", "payment_terms") if key in list_mapping
        ]
        filters = {"=categoryId": category_id, "=stageId": stage_id}
        if before_id is not None:
            filters["<id"] = before_id
        rows = self.call("crm.item.list", {
            "entityTypeId": self.entity_type,
            "select": select, "filter": filters, "order": {"id": "DESC"},
        })["items"]
        result = []
        customers = []
        for row in rows:
            identifier = int(row["id"])
            if (row.get("stageId") != stage_id or int(row.get("categoryId", -1)) != category_id
                    or identifier < 1 or before_id is not None and identifier >= before_id):
                raise ContractError("Битрикс вернул карточку вне выбранного этапа")
            def label(name):
                code = mapping.get(name)
                field = fields.get(code, {})
                value = row.get(list_mapping.get(name), "")
                if isinstance(value, list):
                    value = value[0] if len(value) == 1 else ""
                return enum_value(field, value) or (
                    reference_label(self.account.domain, self.entity_type, code, field, value, REFERENCE_PROFILES[name])
                    if name in REFERENCE_PROFILES else ""
                )
            customers.append((list_mapping.get("customer"), row.get(list_mapping.get("customer")),
                              payment_from_fields({"payment_terms": label("payment_terms")})))
            result.append({
                "id": identifier, "title": str(row.get("title", ""))[:200],
                "number": label("number"), "amount": label("amount").split("|")[0],
                "material": label("material"),
            })
        for item, status in zip(result, customer_statuses(self, customers), strict=True):
            item["customer_status"] = status
        return {"items": result, "next_before": min(row["id"] for row in result) if len(rows) >= 50 else None,
                "stage": settings.CONTRACTS_STAGE_NAME}

    def load(self, identifier):
        item = self.raw_item(identifier)
        fields = self.schema()
        mapping = self.resolve(fields)

        def raw(name):
            return item.get(mapping.get(name, ""), "")

        lookup_warnings = []

        def text(name):
            field = fields.get(mapping.get(name), {})
            value = raw(name)
            if isinstance(value, list):
                # Multiple references cannot be treated as a single material/payment choice.
                value = value[0] if len(value) == 1 else ""
            label = enum_value(field, value)
            if not label and name in REFERENCE_PROFILES:
                label = reference_label(
                    self.account.domain, self.entity_type, mapping.get(name), field, value, REFERENCE_PROFILES[name]
                )
            if raw(name) and not label and name not in lookup_warnings:
                lookup_warnings.append(name)
            return label

        contact_value = raw("customer")
        contacts, default_contact, person, contacts_incomplete = customer_context(self, item, contact_value)

        try:
            category = int(item.get("categoryId", 0))
            stages = self.stages(category)
            stage_name = next(
                (stage["NAME"] for stage in stages if stage["STATUS_ID"] == item.get("stageId")), ""
            )
        except (ValueError, TypeError, KeyError):
            raise ContractError("Не удалось определить стадию карточки")
        material = text("material")
        material_status = (
            "multiple" if isinstance(raw("material"), list) and len(raw("material")) > 1
            else "resolved" if material
            else "unresolved" if raw("material") or "material" in self.warnings
            else "empty"
        )
        method_label = text("method")
        card = {
            "source_id": identifier,
            "number": text("number"),
            "date": iso_date(text("date")),
            **person,
            "contacts": contacts,
            "default_contact_id": default_contact,
            "contacts_incomplete": contacts_incomplete,
            "amount": text("amount"),
            "min_days": text("min_days") or "",
            "max_days": "",
            "payment_terms": display_terms(text("payment_terms")),
            "prepayment_amount": text("prepayment_amount"),
            "payment_method_label": method_label,
            "method": method_code(method_label),
            "delivery_type": text("delivery_type"),
            "material": material,
            "material_code": material_code(material),
            "material_status": material_status,
            "stage": stage_name,
            "eligible": category == settings.CONTRACTS_CATEGORY_ID and normalize(stage_name) == normalize(settings.CONTRACTS_STAGE_NAME),
            "passport_pending": False,
            "field_warnings": sorted(self.warnings),
            "lookup_warnings": lookup_warnings,
        }
        # Money fields may return "71500.00|RUB"; the amount is not the paid advance.
        card["amount"] = card["amount"].split("|")[0]
        card["scheme"] = payment_from_fields(card)
        assets = {}
        for semantic in ("specifications", "executive", "extras", "other_files"):
            code = mapping.get(semantic)
            if not code or fields[code].get("type") != "file":
                continue
            values = raw(semantic)
            if not isinstance(values, list):
                values = [values] if values else []
            for value in values:
                if (
                    not isinstance(value, dict)
                    or not value.get("id")
                    or not value.get("urlMachine")
                ):
                    raise ContractError("Файловое поле не вернуло ссылку для приложения")
                key = f"{code}:{value['id']}"
                assets[key] = {
                    "id": key,
                    "name": str(value.get("name") or f"{fields[code]['title']} · {value['id']}"),
                    "role": "executive" if semantic == "executive" else "attachment",
                    "url": value["urlMachine"],
                }
        card["attachments"] = [
            {k: v for k, v in asset.items() if k != "url"} for asset in assets.values()
        ]
        # Customer identity has its own revision, checked before generation.
        # A temporary contact-read error must not look like a CRM card edit.
        revision_data = {
            **{key: value for key, value in card.items() if key not in {
                "customer", "phone", "email", "contacts", "contacts_incomplete", "default_contact_id",
            }},
            "contact_id": sorted(str(v) for v in contact_value) if isinstance(contact_value, list) else str(contact_value),
            "linked_contacts": contact_ids(item, contact_value)[0],
            "updated": item.get("updatedTime", ""),
        }
        card["revision"] = hashlib.sha256(
            json.dumps(revision_data, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        return card, assets


class SalesStageReader(CardReader):
    """Portal reads must also belong to the configured contract stage."""

    def raw_item(self, identifier):
        item = super().raw_item(identifier)
        category = settings.CONTRACTS_CATEGORY_ID
        if str(item.get("categoryId")) != str(category) or item.get("stageId") != self.contract_stage_id(category):
            raise ContractError("Карточка недоступна на этапе «Договор + предоплата»",
                                409, code="wrong_stage")
        return item
