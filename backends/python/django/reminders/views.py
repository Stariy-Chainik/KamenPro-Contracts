import json
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from math import ceil
from typing import Optional

from django.db.models import Max
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from bitrix_auth.decorators.auth_required import auth_required
from bitrix_auth.types import AuthorizedRequest
from config import config
from reminders.models import ColdClient, ReminderLog, ReminderSettings
from reminders.service import (
    ReminderRun,
    deal_pipelines,
    get_master_account,
    in_send_window,
    logger,
    run_reminders,
    scan_cold_clients,
    short_result,
    smart_process_pipelines,
    smart_process_types,
)

__all__ = [
    "cold_clients",
    "cold_decide",
    "cold_hand_over",
    "cold_preview",
    "cold_scan",
    "reminder_logs",
    "reminder_run",
    "reminder_settings",
]

PLACEHOLDERS = ("{имя}", "{менеджер}", "{компания}", "{по_сделке}")
COLD_PAGE_SIZE = 50
# the time the admin has to take a send decision back
SEND_DELAY_SECONDS = 60
# what can still be decided: a sent reminder is history
OPEN_DECISIONS = (
    ColdClient.Decision.NEW,
    ColdClient.Decision.QUEUED,
    ColdClient.Decision.LATER,
    ColdClient.Decision.EXCLUDED,
    ColdClient.Decision.UNDELIVERED,
)


def _open_lines(request: AuthorizedRequest) -> list:
    """Open lines of the portal with the connectors attached to each, for the settings page."""
    try:
        lines = request.bitrix24_account.call_method("imopenlines.config.list.get", {})["result"] or []
    except Exception:  # noqa: BLE001 - the page still works without the list
        return []

    return [{"id": int(line["ID"]), "name": (line.get("LINE_NAME") or f"Линия {line['ID']}").strip()} for line in lines]


def _smart_processes(request: AuthorizedRequest) -> list:
    try:
        return smart_process_types(request.bitrix24_account)
    except Exception:  # noqa: BLE001 - the page still works without the list
        return []


def _pipelines(request: AuthorizedRequest) -> list:
    """Deal pipelines and stages for the "stop stage" setting."""
    try:
        return deal_pipelines(request.bitrix24_account)
    except Exception:  # noqa: BLE001 - the page still works without the list
        return []


def _format_time(value) -> str:
    return value.strftime("%H:%M") if isinstance(value, time) else str(value)[:5]


def _parse_time(value) -> time:
    hours, minutes = (int(part) for part in str(value).split(":")[:2])
    return time(hours, minutes)


def _serialize_settings(settings: ReminderSettings, lines: list | None = None, pipelines: list | None = None, smart_processes: list | None = None) -> dict:
    return {
        "days_without_contact": settings.days_without_contact,
        "template": settings.template,
        "company_name": settings.company_name,
        "todo_title": settings.todo_title,
        "mode": settings.mode,
        "daily_limit": settings.daily_limit,
        "whatsapp_daily_limit": settings.whatsapp_daily_limit,
        "run_time": _format_time(settings.run_time),
        "send_from": _format_time(settings.send_from),
        "send_to": _format_time(settings.send_to),
        "send_weekends": settings.send_weekends,
        "reply_handling": settings.reply_handling,
        "revision": settings.revision,
        "last_run_date": settings.last_run_date.isoformat() if settings.last_run_date else None,
        "allowed_lines": settings.allowed_lines or [],
        "lines": lines or [],
        "busy_smart_processes": settings.busy_smart_processes or [],
        "process_stages": settings.process_stages or [],
        "smart_processes": smart_processes or [],
        "work_stages": settings.work_stages or [],
        "auto_new": settings.auto_new,
        "close_on_refusal": settings.close_on_refusal,
        "pipelines": pipelines or [],
        "placeholders": PLACEHOLDERS,
        "timezone": str(timezone.get_current_timezone()),
    }


