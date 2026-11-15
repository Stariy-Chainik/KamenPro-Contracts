"""Server-managed, private catalog; only neutral labels reach managers."""

import json
from pathlib import Path

from django.conf import settings


class ContractError(ValueError):
    def __init__(self, message, status=400, *, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


def private_path(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ContractError("Файл не найден в локальном каталоге", 503)
    return path


class Catalog:
    def __init__(self):
        self.root = Path(settings.CONTRACTS_DATA_DIR)
        try:
            self.data = json.loads((self.root / "catalog.json").read_text())
        except (OSError, ValueError) as exc:
            raise ContractError("Каталог договоров ещё не настроен", 503) from exc
        self.templates = self.data.get("templates", [])
        self.schemes = self.data.get("schemes", [])

    def public(self, material=""):
        return {
            "templates": [
                {
                    "id": t["id"],
                    "label": t["label"],
                    "material": t["material"],
                    "recommended": t["material"] == material,
                    "max_days": t.get("max_days", 19),
                }
                for t in self.templates
            ],
            "schemes": [
                {"id": s["id"], "name": s["label"], "material": s["material"], "role": "scheme"}
                for s in self.schemes
            ],
        }

    def template_material(self, identifier):
        entry = next((t for t in self.templates if t["id"] == identifier), None)
        if not entry:
            raise ContractError("Выбранный шаблон недоступен")
        return entry["material"]

    def template(self, identifier, variant):
        if variant not in ("1", "2"):
            raise ContractError("Выберите вариант оформления")
        entry = next((t for t in self.templates if t["id"] == identifier), None)
        if not entry or variant not in entry.get("variants", {}):
            raise ContractError("Выбранный шаблон недоступен")
        return private_path(self.root, entry["variants"][variant])

    def scheme(self, identifier, material=None):
        entry = next(
            (
                s
                for s in self.schemes
                if s["id"] == identifier and (material is None or s["material"] == material)
            ),
            None,
        )
        if not entry:
            raise ContractError("Выберите схему для материала заказа")
        return private_path(self.root, entry["file"])
