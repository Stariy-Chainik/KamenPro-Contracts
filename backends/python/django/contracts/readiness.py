"""Summarize contract-customer records for one page, under the viewing employee's rights."""

from collections import defaultdict

from .catalog import ContractError
from .customer import (
    ADDRESS_FIELDS, LINK_FIELDS, REQUISITE_FIELDS, contact_id, contact_values,
    identity_fields, is_passport, passport_complete,
)


def read_groups(reader, method, ids, id_field, fields, filters=None):
    groups = defaultdict(list)
    if not ids:
        return groups
    start = 0
    while True:
        rows = reader.call(method, {
            "filter": {**(filters or {}), f"@{id_field}": sorted(ids)},
            "select": fields, "order": {id_field: "ASC", **({"ID": "ASC"} if method != "crm.address.list" else {})},
            "start": start,
        })
        if not isinstance(rows, list) or len(rows) > 50:
            raise ContractError("Не удалось проверить реквизиты")
        for row in rows:
            key = int(row[id_field])
            if key not in ids or any(str(row.get(k)) != str(v) for k, v in (filters or {}).items()):
                raise ContractError("Битрикс вернул посторонние реквизиты")
            groups[key].append(row)
        if len(rows) < 50:
            return groups
        start += len(rows)
        if start >= 1000:
            raise ContractError("Слишком много реквизитов для проверки списка")


def customer_statuses(reader, customers):
    statuses = []
    ids = {}
    for index, (field, customer, scheme) in enumerate(customers):
        values = customer if isinstance(customer, list) else [customer] if customer else []
        if not field:
            status = "unavailable"
        elif not values:
            status = "not_selected"
        elif len(values) != 1:
            status = "choose"
        elif scheme == "100" or str(values[0]).startswith("CO_"):
            status = "company"
        elif identifier := contact_id(values[0]):
            ids[index] = identifier
            status = "unavailable"
        else:
            status = "unavailable"
        statuses.append(status)
    if not ids:
        return statuses
    try:
        selected = set(ids.values())
        domain = reader.account.domain
        extra = LINK_FIELDS if domain == "kamenpro.bitrix24.ru" else ()
        people = read_groups(reader, "crm.contact.list", selected, "ID",
                             ["ID", "NAME", "LAST_NAME", "PHONE", *extra])
        authorized = set(people)
        records = read_groups(reader, "crm.requisite.list", authorized, "ENTITY_ID",
                              REQUISITE_FIELDS, {"ENTITY_TYPE_ID": 3})
        single = {int(rows[0]["ID"]) for rows in records.values() if len(rows) == 1 and is_passport(rows[0])}
        addresses = read_groups(reader, "crm.address.list", single, "ENTITY_ID",
                                ADDRESS_FIELDS, {"ENTITY_TYPE_ID": 8, "TYPE_ID": 4})
        for index, identifier in ids.items():
            if len(people[identifier]) != 1:
                continue
            person = people[identifier][0]
            if len(records[identifier]) > 1:
                statuses[index] = "choose"
                continue
            record = next(iter(records[identifier]), None)
            if record and not is_passport(record):
                statuses[index] = "partial"
                continue
            identity = identity_fields(domain, person, record, addresses[int(record["ID"])] if record else [])
            named = all(str(person.get(key) or "").strip() for key in ("NAME", "LAST_NAME"))
            phone = contact_values(person)["phone"]
            statuses[index] = "ready" if named and phone and passport_complete(identity) else "partial"
    except (ContractError, KeyError, TypeError, ValueError):
        # A failed lookup is not evidence that the client supplied no data.
        return ["unavailable" if i in ids else state for i, state in enumerate(statuses)]
    return statuses