def stale_form(settings: ReminderSettings, data: dict) -> bool:
    """The form was loaded at `revision`; a save from an older one would overwrite a newer save."""
    sent = data.get("revision")
    return sent is not None and int(sent) != settings.revision


def _forbid_non_admin(request: AuthorizedRequest):
    if not request.bitrix24_account.is_b24_user_admin:
        return JsonResponse({"error": "Менять настройки и запускать бота может только администратор портала"}, status=HTTPStatus.FORBIDDEN)
    return None


@xframe_options_exempt
@csrf_exempt
@require_http_methods(["GET", "POST"])
@auth_required
def reminder_settings(request: AuthorizedRequest):
    settings = ReminderSettings.for_member(request.bitrix24_account.member_id)

    if request.method == "GET":
        return JsonResponse(_serialize_settings(settings, _open_lines(request), _pipelines(request), _smart_processes(request)))

    if forbidden := _forbid_non_admin(request):
        return forbidden

    try:
        data = json.loads(request.body or b"{}")

        if stale_form(settings, data):
            # two admins with the form open: the second one must not silently undo the first
            return JsonResponse(
                {"error": "Настройки уже изменил другой администратор после открытия этой страницы. Обновите страницу и внесите правку заново."},
                status=HTTPStatus.CONFLICT,
            )

        days = int(data.get("days_without_contact", settings.days_without_contact))
        limit = int(data.get("daily_limit", settings.daily_limit))
        whatsapp_limit = int(data.get("whatsapp_daily_limit", settings.whatsapp_daily_limit))
        run_time = _parse_time(data.get("run_time", "10:00"))
        send_from = _parse_time(data.get("send_from", settings.send_from))
        send_to = _parse_time(data.get("send_to", settings.send_to))
        allowed_lines = sorted({int(line) for line in data.get("allowed_lines", settings.allowed_lines) or []})
        busy_processes = sorted({int(item) for item in data.get("busy_smart_processes", settings.busy_smart_processes) or []})
        process_stages = sorted({str(item) for item in data.get("process_stages", settings.process_stages) or [] if ":" in str(item)})
    except (ValueError, TypeError):
        return JsonResponse({"error": "Проверьте числа и время запуска (ЧЧ:ММ)"}, status=HTTPStatus.BAD_REQUEST)

    template = str(data.get("template", settings.template)).strip()
    mode = data.get("mode", settings.mode)

    # 0 is for testing: every contact with a chat counts as cold
    if not 0 <= days <= 365:
        return JsonResponse({"error": "Дней без связи — от 0 до 365"}, status=HTTPStatus.BAD_REQUEST)

    if not 1 <= limit <= 500:
        return JsonResponse({"error": "Лимит в день — от 1 до 500"}, status=HTTPStatus.BAD_REQUEST)

    if not 0 <= whatsapp_limit <= limit:
        return JsonResponse({"error": "Лимит WhatsApp — от 0 до общего лимита в день"}, status=HTTPStatus.BAD_REQUEST)

    if not template:
        return JsonResponse({"error": "Текст шаблона не может быть пустым"}, status=HTTPStatus.BAD_REQUEST)

    if mode not in ReminderSettings.Mode.values:
        return JsonResponse({"error": "Неизвестный режим"}, status=HTTPStatus.BAD_REQUEST)

    reply_handling = data.get("reply_handling", settings.reply_handling)

    if reply_handling not in ReminderSettings.ReplyHandling.values:
        return JsonResponse({"error": "Неизвестный способ обработки ответов"}, status=HTTPStatus.BAD_REQUEST)

    if send_from >= send_to:
        return JsonResponse({"error": "Начало окна отправки должно быть раньше конца"}, status=HTTPStatus.BAD_REQUEST)

    if not send_from <= run_time <= send_to:
        return JsonResponse({"error": "Время запуска должно попадать в окно отправки"}, status=HTTPStatus.BAD_REQUEST)

    settings.days_without_contact = days
    settings.daily_limit = limit
    settings.whatsapp_daily_limit = whatsapp_limit
    settings.run_time = run_time
    settings.send_from = send_from
    settings.send_to = send_to
    settings.send_weekends = bool(data.get("send_weekends", settings.send_weekends))
    settings.reply_handling = reply_handling
    settings.template = template
    settings.mode = mode
    settings.allowed_lines = allowed_lines
    settings.busy_smart_processes = busy_processes
    settings.process_stages = process_stages
    settings.company_name = str(data.get("company_name", settings.company_name)).strip()[:255]
    work_stages = data.get("work_stages", settings.work_stages) or []
    settings.work_stages = [str(stage) for stage in work_stages] if isinstance(work_stages, list) else []
    settings.auto_new = bool(data.get("auto_new", settings.auto_new))
    settings.close_on_refusal = bool(data.get("close_on_refusal", settings.close_on_refusal))
    settings.todo_title = str(data.get("todo_title", settings.todo_title)).strip()[:255]
    settings.revision += 1
    settings.save()

    return JsonResponse(_serialize_settings(settings, _open_lines(request), _pipelines(request), _smart_processes(request)))


