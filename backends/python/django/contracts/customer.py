"""Contact-bound, uncached identity reads. Never persist passport fields."""

from datetime import date, datetime
import hashlib
import json
import re

from .catalog import ContractError

PASSPORT_FIELDS = ("passport", "issued_by", "issued_date", "registration")
REQUISITE_FIELDS = [
    "ID", "ENTITY_TYPE_ID", "ENTITY_ID", "NAME", "RQ_IDENT_DOC", "RQ_IDENT_DOC_SER",
    "RQ_IDENT_DOC_NUM", "RQ_IDENT_DOC_DATE", "RQ_IDENT_DOC_ISSUED_BY",
]


def contact_id(value):
    match = re.fullmatch(r"(?:C_)?([1-9]\d*)", str(value))
    return int(match[1]) if match else None


def contact_ids(item, customer_value):
    explicit = customer_value if isinstance(customer_value, list) else [customer_value]
    linked = item.get("contactIds") or []
    linked = linked if isinstance(linked, list) else []
    ids = sorted(set(
        identifier for value in [*explicit, *linked, item.get("contactId")]
        if (identifier := contact_id(value)) is not None
    ))
    if len(ids) > 20:
        raise ContractError("К карточке привязано слишком много контактов")
    explicit_ids = sorted(set(identifier for value in explicit if (identifier := contact_id(value))))
    default = explicit_ids[0] if len(explicit_ids) == 1 else (
        ids[0] if not customer_value and len(ids) == 1 else None
    )
    return ids, default


def contact_values(contact):
    def first(key):
        for entry in contact.get(key) or []:
            value = str(entry.get("VALUE", "")).strip()
            if value and not (key == "EMAIL" and value.casefold().endswith(".wazzup")):
                return value
        return ""
    return {
        "customer": " ".join(str(contact.get(k) or "").strip()
                             for k in ("LAST_NAME", "NAME", "SECOND_NAME")).strip(),
        "phone": first("PHONE"), "email": first("EMAIL"),
    }


def context(reader, item, customer_value):
    ids, default = contact_ids(item, customer_value)
    rows = {}
    incomplete = False
    for identifier in ids:
        try:
            contact = reader.call("crm.contact.get", {"id": identifier})
        except ContractError:
            incomplete = True
            continue
        rows[identifier] = contact_values(contact)
    if default not in rows:
        default = None
    choices = [{"id": identifier, "name": value["customer"], "phone": value["phone"]}
               for identifier, value in rows.items()]
    return choices, default, rows.get(default, {"customer": "", "phone": "", "email": ""}), incomplete


def iso_date(value):
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        try:
            return datetime.strptime(text, "%d.%m.%Y").date().isoformat()
        except ValueError:
            return ""


def load(reader, item_id, selected_contact, selected_requisite=0):
    if (type(selected_contact) is not int or selected_contact < 1
            or type(selected_requisite) is not int or selected_requisite < 0):
        raise ContractError("Выберите заказчика и его реквизиты")
    item = reader.raw_item(item_id)
    mapping = reader.resolve(reader.schema())
    ids, _ = contact_ids(item, item.get(mapping.get("customer")))
    if selected_contact not in ids:
        raise ContractError("Заказчик не связан с выбранной карточкой", 403)
    contact = reader.call("crm.contact.get", {"id": selected_contact})
    result = {**contact_values(contact), **dict.fromkeys(PASSPORT_FIELDS, ""),
              "contact_id": selected_contact, "requisite_id": 0, "requisites": [],
              "passport_status": "missing"}
    try:
        records = reader.call("crm.requisite.list", {
            "filter": {"ENTITY_TYPE_ID": 3, "ENTITY_ID": selected_contact},
            "select": REQUISITE_FIELDS, "order": {"ID": "ASC"},
        })
    except ContractError:
        if selected_requisite:
            raise
        result["passport_status"] = "unavailable"
        return seal(result)
    if not isinstance(records, list) or len(records) >= 50:
        raise ContractError("Не удалось однозначно получить реквизиты заказчика")
    for record in records:
        if int(record.get("ENTITY_TYPE_ID", -1)) != 3 or int(record.get("ENTITY_ID", -1)) != selected_contact:
            raise ContractError("Реквизиты не принадлежат выбранному заказчику", 403)
    result["requisites"] = [{"id": int(r["ID"]), "name": str(r.get("NAME") or "")[:200]} for r in records]
    chosen = next((r for r in records if int(r["ID"]) == selected_requisite), None) if selected_requisite else (
        records[0] if len(records) == 1 else None
    )
    if selected_requisite and chosen is None:
        raise ContractError("Выбранные реквизиты не принадлежат заказчику", 403)
    if chosen is None:
        if records:
            result["passport_status"] = "choose_requisite"
        return seal(result)
    result["requisite_id"] = int(chosen["ID"])
    document = str(chosen.get("RQ_IDENT_DOC") or "").strip().casefold()
    if document and "паспорт" not in document and "passport" not in document:
        result["passport_status"] = "other_document"
        return seal(result)
    result.update(
        passport=" ".join(str(chosen.get(k) or "").strip()
                          for k in ("RQ_IDENT_DOC_SER", "RQ_IDENT_DOC_NUM")).strip(),
        issued_by=str(chosen.get("RQ_IDENT_DOC_ISSUED_BY") or "").strip(),
        issued_date=iso_date(chosen.get("RQ_IDENT_DOC_DATE")),
    )
    try:
        addresses = reader.call("crm.address.list", {
            "filter": {"ENTITY_TYPE_ID": 8, "ENTITY_ID": result["requisite_id"], "TYPE_ID": 4},
            "select": ["ENTITY_TYPE_ID", "ENTITY_ID", "TYPE_ID", "POSTAL_CODE", "COUNTRY",
                       "REGION", "PROVINCE", "CITY", "ADDRESS_1", "ADDRESS_2"],
        })
    except ContractError:
        addresses = []
    for address in addresses:
        if (int(address.get("ENTITY_TYPE_ID", -1)) != 8
                or int(address.get("ENTITY_ID", -1)) != result["requisite_id"]
                or int(address.get("TYPE_ID", -1)) != 4):
            raise ContractError("Адрес не принадлежит выбранным реквизитам", 403)
    if len(addresses) == 1:
        parts = list(dict.fromkeys(str(addresses[0].get(k) or "").strip() for k in (
            "POSTAL_CODE", "COUNTRY", "REGION", "PROVINCE", "CITY", "ADDRESS_1", "ADDRESS_2")))
        result["registration"] = ", ".join(part for part in parts if part)
    result["passport_status"] = "complete" if all(result[k] for k in PASSPORT_FIELDS) else "incomplete"
    return seal(result)


def seal(result):
    result["customer_revision"] = hashlib.sha256(
        json.dumps(result, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return result


def check_selection(reader, item_id, supplied):
    identifier = supplied.get("contact_id", 0)
    requisite = supplied.get("requisite_id", 0)
    if type(identifier) is not int or identifier < 0 or type(requisite) is not int or requisite < 0:
        raise ContractError("Выберите заказчика")
    if not identifier:
        if requisite:
            raise ContractError("Сначала выберите заказчика", 403)
        return
    current = load(reader, item_id, identifier, requisite)
    if current["customer_revision"] != supplied.get("customer_revision"):
        raise ContractError("Реквизиты заказчика изменились. Выберите заказчика заново.", 409, code="customer_changed")
