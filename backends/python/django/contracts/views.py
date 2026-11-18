"""Authenticated CRM reads and server-side assembly; no portal write methods."""

from functools import wraps
import json
from pathlib import Path
import tempfile

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from bitrix_auth.decorators.auth_required import auth_required
from settings import logger
from .catalog import Catalog, ContractError
from .engine import build_archive, validate
from .payment_rules import check_card_payment
from .files import MAX_PAGES, MAX_TOTAL_BYTES, download, materialize, preview
from .workspace import assembly_workspace
from .reader import SalesStageReader
from . import customer
from .definitions import definition


def contracts_access(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not settings.CONTRACTS_ENABLED:
            return JsonResponse({"error": "Модуль договоров пока не включён"}, status=503)
        # No OAuth placement fallback here: only an existing verified application JWT.
        if not request.headers.get("Authorization", "").lower().startswith("bearer "):
            return JsonResponse({"error": "Нужна авторизация приложения"}, status=401)
        return authenticated(request, *args, **kwargs)

    @auth_required
    @wraps(view)
    def authenticated(request, *args, **kwargs):
        account = request.bitrix24_account
        if (
            not settings.CONTRACTS_PORTAL_DOMAIN
            or account.domain.removeprefix("https://").rstrip("/")
            != settings.CONTRACTS_PORTAL_DOMAIN
        ):
            return JsonResponse({"error": "Модуль не настроен для этого портала"}, status=403)
        pilot_user = settings.CONTRACTS_PILOT_USER_ID
        if pilot_user and str(account.b24_user_id) != pilot_user:
            return no_store(JsonResponse({"error": "Доступ к тестированию ограничен"}, status=403))
        try:
            return view(request, *args, **kwargs)
        except ContractError as exc:
            payload = {"error": str(exc)}
            if exc.code:
                payload["code"] = exc.code
            return no_store(JsonResponse(payload, status=exc.status))
        except (ValueError, KeyError, TypeError, OverflowError):
            return JsonResponse(
                {"error": "Проверьте данные договора и выбранные приложения"}, status=400
            )
        except Exception:
            # Do not let middleware expose API URLs, tokens or customer data.
            return JsonResponse({"error": "Не удалось выполнить операцию с договором"}, status=500)

    return wrapper


def no_store(response):
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@xframe_options_exempt
@require_GET
@contracts_access
def cards(request):
    before = request.GET.get("before")
    reader = SalesStageReader(request.bitrix24_account)
    page = reader.list_cards(settings.CONTRACTS_CATEGORY_ID, int(before) if before is not None else None)
    page["portal"] = settings.CONTRACTS_PORTAL_DOMAIN
    page["employee"] = int(request.bitrix24_account.b24_user_id)
    return no_store(JsonResponse(page))


@xframe_options_exempt
@require_GET
@contracts_access
def card(request, item_id):
    data, _ = SalesStageReader(request.bitrix24_account).load(item_id)
    data.update(Catalog().public(data["material_code"], data["delivery_type"], data["scheme"]))
    data["read_at"] = timezone.now().isoformat()
    data["max_days"] = ""  # Set from the manager's chosen template, never card title.
    data["passport_pending"] = False
    return no_store(JsonResponse(data))


@xframe_options_exempt
@csrf_exempt
@require_POST
@contracts_access
def customer_details(request, item_id):
    if len(request.body) > 2048:
        raise ContractError("Некорректный запрос заказчика")
    supplied = json.loads(request.body)
    reader = SalesStageReader(request.bitrix24_account)
    data, _ = reader.load(item_id)
    if supplied.get("revision") != data["revision"]:
        raise ContractError("Карточка изменилась. Загрузите её заново.", 409, code="card_changed")
    result = customer.load(reader, item_id, supplied.get("contact_id"), supplied.get("requisite_id", 0))
    return no_store(JsonResponse(result))


@xframe_options_exempt
@require_GET
@contracts_access
def asset(request, item_id, asset_id):
    reader = SalesStageReader(request.bitrix24_account)
    data, assets = reader.load(item_id)  # Rechecks this user's rights on every request.
    with tempfile.TemporaryDirectory(prefix="contract-preview-") as tmp:
        if asset_id.startswith("scheme-"):
            raw = Catalog().scheme(asset_id).read_bytes()
        elif asset_id in assets:
            raw = download(assets[asset_id]["url"], request.bitrix24_account.domain)
        else:
            raise ContractError("Приложение не принадлежит выбранной карточке", 404)
        content, mime = preview(raw, Path(tmp))
    return no_store(HttpResponse(content, content_type=mime))


@xframe_options_exempt
@csrf_exempt
@require_POST
@contracts_access
def generate(request, item_id):
    if not settings.CONTRACTS_SERVER_ASSEMBLY:
        raise ContractError("Серверная сборка договоров выключена", 403)
    if len(request.body) > 32768:
        raise ContractError("Слишком большой запрос")
    supplied = json.loads(request.body)
    reader = SalesStageReader(request.bitrix24_account)
    data, assets = reader.load(item_id)
    if supplied.get("revision") != data["revision"]:
        raise ContractError(
            "Карточка изменилась. Обновите данные и подтвердите их повторно.",
            409,
            code="card_changed",
        )
    check_card_payment(data, supplied)
    selected = definition(supplied.get("template"), card_material=data["material_code"])
    passport_pending = selected["customer_type"] == "company"
    if not passport_pending:
        customer.check_selection(reader, item_id, supplied)
    values = {**supplied, "passport_pending": passport_pending}
    validate(values, passport_pending=passport_pending)
    ids = supplied.get("attachment_ids")
    if not isinstance(ids, list) or not ids or len(ids) > 30 or len(set(ids)) != len(ids):
        raise ContractError("Выберите приложения без повторов, не более 30 файлов")
    catalog = Catalog()
    template = catalog.template(supplied.get("template"), supplied.get("variant"))
    chosen_scheme = supplied.get("scheme_id")
    is_window = supplied.get("product") == "window"
    if is_window and (not chosen_scheme or ids.count(chosen_scheme) != 1):
        raise ContractError("Для подоконников выберите одну схему")
    if not is_window and (chosen_scheme or any(str(key).startswith("scheme-") for key in ids)):
        raise ContractError("Схема стяжки применяется только к подоконникам")
    with assembly_workspace(settings.CONTRACTS_WORK_DIR) as tmp:
        paths = []
        total_bytes = 0
        for index, key in enumerate(ids):
            if key in assets:
                raw = download(assets[key]["url"], request.bitrix24_account.domain)
            elif is_window and key == chosen_scheme:
                raw = catalog.scheme(
                    key, catalog.template_material(supplied["template"])
                ).read_bytes()
            else:
                raise ContractError("Приложение не принадлежит карточке", 404)
            total_bytes += len(raw)
            if total_bytes > MAX_TOTAL_BYTES:
                raise ContractError("Суммарный размер приложений превышает 60 МБ")
            paths.extend(materialize(raw, Path(tmp), f"attachment-{index}"))
            if len(paths) > MAX_PAGES:
                raise ContractError("В приложениях допускается не более 40 страниц")
        archive = build_archive(template, values, paths, passport_pending=passport_pending, work_dir=tmp)
    logger.info(
        "Contract generated for local download",
        context={
            "member_id": str(request.bitrix24_account.member_id),
            "user_id": request.bitrix24_account.b24_user_id,
            "item_id": item_id,
            "template": supplied["template"],
            "variant": supplied["variant"],
            "file_count": len(ids),
            "created_at": timezone.now().isoformat(),
            "result": "generated",
        },
    )
    result = HttpResponse(archive, content_type="application/zip")
    result["X-Accel-Buffering"] = "no"
    result["Content-Disposition"] = 'attachment; filename="contract.zip"'
    return no_store(result)