@xframe_options_exempt
@require_GET
@auth_required
def reminder_logs(request: AuthorizedRequest):
    logs = ReminderLog.objects.filter(member_id=request.bitrix24_account.member_id)
    status = request.GET.get("status")

    if status in ReminderLog.Status.values:
        logs = logs.filter(status=status)

    try:
        limit = min(int(request.GET.get("limit", 200)), 1000)
    except ValueError:
        limit = 200

    page = list(logs[:limit])
    results = _log_results(page)
    return JsonResponse({"items": [_serialize_log(log, results) for log in page]})


def _log_results(logs: list) -> dict:
    """Short outcomes for a page of log rows: who replied and whose first messenger refused."""
    if not logs:
        return {}

    member_id = logs[0].member_id
    sent = [log for log in logs if log.status == ReminderLog.Status.SENT]
    contacts = {log.contact_id for log in sent}
    replied = dict(ColdClient.objects.filter(
        member_id=member_id, contact_id__in=contacts,
    ).exclude(replied_at=None).values_list("contact_id", "sent_at"))
    refusals = list(ReminderLog.objects.filter(
        member_id=member_id, contact_id__in=contacts, status=ReminderLog.Status.ERROR,
    ).values_list("contact_id", "channel", "created_at_utc"))
    results = {}

    for log in logs:
        answered, failed = False, ""

        if log.status == ReminderLog.Status.SENT:
            last_sent = replied.get(log.contact_id)
            # the reply belongs to the newest message to the client
            answered = last_sent is not None and abs((last_sent - log.created_at_utc).total_seconds()) < 3600
            failed = next((
                channel for contact_id, channel, created in refusals
                if contact_id == log.contact_id and timedelta(0) <= log.created_at_utc - created <= timedelta(days=7)
            ), "")

        results[log.pk] = short_result(log.status, log.reason, log.channel, replied=answered, failed_channel=failed)

    return results


def _serialize_log(log: ReminderLog, results: Optional[dict] = None) -> dict:
    return {
        "result": (results or {}).get(log.pk) or short_result(log.status, log.reason, log.channel),
        "id": log.pk,
        "created_at": log.created_at_utc.isoformat(),
        "contact_id": log.contact_id,
        "contact_name": log.contact_name,
        "manager_name": log.manager_name,
        "last_communication_at": log.last_communication_at.isoformat() if log.last_communication_at else None,
        "channel": log.channel,
        "text": log.text,
        "status": log.status,
        "reason": log.reason,
    }


