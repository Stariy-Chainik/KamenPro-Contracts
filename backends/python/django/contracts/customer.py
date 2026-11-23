"""Contact-bound, uncached identity reads. Never persist passport fields."""

import hashlib
import json
import re

from .card_fields import iso_date, postal_address
from .catalog import ContractError

PASSPORT_FIELDS = ("passport", "issued_by", "issued_date", "registration")
REQUISITE_FIELDS = [
    "ID", "ENTITY_TYPE_ID", "ENTITY_ID", "NAME", "RQ_IDENT_DOC", "RQ_IDENT_DOC_SER",
    "RQ_IDENT_DOC_NUM", "RQ_IDENT_DOC_DATE", "RQ_IDENT_DOC_ISSUED_BY",
]


ADDRESS_FIELDS = ["ENTITY_TYPE_ID", "ENTITY_ID", "TYPE_ID", "POSTAL_CODE", "COUNTRY",
                  "REGION", "PROVINCE", "CITY", "ADDRESS_1", "ADDRESS_2"]
LINK_FIELDS = ("UF_CRM_1754660203944", "UF_CRM_1754660221233", "UF_CRM_1754660251870")


def linked_passport(domain, contact):
    result = dict.fromkeys(PASSPORT_FIELDS, "")
    if domain != "kamenpro.bitrix24.ru":
        return result
    number, issuer, address = (str(contact.get(k) or "").strip() for k in LINK_FIELDS)
    dates = list(re.finditer(r"\b(?:\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})\b", issuer))
    if len(dates) == 1 and (day := iso_date(dates[0][0])):
        result["issued_date"] = day
        issuer = (issuer[:dates[0].start()] + " " + issuer[dates[0].end():]).strip(" ,;")
    elif dates:
        issuer = ""
    result.update(passport=number, issued_by=issuer, registration=postal_address(address))
    return result


def identity_fields(domain, contact, record, addresses):
    linked = linked_passport(domain, contact)
    if record is None:
        return linked
    number = " ".join(str(record.get(k) or "").strip() for k in ("RQ_IDENT_DOC_SER", "RQ_IDENT_DOC_NUM")).strip()
    # Never borrow an issuer or address from a conflicting passport.
    if number and linked["passport"] and re.sub(r"\D", "", number) != re.sub(r"\D", "", linked["passport"]):
        linked = dict.fromkeys(PASSPORT_FIELDS, "")
    result = {"passport": number or linked["passport"],
              "issued_by": str(record.get("RQ_IDENT_DOC_ISSUED_BY") or "").strip() or linked["issued_by"],
              "issued_date": iso_date(record.get("RQ_IDENT_DOC_DATE")) or linked["issued_date"],
              "registration": linked["registration"]}
    if len(addresses) == 1:
        parts = dict.fromkeys(postal_address(addresses[0].get(k)) for k in ADDRESS_FIELDS[3:])
        result["registration"] = ", ".join(part for part in parts if part) or result["registration"]
    return result


def is_passport(record):
    document = str(record.get("RQ_IDENT_DOC") or "").strip().casefold()
    return not document or "паспорт" in document or "passport" in document


def passport_complete(fields):
    return all(fields.get(k) for k in PASSPORT_FIELDS) and len(re.sub(r"\D", "", fields["passport"])) == 10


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
        else:
            result.update(identity_fields(reader.account.domain, contact, None, []))
            if any(result[k] for k in PASSPORT_FIELDS):
                result["passport_status"] = "complete" if passport_complete(result) else "incomplete"
        return seal(result)
    result["requisite_id"] = int(chosen["ID"])
    if not is_passport(chosen):
        result["passport_status"] = "other_document"
        return seal(result)
    try:
        addresses = reader.call("crm.address.list", {
            "filter": {"ENTITY_TYPE_ID": 8, "ENTITY_ID": result["requisite_id"], "TYPE_ID": 4},
            "select": ADDRESS_FIELDS,
        })
    except ContractError:
        addresses = []
    for address in addresses:
        if (int(address.get("ENTITY_TYPE_ID", -1)) != 8
                or int(address.get("ENTITY_ID", -1)) != result["requisite_id"]
                or int(address.get("TYPE_ID", -1)) != 4):
            raise ContractError("Адрес не принадлежит выбранным реквизитам", 403)
    result.update(identity_fields(reader.account.domain, contact, chosen, addresses))
    result["passport_status"] = "complete" if passport_complete(result) else "incomplete"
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