def bot_state(settings: ReminderSettings, sent_today: int, queued: int, now=None) -> dict:
    """Why the bot is or is not writing right now, for the Today screen."""
    local = timezone.localtime(now)
    weekend = local.weekday() >= 5 and not settings.send_weekends
    in_window = in_send_window(settings, now)
    daily_left = max(settings.daily_limit - sent_today, 0)

    if not settings.is_live:
        status = "test"
    elif weekend:
        status = "weekend"
    elif not in_window:
        status = "before_window" if local.time() < settings.send_from else "after_window"
    elif not queued:
        status = "idle"
    elif not daily_left:
        status = "limit"
    else:
        status = "sending"

    return {
        "status": status,
        "mode": settings.mode,
        "send_from": _format_time(settings.send_from),
        "send_to": _format_time(settings.send_to),
        "send_weekends": settings.send_weekends,
        "run_time": _format_time(settings.run_time),
        "daily_limit": settings.daily_limit,
        "sent_today": sent_today,
        "daily_left": daily_left,
        "queued": queued,
        "finish_date": queue_finish_date(settings, queued, daily_left, now),
        "last_run_date": settings.last_run_date.isoformat() if settings.last_run_date else None,
        "last_scan_at": settings.last_scan_at.isoformat() if settings.last_scan_at else None,
    }


@xframe_options_exempt
@require_GET
@auth_required
def process_stages(request: AuthorizedRequest):
    """Funnels and stages of every smart process, for the settings page (loaded on demand: many calls)."""
    try:
        return JsonResponse({"processes": smart_process_pipelines(request.bitrix24_account)})
    except Exception as error:  # noqa: BLE001
        return JsonResponse({"error": str(error)[:300]}, status=HTTPStatus.BAD_GATEWAY)


@xframe_options_exempt
@require_GET
@auth_required
def reminders_today(request: AuthorizedRequest):
    """The first screen: what happened today, what needs a person, whether the bot is writing."""
    member_id = request.bitrix24_account.member_id
    settings = ReminderSettings.for_member(member_id)
    now = timezone.now()
    today = timezone.localdate(now)
    clients = ColdClient.objects.filter(member_id=member_id)
    logs = ReminderLog.objects.filter(member_id=member_id, created_at_utc__date=today)
    sent_today = logs.filter(status__in=(ReminderLog.Status.SENT, ReminderLog.Status.TEST)).count()
    awaiting = _awaiting_hand_over(clients).order_by("-replied_at")
    # an error that a later successful send has made good is history, not a to-do
    recovered = logs.filter(status=ReminderLog.Status.SENT).values_list("contact_id", flat=True)
    errors = logs.filter(status=ReminderLog.Status.ERROR).exclude(contact_id__in=recovered)

    return JsonResponse({
        "counts": {
            "undecided": clients.filter(decision=ColdClient.Decision.NEW).count(),
            "sent_today": logs.filter(status=ReminderLog.Status.SENT).count(),
            "test_today": logs.filter(status=ReminderLog.Status.TEST).count(),
            "replied_today": clients.filter(replied_at__date=today).count(),
            "awaiting_hand_over": awaiting.count(),
            "errors_today": errors.count(),
            "undelivered": clients.filter(decision=ColdClient.Decision.UNDELIVERED).count(),
        },
        "replies": [_serialize_cold(item) for item in awaiting[:20]],
        "errors": [_serialize_log(log) for log in errors[:20]],
        "state": bot_state(settings, sent_today, clients.filter(decision=ColdClient.Decision.QUEUED).count(), now),
        "stages_selected": bool(settings.work_stages),
    })


def _send_delay(settings: ReminderSettings) -> int:
    # without the queue nothing can fire later; a dry run has nothing to take back
    return SEND_DELAY_SECONDS if settings.is_live and config.queue_enabled else 0


def _start_run(member_id: str, delay: int = 0) -> dict:
    if config.queue_enabled:
        from reminders.tasks import run_reminders_task

        run_reminders_task.apply_async((member_id,), countdown=delay + 5 if delay else 0)
        return {"status": "queued", "delay": delay}

    return {"status": "done", **run_reminders(member_id)}


@xframe_options_exempt
@csrf_exempt
@require_POST
@auth_required
def reminder_run(request: AuthorizedRequest):
    if forbidden := _forbid_non_admin(request):
        return forbidden

    return JsonResponse(_start_run(request.bitrix24_account.member_id))


def silence_buckets(days: int) -> list:
    """Groups by how long the client has been silent: [(key, from days, to days or None)]."""
    start = max(days, 0)
    edges = [("month", 30), ("quarter", 90), ("year", 365)]
    buckets = []

    for key, end in edges:
        if start < end:
            buckets.append((key, start, end))
            start = end

    buckets.append(("older", start, None))
    return buckets


def _decimal(value) -> Decimal | None:
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _date(value):
    try:
        return timezone.make_aware(datetime.strptime(str(value), "%Y-%m-%d")) if value else None
    except ValueError:
        return None


def _filter_cold(queryset, filters: dict, days: int, with_bucket: bool = True):
    """The screen's filters; the same ones select clients for a decision on all of them."""
    now = timezone.now()
    decision = filters.get("decision") or ColdClient.Decision.NEW
    replied = filters.get("reply") == "yes"

    if replied:
        queryset = queryset.exclude(replied_at=None)

    # a client who refused is on the stop list, not among the sent ones, but still replied
    if decision in ColdClient.Decision.values and not (replied and decision == ColdClient.Decision.SENT):
        queryset = queryset.filter(decision=decision)

    if with_bucket and filters.get("bucket"):
        for key, start, end in silence_buckets(days):
            if key == filters["bucket"]:
                queryset = queryset.filter(last_communication_at__lte=now - timedelta(days=start))

                if end is not None:
                    queryset = queryset.filter(last_communication_at__gt=now - timedelta(days=end))

    channel = filters.get("channel")

    if channel == "none":
        queryset = queryset.filter(channel="")
    elif channel == "any":
        queryset = queryset.exclude(channel="")
    elif channel:
        queryset = queryset.filter(channel=channel)

    if str(filters.get("manager") or "").isdigit():
        queryset = queryset.filter(manager_id=int(filters["manager"]))

    if filters.get("source"):
        queryset = queryset.filter(source_id=filters["source"])

    if (amount_min := _decimal(filters.get("amount_min"))) is not None:
        queryset = queryset.filter(deal_amount__gte=amount_min)

    if (amount_max := _decimal(filters.get("amount_max"))) is not None:
        queryset = queryset.filter(deal_amount__lte=amount_max)

    if created_from := _date(filters.get("created_from")):
        queryset = queryset.filter(deal_created_at__gte=created_from)

    if created_to := _date(filters.get("created_to")):
        queryset = queryset.filter(deal_created_at__lt=created_to + timedelta(days=1))

    return queryset


COLD_SORT_FIELDS = {
    "amount": "deal_amount",
    "last_contact": "last_communication_at",
}


def _order_cold(queryset, filters: dict):
    """Sorting chosen from the table header; by default the freshest last contact comes first."""
    field = COLD_SORT_FIELDS.get(str(filters.get("sort") or ""))

    if field is None:
        return queryset.order_by("-last_communication_at", "id")

    if filters.get("order") == "desc":
        field = f"-{field}"

    return queryset.order_by(field, "id")


def _awaiting_hand_over(clients):
    return clients.filter(decision=ColdClient.Decision.SENT, handed_over_at=None).exclude(replied_at=None)


def _cold_result(item: ColdClient) -> str:
    if item.decision == ColdClient.Decision.SENT:
        return short_result(ReminderLog.Status.SENT, channel=item.channel, replied=item.replied_at is not None)

    if item.decision == ColdClient.Decision.UNDELIVERED:
        return short_result(ReminderLog.Status.ERROR, item.note, item.channel)

    return ""


def _serialize_cold(item: ColdClient) -> dict:
    return {
        "id": item.pk,
        "contact_id": item.contact_id,
        "contact_name": item.contact_name,
        "deal_id": item.deal_id,
        "deal_title": item.deal_title,
        "deal_amount": float(item.deal_amount),
        "deal_currency": item.deal_currency,
        "deal_created_at": item.deal_created_at.isoformat() if item.deal_created_at else None,
        "source_name": item.source_name,
        "manager_name": item.manager_name,
        "last_communication_at": item.last_communication_at.isoformat(),
        "channel": item.channel,
        "decision": item.decision,
        "note": item.note,
        "result": _cold_result(item),
        "sent_at": item.sent_at.isoformat() if item.sent_at else None,
        "send_after": item.send_after.isoformat() if item.send_after else None,
        "replied_at": item.replied_at.isoformat() if item.replied_at else None,
        "reply_text": item.reply_text,
        "handed_over_at": item.handed_over_at.isoformat() if item.handed_over_at else None,
    }


@xframe_options_exempt
@require_GET
@auth_required
def cold_clients(request: AuthorizedRequest):
    member_id = request.bitrix24_account.member_id
    settings = ReminderSettings.for_member(member_id)
    days = settings.days_without_contact
    clients = ColdClient.objects.filter(member_id=member_id)
    filters = request.GET.dict()
    filtered = _order_cold(_filter_cold(clients, filters, days), filters)

    try:
        page = max(int(filters.get("page", 1)), 1)
    except ValueError:
        page = 1

    start = (page - 1) * COLD_PAGE_SIZE
    now = timezone.now()
    in_buckets = _filter_cold(clients, filters, days, with_bucket=False)
    undecided = clients.filter(decision=ColdClient.Decision.NEW)
    queued = clients.filter(decision=ColdClient.Decision.QUEUED).count()
    pending = clients.filter(decision=ColdClient.Decision.QUEUED, send_after__gt=now)
    pending_until = pending.aggregate(until=Max("send_after"))["until"]
    buckets = []

    for key, bucket_start, bucket_end in silence_buckets(days):
        bucket = in_buckets.filter(last_communication_at__lte=now - timedelta(days=bucket_start))

        if bucket_end is not None:
            bucket = bucket.filter(last_communication_at__gt=now - timedelta(days=bucket_end))

        buckets.append({"key": key, "from": bucket_start, "to": bucket_end, "count": bucket.count()})

    return JsonResponse({
        "items": [_serialize_cold(item) for item in filtered[start:start + COLD_PAGE_SIZE]],
        "total": filtered.count(),
        "page": page,
        "page_size": COLD_PAGE_SIZE,
        "buckets": buckets,
        "summary": {
            "undecided": undecided.count(),
            "reachable": undecided.exclude(channel="").count(),
            "no_channel": undecided.filter(channel="").count(),
            "queued": queued,
            "queue_days": ceil(queued / settings.daily_limit),
            "excluded": clients.filter(decision=ColdClient.Decision.EXCLUDED).count(),
            "undelivered": clients.filter(decision=ColdClient.Decision.UNDELIVERED).count(),
            "sent": clients.filter(decision=ColdClient.Decision.SENT).count(),
            "replied": clients.exclude(replied_at=None).count(),
            "awaiting_hand_over": _awaiting_hand_over(clients).count(),
            "pending": pending.count(),
            "pending_until": pending_until.isoformat() if pending_until else None,
        },
        "managers": [
            {"id": manager_id, "name": name}
            for manager_id, name in clients.exclude(manager_id=None).order_by("manager_name")
            .values_list("manager_id", "manager_name").distinct()
        ],
        "sources": [
            {"id": source_id, "name": name}
            for source_id, name in clients.exclude(source_id="").order_by("source_name")
            .values_list("source_id", "source_name").distinct()
        ],
        "last_scan_at": settings.last_scan_at.isoformat() if settings.last_scan_at else None,
        "stages_selected": bool(settings.work_stages),
    })


def _target_clients(member_id: str, data: dict, settings: ReminderSettings, decisions=OPEN_DECISIONS):
    """Clients an action is about: ticked ids, the screen's filters or sends that can still be cancelled."""
    clients = ColdClient.objects.filter(member_id=member_id, decision__in=decisions)

    if data.get("pending") is True:
        return clients.filter(decision=ColdClient.Decision.QUEUED, send_after__gt=timezone.now())

    if isinstance(data.get("filters"), dict):
        return _filter_cold(clients, data["filters"], settings.days_without_contact)

    if isinstance(data.get("ids"), list) and data["ids"]:
        return clients.filter(pk__in=[item for item in data["ids"] if isinstance(item, int)])

    return None


def _load_request(request: AuthorizedRequest) -> dict | None:
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return None

    return data if isinstance(data, dict) else None


def _is_outside_window(settings: ReminderSettings) -> bool:
    return settings.is_live and not in_send_window(settings)


def queue_finish_date(settings: ReminderSettings, count: int, daily_left: int, now=None):
    """The day the last of `count` queued clients is written to: `daily_left` today while the
    window is still open, then `daily_limit` on every sending day."""
    if count <= 0:
        return None

    local = timezone.localtime(now)
    day = local.date()
    today_open = local.time() <= settings.send_to and (settings.send_weekends or local.weekday() < 5)
    remaining = count - (daily_left if today_open else 0)

    while remaining > 0:
        day += timedelta(days=1)

        if day.weekday() >= 5 and not settings.send_weekends:
            continue

        remaining -= max(settings.daily_limit, 1)

    return day.isoformat()


@xframe_options_exempt
@csrf_exempt
@require_POST
@auth_required
def cold_preview(request: AuthorizedRequest):
    """What the send button is about to do: shown before anything goes out."""
    if forbidden := _forbid_non_admin(request):
        return forbidden

    member_id = request.bitrix24_account.member_id
    settings = ReminderSettings.for_member(member_id)
    data = _load_request(request)
    clients = None if data is None else _target_clients(member_id, data, settings)

    if clients is None:
        return JsonResponse({"error": "Не выбраны клиенты"}, status=HTTPStatus.BAD_REQUEST)

    account = get_master_account(member_id)

    if account is None:
        return JsonResponse({"error": "Приложение не установлено или токен администратора неактивен"}, status=HTTPStatus.BAD_REQUEST)

    clients = clients.exclude(decision=ColdClient.Decision.EXCLUDED)
    sendable = clients.exclude(channel="")
    run = ReminderRun(account, settings)
    first = sendable.first()

    try:
        sample = run.preview(first) if first else None
    except Exception:  # noqa: BLE001 - the window still shows who is going to get the message
        sample = None

    return JsonResponse({
        "count": sendable.count(),
        "no_channel": clients.filter(channel="").count(),
        "channels": sorted(set(sendable.values_list("channel", flat=True))),
        "managers": sorted(set(sendable.exclude(manager_name="").values_list("manager_name", flat=True))),
        "mode": settings.mode,
        "delay_seconds": _send_delay(settings),
        "outside_window": _is_outside_window(settings),
        "send_from": _format_time(settings.send_from),
        "send_to": _format_time(settings.send_to),
        "daily_limit": settings.daily_limit,
        "daily_left": (daily_left := max(settings.daily_limit - run._sent_today(), 0)),
        "finish_date": queue_finish_date(settings, sendable.count(), daily_left),
        "sample": sample,
    })


@xframe_options_exempt
@csrf_exempt
@require_POST
@auth_required
def cold_decide(request: AuthorizedRequest):
    if forbidden := _forbid_non_admin(request):
        return forbidden

    member_id = request.bitrix24_account.member_id
    settings = ReminderSettings.for_member(member_id)
    data = _load_request(request)

    if data is None:
        return JsonResponse({"error": "Неверный запрос"}, status=HTTPStatus.BAD_REQUEST)

    decision = data.get("decision")

    if decision not in OPEN_DECISIONS:
        return JsonResponse({"error": "Неизвестное решение"}, status=HTTPStatus.BAD_REQUEST)

    # the stop list also takes clients who have already got a reminder
    decisions = (*OPEN_DECISIONS, ColdClient.Decision.SENT) if decision == ColdClient.Decision.EXCLUDED else OPEN_DECISIONS
    clients = _target_clients(member_id, data, settings, decisions)

    if clients is None:
        return JsonResponse({"error": "Не выбраны клиенты"}, status=HTTPStatus.BAD_REQUEST)

    skipped = 0
    delay = 0
    send_after = None

    if decision == ColdClient.Decision.QUEUED:
        # the stop list holds until the admin takes a client off it
        clients = clients.exclude(decision=ColdClient.Decision.EXCLUDED)
        # nothing can be sent without a chat
        skipped = clients.filter(channel="").count()
        clients = clients.exclude(channel="")
        delay = _send_delay(settings)
        send_after = timezone.now() + timedelta(seconds=delay) if delay else None

    updated = clients.update(decision=decision, note="", send_after=send_after, updated_at_utc=timezone.now())
    response = {"updated": updated, "skipped_no_channel": skipped}

    # the admin's click is the go-ahead: the queue does not wait for the daily run
    if decision == ColdClient.Decision.QUEUED and updated:
        response["run"] = _start_run(member_id, delay)
        response["outside_window"] = _is_outside_window(settings)

    return JsonResponse(response)


@xframe_options_exempt
@csrf_exempt
@require_POST
@auth_required
def cold_hand_over(request: AuthorizedRequest):
    """The admin passes clients who replied on to their managers."""
    if forbidden := _forbid_non_admin(request):
        return forbidden

    member_id = request.bitrix24_account.member_id
    data = _load_request(request)
    ids = data.get("ids") if data else None

    if not isinstance(ids, list) or not ids:
        return JsonResponse({"error": "Не выбраны клиенты"}, status=HTTPStatus.BAD_REQUEST)

    account = get_master_account(member_id)

    if account is None:
        return JsonResponse({"error": "Приложение не установлено или токен администратора неактивен"}, status=HTTPStatus.BAD_REQUEST)

    run = ReminderRun(account, ReminderSettings.for_member(member_id))
    clients = _awaiting_hand_over(ColdClient.objects.filter(member_id=member_id, pk__in=[item for item in ids if isinstance(item, int)]))
    handed = [run.hand_over(client) for client in clients]

    return JsonResponse({"handed": sum(handed), "failed": len(handed) - sum(handed)})


@xframe_options_exempt
@csrf_exempt
@require_POST
@auth_required
def cold_close(request: AuthorizedRequest):
    """The admin closes the deals of the chosen clients as lost; they leave the bot for good."""
    if forbidden := _forbid_non_admin(request):
        return forbidden

    member_id = request.bitrix24_account.member_id
    data = _load_request(request)
    ids = data.get("ids") if data else None

    if not isinstance(ids, list) or not ids:
        return JsonResponse({"error": "Не выбраны клиенты"}, status=HTTPStatus.BAD_REQUEST)

    account = get_master_account(member_id)

    if account is None:
        return JsonResponse({"error": "Приложение не установлено или токен администратора неактивен"}, status=HTTPStatus.BAD_REQUEST)

    run = ReminderRun(account, ReminderSettings.for_member(member_id))
    clients = list(ColdClient.objects.filter(member_id=member_id, pk__in=[item for item in ids if isinstance(item, int)]))
    closed = 0

    for client in clients:
        try:
            closed += bool(run.close_deal(client))
        except Exception as error:  # noqa: BLE001 - one deal must not stop the others
            logger.error("Closing a deal failed", context={"deal_id": client.deal_id, "error": str(error)})

    return JsonResponse({"closed": closed, "failed": len(clients) - closed})


@xframe_options_exempt
@csrf_exempt
@require_POST
@auth_required
def cold_scan(request: AuthorizedRequest):
    if forbidden := _forbid_non_admin(request):
        return forbidden

    member_id = request.bitrix24_account.member_id

    if not ReminderSettings.for_member(member_id).work_stages:
        return JsonResponse({"error": "Выберите в настройках стадии, с которыми работает бот"}, status=HTTPStatus.BAD_REQUEST)

    if config.queue_enabled:
        from reminders.tasks import scan_cold_clients_task

        scan_cold_clients_task.delay(member_id)
        return JsonResponse({"status": "queued"})

    return JsonResponse({"status": "done", **scan_cold_clients(member_id)})
