"""
"Cold client" reminders.

A scan finds clients whose open deals all sit on the selected work stages and
whose last communication (LAST_COMMUNICATION_TIME, kept by Bitrix24 for calls,
e-mails and open line chats; the deal's creation date when it is empty) is older
than `days_without_contact`. A portal may hold years of such clients, so the
scan only fills a list: an admin decides who is written to and who is not.

A run (daily, or by the send button) scans and works through the queue up to the daily limit,
writing the template into the client's latest Telegram/MAX chat. Each client is
checked again right before sending. A client who wrote last and got no answer
is not written to; the reason stays in the log.

After a reminder the client's chat is watched: a reply is shown on the screen and
handed to the manager, and a refusal puts the client on the stop list.
"""

import random
import re
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from b24pysdk import Config as B24Config

from bitrix_auth.models import Bitrix24Account
from reminders.bitrix import call, call_batch, list_all
from reminders.models import ColdClient, ReminderLog, ReminderSettings

__all__ = [
    "ReminderRun",
    "RunResult",
    "check_replies",
    "client_replies",
    "deal_pipelines",
    "get_master_account",
    "in_send_window",
    "is_stop_reply",
    "run_reminders",
    "scan_cold_clients",
]

OWNER_TYPE_DEAL = 2
OWNER_TYPE_CONTACT = 3
TODO_PROVIDER = "CRM_TODO"
SCAN_FRESH = timedelta(minutes=60)  # a run started by a button reuses a list this young
# with `auto_new`, only clients this close to the threshold are queued by themselves
AUTO_NEW_WINDOW_DAYS = 7
# a pause between messages: a burst of equal texts looks like spam to the messengers
SEND_PAUSE_SECONDS = (20, 60)
REPLY_MESSAGES = 30
# a client who wrote last and got no answer within this time is still waiting; older than
# that, the conversation is simply over and a reminder is in order
UNANSWERED_GRACE = timedelta(days=3)
# the open line posts the privacy consent as if the client wrote it
CONSENT_PREFIX = "Продолжая общение в этом чате"
# Wazzup reports a failed delivery as a message in the client's name
WAZZUP_ERROR_MARK = "=== SYSTEM WZ ==="
FAILED_CHAT_MEMORY = timedelta(days=7)  # a chat the messenger refused is left alone this long
REPLY_TODO_TITLE = "Ответить клиенту"
STOP_PHRASES = re.compile(
    r"не\s*актуальн|не\s*интерес|не\s*нужн|не\s*надо|не\s*пиши|не\s*беспоко|"
    r"отпиши|удалите|отказ|передумал|уже\s+(купил|заказал|нашл)|\bстоп\b",
    re.IGNORECASE,
)
# a refusal with one of these in it may be "not now": the admin decides, the bot does not close the deal
LATER_PHRASES = re.compile(
    r"\bпока\b|позже|потом|через\s|перезвон|позвон|напишите|напомните|не\s*сейчас|отлож|подожд|\bдо\s|после\s",
    re.IGNORECASE,
)
DEAD_CHAT = "Чат не работает"  # the client never wrote there and the messenger has only returned errors
DEAD_CHAT_MESSAGES = 50
NO_CHANNEL = "Нет канала: клиент не писал в Telegram или MAX на разрешённых линиях"
SCANNED_FIELDS = (
    "contact_name", "deal_id", "deal_title", "deal_amount", "deal_currency", "deal_created_at", "source_id",
    "source_name", "manager_id", "manager_name", "last_communication_at", "channel", "chat_id", "updated_at_utc",
)
CHANNEL_TITLES = {"telegram": "Telegram", "max": "MAX", "whatsapp": "WhatsApp", "wazzup": "Wazzup"}

logger = B24Config().logger


@dataclass
class RunResult:
    run_id: uuid.UUID = field(default_factory=uuid.uuid4)
    found: int = 0
    candidates: int = 0
    sent: int = 0
    test: int = 0
    skipped: int = 0
    errors: int = 0
    outside_window: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "run_id": str(self.run_id),
            "found": self.found,
            "candidates": self.candidates,
            "sent": self.sent,
            "test": self.test,
            "skipped": self.skipped,
            "errors": self.errors,
            "outside_window": self.outside_window,
        }


def get_master_account(member_id: Optional[str] = None) -> Optional[Bitrix24Account]:
    """The account of the admin who installed the app: its token is used for background runs."""
    accounts = Bitrix24Account.objects.filter(is_master_account=True, status=Bitrix24Account.Status.ACTIVE)

    if member_id:
        accounts = accounts.filter(member_id=member_id)

    return accounts.order_by("-updated_at_utc").first()


def classify_connector(connector_id: str) -> Optional[str]:
    """Map an open line connector id (native or Wazzup) to a channel we may write to."""
    connector = (connector_id or "").lower()

    # Wazzup, OLChat, Twilio, Edna: every WhatsApp connector; the line filter in the
    # settings decides whether the bot may write there
    if "whatsapp" in connector or "wa_" in connector:
        return "whatsapp"

    if "max" in connector:
        return "max"

    if "telegram" in connector or connector.startswith("tg") or "_tg" in connector:
        return "telegram"

    # the old single Wazzup connector serves every messenger at once; it is allowed
    # only on the open lines picked in the settings
    if connector == "wazzup":
        return "wazzup"

    return None


def deal_pipelines(account: Bitrix24Account) -> List[Dict[str, Any]]:
    """Deal pipelines with their stages in funnel order: [{id, name, stages: [{id, name, sort}]}]."""
    categories = (call(account, "crm.category.list", {"entityTypeId": 2}) or {}).get("categories") or []
    pipelines = []

    for category in categories:
        category_id = int(category["id"])
        entity_id = "DEAL_STAGE" if category_id == 0 else f"DEAL_STAGE_{category_id}"
        stages = call(account, "crm.status.list", {"filter": {"ENTITY_ID": entity_id}, "order": {"SORT": "ASC"}}) or []
        pipelines.append({
            "id": category_id,
            "name": category.get("name") or "",
            "stages": [{"id": stage["STATUS_ID"], "name": stage["NAME"], "sort": int(stage["SORT"])} for stage in stages],
        })

    return pipelines


def in_work_stages(open_deals: List[Dict[str, Any]], work_stages: Iterable[str]) -> bool:
    """Every open deal sits on a work stage: a deal further down means the client is in progress."""
    stages = set(work_stages)
    return bool(open_deals) and all(deal.get("STAGE_ID") in stages for deal in open_deals)


def busy_deals(account: Bitrix24Account, type_ids: Iterable[int], deal_ids: Optional[Iterable[int]] = None) -> set[int]:
    """
    Deals with an element of one of the smart processes: production, warehouse,
    accounting and the like mean the client is in progress whatever the deal stage says.
    With `deal_ids` only those deals are asked about (one call per 50 ids per process).
    """
    busy: set[int] = set()
    ids = None if deal_ids is None else sorted({int(deal_id) for deal_id in deal_ids})

    if ids is not None and not ids:
        return busy

    for type_id in type_ids:
        chunks = [None] if ids is None else [ids[i:i + 50] for i in range(0, len(ids), 50)]

        for chunk in chunks:
            params = {"entityTypeId": int(type_id), "select": ["id", "parentId2"], "filter": {"!parentId2": None}}

            if chunk is not None:
                params["filter"] = {"parentId2": chunk}

            for item in list_all(account, "crm.item.list", params):
                if item.get("parentId2"):
                    busy.add(int(item["parentId2"]))

    return busy


def deals_on_process_stages(account: Bitrix24Account, stage_keys: Iterable[str], deal_ids: Optional[Iterable[int]] = None) -> set[int]:
    """
    Deals whose smart process element stands on one of the stages, keys as
    "entityTypeId:STAGE_ID" (the sales department process has its own funnel: a
    deal is cold only while its element waits on "quote sent", say).
    """
    wanted: Dict[int, set[str]] = defaultdict(set)

    for key in stage_keys:
        type_id, _, stage_id = str(key).partition(":")

        if type_id.isdigit() and stage_id:
            wanted[int(type_id)].add(stage_id)

    matching: set[int] = set()
    ids = None if deal_ids is None else sorted({int(deal_id) for deal_id in deal_ids})

    if not wanted or (ids is not None and not ids):
        return matching

    for type_id, stages in wanted.items():
        chunks = [None] if ids is None else [ids[i:i + 50] for i in range(0, len(ids), 50)]

        for chunk in chunks:
            params = {"entityTypeId": type_id, "select": ["id", "parentId2", "stageId"], "filter": {"!parentId2": None}}

            if chunk is not None:
                params["filter"] = {"parentId2": chunk}

            for item in list_all(account, "crm.item.list", params):
                if item.get("parentId2") and item.get("stageId") in stages:
                    matching.add(int(item["parentId2"]))

    return matching


def smart_process_pipelines(account: Bitrix24Account) -> List[Dict[str, Any]]:
    """Smart processes with their funnels and stages: [{id, title, categories: [{id, name, stages: [{id, name}]}]}]."""
    pipelines = []

    for process in smart_process_types(account):
        categories = (call(account, "crm.category.list", {"entityTypeId": process["id"]}) or {}).get("categories") or []
        funnels = []

        for category in categories:
            entity_id = f"DYNAMIC_{process['id']}_STAGE_{category['id']}"
            stages = call(account, "crm.status.list", {"filter": {"ENTITY_ID": entity_id}, "order": {"SORT": "ASC"}}) or []
            funnels.append({
                "id": int(category["id"]),
                "name": category.get("name") or str(category["id"]),
                "stages": [{"id": f"{process['id']}:{stage['STATUS_ID']}", "name": stage.get("NAME") or stage["STATUS_ID"]} for stage in stages],
            })

        pipelines.append({**process, "categories": funnels})

    return pipelines


def lost_stage(account: Bitrix24Account, entity_id: str) -> Optional[str]:
    """
    The "lost" stage of a funnel (entity "DEAL_STAGE_37", "DYNAMIC_1038_STAGE_13"): the one
    the portal marks as a failure, preferring the plain LOSE/FAIL one over a complaint stage.
    """
    stages = call(account, "crm.status.list", {"filter": {"ENTITY_ID": entity_id}, "order": {"SORT": "ASC"}}) or []
    failures = [
        stage for stage in stages
        if stage.get("SEMANTICS") == "F" or (stage.get("EXTRA") or {}).get("SEMANTICS") in ("F", "failure")
    ]
    plain = [stage for stage in failures if str(stage.get("STATUS_ID", "")).endswith((":LOSE", ":FAIL"))]
    chosen = plain or failures
    return chosen[0]["STATUS_ID"] if chosen else None


def smart_process_types(account: Bitrix24Account) -> List[Dict[str, Any]]:
    """Smart processes of the portal for the settings page: [{id, title}]."""
    types = (call(account, "crm.type.list", {}) or {}).get("types") or []
    return [{"id": int(item["entityTypeId"]), "title": item.get("title") or str(item["entityTypeId"])} for item in types]


def in_send_window(settings: ReminderSettings, moment: Optional[datetime] = None) -> bool:
    """Clients are written to only in the portal's working hours."""
    local = timezone.localtime(moment)

    if local.weekday() >= 5 and not settings.send_weekends:
        return False

    return settings.send_from <= local.time().replace(second=0, microsecond=0) <= settings.send_to


def is_stop_reply(text: str) -> bool:
    """A reply that asks not to be written to. A false match only costs one client, a miss annoys one."""
    return bool(STOP_PHRASES.search(text or ""))


def is_final_refusal(text: str) -> bool:
    """A refusal without a "later" in it: the deal may be closed on the client's word alone."""
    return is_stop_reply(text) and not LATER_PHRASES.search(text or "")


def delivery_errors(dialog: Dict[str, Any], since: datetime) -> List[str]:
    """Wazzup's delivery failures posted into the chat after `since`: the error texts."""
    errors = []

    for message in dialog.get("messages") or []:
        text = message.get("text") or ""
        sent = _parse_dt(message.get("date"))

        if WAZZUP_ERROR_MARK in text and sent and sent > since:
            errors.append(text.split(WAZZUP_ERROR_MARK, 1)[1].strip() or "неизвестная ошибка")

    return errors


def is_dead_chat(dialog: Dict[str, Any]) -> bool:
    """
    A chat a manager once opened by the phone number and the messenger never delivered
    into: Wazzup's errors are there, a word from the client is not. Writing there again
    only earns one more error.
    """
    clients = {int(user["id"]) for user in dialog.get("users") or [] if user.get("connector")}
    errors = False

    for message in dialog.get("messages") or []:
        text = message.get("text") or ""

        if WAZZUP_ERROR_MARK in text:
            errors = True
        elif int(message.get("author_id") or 0) in clients and not text.startswith(CONSENT_PREFIX):
            return False

    return errors


def short_result(status: str, reason: str = "", channel: str = "", replied: bool = False, failed_channel: str = "") -> str:
    """The outcome of a message in a few words, for the tables: the full reason stays next to it."""
    title = CHANNEL_TITLES.get(channel, channel) or "мессенджер"

    if status == ReminderLog.Status.SENT:
        if replied:
            return "Доставлено, клиент ответил"

        if failed_channel and failed_channel != channel:
            return f"Доставлено через {title}, {CHANNEL_TITLES.get(failed_channel, failed_channel)} отказал"

        return "Доставлено"

    if status == ReminderLog.Status.TEST:
        return "Тест: не отправлялось"

    if status == ReminderLog.Status.CLOSED:
        return "Сделка закрыта по ответу клиента" if "по ответу клиента" in reason else "Сделка закрыта"

    if reason.startswith(DEAD_CHAT):
        return f"Не доставлено: у клиента нет {title} на этом номере"

    if status == ReminderLog.Status.ERROR or reason.startswith("Не доставлено"):
        if "канал коммуникации не настроен" in reason:
            return "Не доставлено: старый чат, канал отключён"

        if "не можете отправлять сообщения" in reason:
            return "Не доставлено: Битрикс не дал написать в чат"

        return f"Не доставлено: {title} отклонил сообщение"

    if reason == NO_CHANNEL:
        return "Нет чата: только телефон"

    if "Последним писал клиент" in reason:
        return "Не отправлено: клиент ждёт ответа менеджера"

    if "уже вышел на связь" in reason:
        return "Не отправлено: клиент уже на связи"

    if "в работе" in reason:
        return "Не отправлено: клиент в работе"

    return ""


def client_replies(dialog: Dict[str, Any], since: datetime) -> List[str]:
    """Texts the client wrote into the chat after `since`, oldest first; Wazzup's error reports are not replies."""
    clients = {int(user["id"]) for user in dialog.get("users") or [] if user.get("connector")}
    replies = []

    for message in dialog.get("messages") or []:
        sent = _parse_dt(message.get("date"))
        text = message.get("text") or ""

        if int(message.get("author_id") or 0) in clients and sent and sent > since and WAZZUP_ERROR_MARK not in text:
            replies.append((sent, text))

    # BB-codes of the client's text must not turn into links in the portal
    return [re.sub(r"\[/?[^\]]*\]", "", text).strip() for _, text in sorted(replies, key=lambda reply: reply[0])]


def _parse_amount(value: Any) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except InvalidOperation:
        return Decimal(0)


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None

    parsed = parse_datetime(str(value))

    if parsed and timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)

    return parsed


def _parse_b24_time(value: Any) -> Optional[datetime]:
    """LAST_COMMUNICATION_TIME comes as "27.10.2026 18:58:46" in the portal's time zone."""
    if not value:
        return None

    try:
        return timezone.make_aware(datetime.strptime(str(value), "%d.%m.%Y %H:%M:%S"))
    except ValueError:
        return _parse_dt(value)


AUTO_DEAL_TITLE = re.compile(r"\s-\s(Открытая линия|Open Channel)", re.IGNORECASE)


def _deal_phrase(open_deals: List[Dict[str, Any]]) -> str:
    """ по «Title» for the newest open deal; titles generated by open lines are not shown to clients."""
    for deal in open_deals:
        title = (deal.get("TITLE") or "").strip()

        if title and not AUTO_DEAL_TITLE.search(title):
            return f" по «{title}»"

    return ""


def _full_name(item: Dict[str, Any]) -> str:
    return " ".join(part for part in (item.get("NAME"), item.get("LAST_NAME")) if part).strip()


def render_template(template: str, values: Dict[str, str]) -> str:
    """Fill {placeholders}; a missing name drops the leading "{имя}, " politely."""
    text = template

    if not values.get("имя"):
        text = re.sub(r"\{имя\},?\s*", "", text)
        text = text[:1].upper() + text[1:]

    if not values.get("менеджер"):
        text = re.sub(r"\{менеджер\}\s+из\s+", "", text)

    for key, value in values.items():
        text = text.replace("{" + key + "}", value or "")

    return re.sub(r"\s{2,}", " ", text).strip()


class ReminderRun:
    def __init__(self, account: Bitrix24Account, settings: ReminderSettings):
        self.account = account
        self.settings = settings
        self.result = RunResult()
        self.now = timezone.now()
        self.cutoff = self.now - timedelta(days=settings.days_without_contact)
        # 0 days is for testing: a sent reminder still has to wait for its reply
        self.watch_from = self.now - timedelta(days=max(settings.days_without_contact, 1))
        self._users: Dict[int, str] = {}

    # ---- selection -------------------------------------------------------

    def scan(self) -> int:
        """Refresh the list of cold clients; decisions already made are kept."""
        work_stages = self.settings.work_stages or []

        if not work_stages:
            return 0

        deals_by_contact: Dict[int, List[Dict[str, Any]]] = defaultdict(list)

        for deal in list_all(self.account, "crm.deal.list", {
            "filter": {"CLOSED": "N"},
            "select": ["ID", "TITLE", "STAGE_ID", "CONTACT_ID", "OPPORTUNITY", "CURRENCY_ID", "SOURCE_ID", "DATE_CREATE"],
            "order": {"ID": "DESC"},
        }):
            if int(deal.get("CONTACT_ID") or 0):
                deals_by_contact[int(deal["CONTACT_ID"])].append(deal)

        waiting = {
            contact_id: deals for contact_id, deals in deals_by_contact.items()
            if in_work_stages(deals, work_stages)
        }
        # a deal with production, warehouse or another process attached is in progress
        busy = busy_deals(self.account, self.settings.busy_smart_processes or [])
        waiting = {
            contact_id: deals for contact_id, deals in waiting.items()
            if not any(int(deal["ID"]) in busy for deal in deals)
        }

        # the sales process has its own funnel: only its chosen stages count as cold
        if self.settings.process_stages:
            on_stage = deals_on_process_stages(self.account, self.settings.process_stages)
            waiting = {
                contact_id: deals for contact_id, deals in waiting.items()
                if any(int(deal["ID"]) in on_stage for deal in deals)
            }
        contacts = call_batch(self.account, {
            f"k{contact_id}": ("crm.contact.get", {"id": contact_id}) for contact_id in waiting
        })
        # a failed read says nothing about the client: their row must survive this scan
        unread = {contact_id for contact_id in waiting if not contacts.get(f"k{contact_id}")}
        cold: Dict[int, tuple] = {}

        for contact_id, deals in waiting.items():
            contact = contacts.get(f"k{contact_id}")

            if not contact:
                continue

            last = _parse_b24_time(contact.get("LAST_COMMUNICATION_TIME")) or _parse_dt(deals[0].get("DATE_CREATE"))

            if last and last <= self.cutoff:
                cold[contact_id] = (contact, deals[0], last)

        chats = call_batch(self.account, {
            f"k{contact_id}": ("imopenlines.crm.chat.get", {
                "CRM_ENTITY_TYPE": "CONTACT",
                "CRM_ENTITY": contact_id,
                "ACTIVE_ONLY": "N",
            })
            for contact_id in cold
        })
        sources = {
            status["STATUS_ID"]: status["NAME"]
            for status in call(self.account, "crm.status.list", {"filter": {"ENTITY_ID": "SOURCE"}}) or []
        }
        known = {item.contact_id: item for item in ColdClient.objects.filter(member_id=self.account.member_id)}

        for contact_id, (contact, deal, last) in cold.items():
            self._save_cold_client(known.get(contact_id), contact, deal, last, chats.get(f"k{contact_id}"), sources)

        # a sent reminder stays too: a client who replied is no longer cold, and that is the result;
        # a queued one is the admin's decision and is re-checked right before sending
        ColdClient.objects.filter(member_id=self.account.member_id).exclude(
            decision__in=(
                ColdClient.Decision.EXCLUDED, ColdClient.Decision.SENT, ColdClient.Decision.QUEUED, ColdClient.Decision.UNDELIVERED,
            ),
        ).exclude(contact_id__in=set(cold) | unread).delete()

        self.settings.last_scan_at = timezone.now()
        self.settings.save(update_fields=("last_scan_at", "updated_at_utc"))
        self.result.found = len(cold)
        return len(cold)

    def _save_cold_client(
        self,
        item: Optional[ColdClient],
        contact: Dict[str, Any],
        deal: Dict[str, Any],
        last: datetime,
        chats: Optional[List[Dict[str, Any]]],
        sources: Dict[str, str],
    ):
        contact_id = int(contact["ID"])
        is_new = item is None
        if item is None:
            # a run and a manual scan may overlap: the row may have appeared since the list was read
            item, _ = ColdClient.objects.get_or_create(member_id=self.account.member_id, contact_id=contact_id, defaults={
                "deal_id": int(deal["ID"]), "last_communication_at": last,
            })

        decision = item.decision
        manager_id = int(contact.get("ASSIGNED_BY_ID") or 0) or None

        item.contact_name = _full_name(contact)[:255]
        item.deal_id = int(deal["ID"])
        item.deal_title = (deal.get("TITLE") or "")[:255]
        item.deal_amount = _parse_amount(deal.get("OPPORTUNITY"))
        item.deal_currency = deal.get("CURRENCY_ID") or ""
        item.deal_created_at = _parse_dt(deal.get("DATE_CREATE"))
        item.source_id = deal.get("SOURCE_ID") or ""
        item.source_name = sources.get(item.source_id, "")[:255]
        item.manager_id = manager_id
        item.manager_name = self._manager_name(manager_id)[:255] if manager_id else ""
        item.last_communication_at = last

        # None = the read failed, keep the chat we know
        if chats is not None:
            chat = self._pick_chat(contact_id, chats, deal_ids=[int(deal["ID"])])
            item.channel = chat["channel"] if chat else ""
            item.chat_id = int(chat["CHAT_ID"]) if chat else None

        reminded_long_ago = item.decision == ColdClient.Decision.SENT and item.sent_at and item.sent_at <= self.watch_from

        if reminded_long_ago:
            item.decision = ColdClient.Decision.NEW
            item.note = "" if item.replied_at else f"Напоминание от {timezone.localtime(item.sent_at):%d.%m.%Y} без ответа"
            item.sent_at = item.replied_at = item.handed_over_at = None
            item.reply_text = ""

        just_went_cold = last > self.cutoff - timedelta(days=AUTO_NEW_WINDOW_DAYS)

        if self.settings.auto_new and item.decision == ColdClient.Decision.NEW and item.channel and just_went_cold:
            item.decision = ColdClient.Decision.QUEUED

        # an admin's click may land during the scan: only a decision made here overwrites it
        if is_new or item.decision != decision:
            item.save()
        else:
            item.save(update_fields=SCANNED_FIELDS)

    # ---- per contact -----------------------------------------------------

    def _manager_name(self, user_id: int) -> str:
        if user_id not in self._users:
            users = call(self.account, "user.get", {"ID": user_id}) or []
            self._users[user_id] = _full_name(users[0]) if users else ""

        return self._users[user_id]

    def _attempted_recently(self, contact_id: int) -> bool:
        """A failed attempt within a day: the dialog it opened is not the client coming back."""
        return ReminderLog.objects.filter(
            member_id=self.account.member_id,
            contact_id=contact_id,
            status=ReminderLog.Status.ERROR,
            created_at_utc__gt=self.now - timedelta(days=1),
        ).exists()

    def _acted_recently(self, contact_id: int) -> bool:
        """A reminder within the last `days_without_contact` days: wait for the next period."""
        return ReminderLog.objects.filter(
            member_id=self.account.member_id,
            contact_id=contact_id,
            status=ReminderLog.Status.SENT,
            created_at_utc__gt=self.cutoff,
        ).exists()

    def _dialog(self, chat_id: int) -> Dict[str, Any]:
        return call(self.account, "im.dialog.messages.get", {"DIALOG_ID": f"chat{chat_id}", "LIMIT": DEAD_CHAT_MESSAGES}) or {}

    def _client_waits_for_answer(self, chat_id: int, dialog: Optional[Dict[str, Any]] = None) -> bool:
        """
        The newest real message in the client's chat came from the client a few days ago
        and nobody answered: a manager owes them a reply, a reminder would be rude.
        """
        if dialog is None:
            dialog = self._dialog(chat_id)

        clients = {int(user["id"]) for user in dialog.get("users") or [] if user.get("connector")}

        # system messages have no author; the consent text is posted in the client's name
        authored = [
            message for message in dialog.get("messages") or []
            if int(message.get("author_id") or 0) and not (message.get("text") or "").startswith(CONSENT_PREFIX)
        ]

        if not authored:
            return False

        newest = max(authored, key=lambda message: int(message["id"]))

        if int(newest["author_id"]) not in clients:
            return False

        sent = _parse_dt(newest.get("date"))
        return sent is None or sent > self.now - UNANSWERED_GRACE

    def _logged_in_test_today(self, contact_id: int) -> bool:
        return ReminderLog.objects.filter(
            member_id=self.account.member_id,
            contact_id=contact_id,
            status=ReminderLog.Status.TEST,
            created_at_utc__date=timezone.localdate(self.now),
        ).exists()

    def _pick_chat(
        self, contact_id: int, chats: Optional[List[Dict[str, Any]]] = None, deal_ids: Iterable[int] = (),
        exclude: Iterable[int] = (),
    ) -> Optional[Dict[str, Any]]:
        """
        The chat the bot may write to, with the CRM entity it hangs on. A chat that
        came in through a lead stays bound to the lead and the deal it was converted
        to, not to the contact: when the contact has none, the client's deals are tried.
        """
        if chats is None:
            chats = self._crm_chats("CONTACT", contact_id)

        # a chat the messenger refused lately is skipped: another messenger of the client gets its turn
        failed = self._failed_chats(contact_id) | set(exclude)
        chat = self._allowed_chat([{**chat, "owner_type": "CONTACT", "owner_id": contact_id} for chat in chats], failed)

        for deal_id in deal_ids:
            if chat is not None:
                break

            chat = self._allowed_chat([
                {**item, "owner_type": "DEAL", "owner_id": deal_id} for item in self._crm_chats("DEAL", deal_id)
            ], failed)

        return chat

    def _failed_chats(self, contact_id: int) -> set[int]:
        """Chats where the messenger refused a message within FAILED_CHAT_MEMORY."""
        return set(ReminderLog.objects.filter(
            member_id=self.account.member_id,
            contact_id=contact_id,
            status=ReminderLog.Status.ERROR,
            reason__startswith="Не доставлено",
            created_at_utc__gt=self.now - FAILED_CHAT_MEMORY,
        ).exclude(chat_id=None).values_list("chat_id", flat=True))

    def _crm_chats(self, entity_type: str, entity_id: int) -> List[Dict[str, Any]]:
        return call(self.account, "imopenlines.crm.chat.get", {
            "CRM_ENTITY_TYPE": entity_type,
            "CRM_ENTITY": entity_id,
            "ACTIVE_ONLY": "N",
        }) or []

    def _allowed_chat(self, chats: List[Dict[str, Any]], exclude: Iterable[int] = ()) -> Optional[Dict[str, Any]]:
        allowed_lines = {int(line) for line in self.settings.allowed_lines or []}
        excluded = set(exclude)
        allowed = []

        for chat in chats:
            if int(chat.get("CHAT_ID") or 0) in excluded:
                continue

            channel = classify_connector(chat.get("CONNECTOR_ID", ""))

            if channel is None:
                continue

            if allowed_lines:
                if self._chat_line(int(chat["CHAT_ID"])) not in allowed_lines:
                    continue
            elif channel == "wazzup":
                continue

            allowed.append(chat)

        if not allowed:
            return None

        # the chat with the newest id is the one the client used last
        chat = max(allowed, key=lambda item: int(item.get("CHAT_ID") or 0))
        return {**chat, "channel": classify_connector(chat["CONNECTOR_ID"])}

    def _chat_line(self, chat_id: int) -> Optional[int]:
        """Open line id of a chat: its entity id is "connector|line|user|...". """
        dialog = call(self.account, "imopenlines.dialog.get", {"CHAT_ID": chat_id}) or {}
        parts = str(dialog.get("entity_id") or "").split("|")

        return int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None

    def _process_contact(self, contact: Dict[str, Any], last_communication: Optional[datetime]) -> ReminderLog:
        contact_id = int(contact["ID"])
        log = ReminderLog(
            member_id=self.account.member_id,
            run_id=self.result.run_id,
            contact_id=contact_id,
            contact_name=_full_name(contact),
            last_communication_at=last_communication,
        )

        def skip(reason: str):
            log.status = ReminderLog.Status.SKIPPED
            log.reason = reason
            log.save()
            self.result.skipped += 1
            return log

        # the bot's own failed attempt opens a dialog and counts as communication in the portal
        if last_communication and last_communication > self.cutoff and not self._attempted_recently(contact_id):
            return skip("Клиент уже вышел на связь")

        manager_id = int(contact.get("ASSIGNED_BY_ID") or 0)

        if not manager_id:
            return skip("Нет ответственного менеджера")

        log.manager_id = manager_id
        log.manager_name = self._manager_name(manager_id)

        deals = list_all(self.account, "crm.deal.list", {
            "filter": {"CONTACT_ID": contact_id},
            "select": ["ID", "TITLE", "CLOSED", "STAGE_ID", "CATEGORY_ID"],
            "order": {"ID": "DESC"},
        })
        deals = list(deals)
        open_deals = [deal for deal in deals if deal.get("CLOSED") != "Y"]

        if not in_work_stages(open_deals, self.settings.work_stages or []):
            return skip("Сделка ушла с рабочей стадии: клиент в работе, бот не пишет")

        if busy_deals(self.account, self.settings.busy_smart_processes or [], [int(deal["ID"]) for deal in open_deals]):
            return skip("По сделке идёт смарт-процесс: клиент в работе, бот не пишет")

        if self.settings.process_stages and not deals_on_process_stages(
            self.account, self.settings.process_stages, [int(deal["ID"]) for deal in open_deals],
        ):
            return skip("Элемент смарт-процесса ушёл с выбранной стадии: клиент в работе, бот не пишет")

        deal_ids = [int(deal["ID"]) for deal in open_deals]
        chat = self._pick_chat(contact_id, deal_ids=deal_ids)
        dead: List[Dict[str, Any]] = []
        dialog: Dict[str, Any] = {}

        # a chat the messenger has never delivered into is passed over for the client's next one
        while chat is not None:
            dialog = self._dialog(int(chat["CHAT_ID"]))

            if not is_dead_chat(dialog):
                break

            dead.append(chat)
            chat = self._pick_chat(contact_id, deal_ids=deal_ids, exclude=[int(item["CHAT_ID"]) for item in dead])

        if chat is None and dead:
            log.channel = dead[0]["channel"]
            log.chat_id = int(dead[0]["CHAT_ID"])
            return skip(f"{DEAD_CHAT}: клиент ни разу не писал в {CHANNEL_TITLES.get(log.channel, log.channel)}, мессенджер возвращал ошибки")

        if chat is None:
            return skip(NO_CHANNEL)

        if self._client_waits_for_answer(int(chat["CHAT_ID"]), dialog):
            return skip("Последним писал клиент, ему не ответили: напоминание не отправлено")

        log.channel = chat["channel"]
        log.chat_id = int(chat["CHAT_ID"])
        log.text = self._message_text(contact, log.manager_name, open_deals)

        if not self.settings.is_live:
            todos = self._open_todos(open_deals)
            log.status = ReminderLog.Status.TEST
            log.reason = "Тестовый режим: сообщение не отправлено" + (f", закрыл бы дел: {len(todos)}" if todos else "")
            log.save()
            self.result.test += 1
            return log

        try:
            self._ensure_open_session(chat)
            self._send_as_manager(chat, manager_id, log.text)
        except Exception as error:  # noqa: BLE001 - one contact must not stop the run
            log.status = ReminderLog.Status.ERROR
            log.reason = str(error)[:500]
            log.save()
            self.result.errors += 1
            return log

        log.status = ReminderLog.Status.SENT
        log.reason = f"Нет связи с {timezone.localtime(last_communication):%d.%m.%Y}" if last_communication else "Связи не было"
        closed = self._close_todos(open_deals, log)

        if closed:
            log.reason += f"; закрыто дел «{self.settings.todo_title}»: {closed}"

        log.save()
        self.result.sent += 1
        self._notify_manager(contact_id, log)
        return log

    def _message_text(self, contact: Dict[str, Any], manager_name: str, open_deals: List[Dict[str, Any]]) -> str:
        return render_template(self.settings.template, {
            "имя": (contact.get("NAME") or "").strip(),
            "менеджер": manager_name,
            "компания": self.settings.company_name,
            "по_сделке": _deal_phrase(open_deals),
        })

    def preview(self, item: ColdClient) -> Dict[str, str]:
        """The message this client would get, for the confirmation window."""
        contact = call(self.account, "crm.contact.get", {"id": item.contact_id})
        manager_id = int(contact.get("ASSIGNED_BY_ID") or 0)
        manager_name = self._manager_name(manager_id) if manager_id else ""
        open_deals = list(list_all(self.account, "crm.deal.list", {
            "filter": {"CONTACT_ID": item.contact_id, "CLOSED": "N"},
            "select": ["ID", "TITLE"],
            "order": {"ID": "DESC"},
        }))

        return {
            "contact_name": item.contact_name,
            "manager_name": manager_name,
            "text": self._message_text(contact, manager_name, open_deals),
        }

    def _open_todos(self, open_deals: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Open to-dos titled like `todo_title` in the client's open deals."""
        title = (self.settings.todo_title or "").strip().lower()

        if not title or not open_deals:
            return []

        todos = list_all(self.account, "crm.activity.list", {
            "filter": {
                "OWNER_TYPE_ID": OWNER_TYPE_DEAL,
                "OWNER_ID": [int(deal["ID"]) for deal in open_deals],
                "PROVIDER_ID": TODO_PROVIDER,
                "COMPLETED": "N",
            },
            "select": ["ID", "OWNER_ID", "SUBJECT"],
        })
        return [todo for todo in todos if (todo.get("SUBJECT") or "").strip().lower() == title]

    def _close_todos(self, open_deals: List[Dict[str, Any]], log: ReminderLog) -> int:
        """
        The reminder is the "get in touch" the manager was asked for: close those
        to-dos and leave a note in the deal. Best effort, the message is already sent.
        """
        closed = 0
        channel = CHANNEL_TITLES.get(log.channel, log.channel)

        try:
            todos = self._open_todos(open_deals)
        except Exception as error:  # noqa: BLE001
            logger.warning("Reminder could not read to-dos", context={"error": str(error)})
            return 0

        for todo in todos:
            try:
                call(self.account, "crm.activity.update", {"id": int(todo["ID"]), "fields": {"COMPLETED": "Y"}})
                call(self.account, "crm.timeline.comment.add", {"fields": {
                    "ENTITY_ID": int(todo["OWNER_ID"]),
                    "ENTITY_TYPE": "deal",
                    "COMMENT": f"Бот напомнил клиенту о себе в {channel}, ждём ответа. Дело «{todo.get('SUBJECT')}» закрыто.",
                }})
                closed += 1
            except Exception as error:  # noqa: BLE001
                logger.warning("Reminder could not close a to-do", context={"todo_id": todo.get("ID"), "error": str(error)})

        return closed

    def _send_as_manager(self, chat: Dict[str, Any], manager_id: int, text: str):
        """
        The message goes out in the manager's name. A dialog the bot has just reopened
        belongs to the operator whose token did it, so the portal refuses the manager
        until the dialog is handed to them.
        """
        params = {
            "CRM_ENTITY_TYPE": chat["owner_type"].lower(),
            "CRM_ENTITY": chat["owner_id"],
            "USER_ID": manager_id,
            "CHAT_ID": int(chat["CHAT_ID"]),
            "MESSAGE": text,
        }

        try:
            call(self.account, "imopenlines.crm.message.add", params)
        except Exception as error:  # noqa: BLE001
            if "не можете отправлять" not in str(error) and "ACCESS" not in str(error).upper():
                raise

            call(self.account, "imopenlines.operator.transfer", {"CHAT_ID": int(chat["CHAT_ID"]), "TRANSFER_ID": manager_id})
            call(self.account, "imopenlines.crm.message.add", params)

    def _ensure_open_session(self, chat: Dict[str, Any]):
        """
        imopenlines.crm.message.add only writes into an open dialog, and a cold
        client's dialog is closed by definition: start a new one in the same chat.
        The client's reply then lands in the open line queue as usual.
        """
        chat_id = int(chat["CHAT_ID"])
        active = call(self.account, "imopenlines.crm.chat.get", {
            "CRM_ENTITY_TYPE": chat["owner_type"],
            "CRM_ENTITY": chat["owner_id"],
            "ACTIVE_ONLY": "Y",
        }) or []

        if not any(int(chat.get("CHAT_ID") or 0) == chat_id for chat in active):
            call(self.account, "imopenlines.session.start", {"CHAT_ID": chat_id})

    def _notify_manager(self, contact_id: int, log: ReminderLog):
        """Best effort: a timeline note in the card and a notification to the manager."""
        channel = CHANNEL_TITLES.get(log.channel, log.channel)

        for method, params in (
            ("crm.timeline.comment.add", {"fields": {
                "ENTITY_ID": contact_id,
                "ENTITY_TYPE": "contact",
                "COMMENT": f"Бот отправил напоминание о себе в {channel}:\n{log.text}",
            }}),
            ("im.notify.system.add", {
                "USER_ID": log.manager_id,
                "MESSAGE": f"Бот напомнил о вас клиенту [URL=/crm/contact/details/{contact_id}/]{log.contact_name}[/URL] в {channel}.",
            }),
        ):
            try:
                call(self.account, method, params)
            except Exception as error:  # noqa: BLE001
                logger.warning("Reminder side effect failed", context={"method": method, "error": str(error)})

    # ---- replies ---------------------------------------------------------

    def check_replies(self) -> int:
        """Look into the chats of clients who were written to and have not answered yet."""
        waiting = list(ColdClient.objects.filter(
            member_id=self.account.member_id,
            decision=ColdClient.Decision.SENT,
            replied_at=None,
            sent_at__gt=self.watch_from,
        ).exclude(chat_id=None))

        if not waiting:
            return 0

        dialogs = call_batch(self.account, {
            f"k{item.pk}": ("im.dialog.messages.get", {"DIALOG_ID": f"chat{item.chat_id}", "LIMIT": REPLY_MESSAGES})
            for item in waiting
        })
        replied = 0

        for item in waiting:
            # a failed read is retried by the next check
            dialog = dialogs.get(f"k{item.pk}") or {}
            errors = delivery_errors(dialog, item.sent_at)

            if errors:
                self._record_delivery_failure(item, errors)
                continue

            replies = client_replies(dialog, item.sent_at)

            if replies:
                self._record_reply(item, replies)
                replied += 1

        return replied

    def _record_delivery_failure(self, item: ColdClient, errors: List[str]):
        """The messenger took the message and then reported it undelivered: the sent row becomes an error."""
        reason = f"Не доставлено (Wazzup): {errors[-1]}"[:500]

        ReminderLog.objects.filter(
            member_id=self.account.member_id, contact_id=item.contact_id, status=ReminderLog.Status.SENT,
            created_at_utc__gt=self.watch_from,
        ).update(status=ReminderLog.Status.ERROR, reason=reason, chat_id=item.chat_id)

        self._fail_over(item, errors[-1])

    def _fail_over(self, item: ColdClient, error: str):
        """
        A message did not reach the client through this chat. Another messenger of the
        client, if there is one, gets the next try; otherwise the client waits in the
        "undelivered" list for the admin. The failed chat is not tried again for a week.
        """
        reason = f"Не доставлено: {error}"[:500]
        failed_channel = CHANNEL_TITLES.get(item.channel, item.channel)
        alternative = self._pick_chat(item.contact_id, deal_ids=[item.deal_id])
        item.sent_at = None

        if alternative:
            item.decision = ColdClient.Decision.QUEUED
            item.send_after = None
            item.chat_id = int(alternative["CHAT_ID"])
            item.channel = alternative["channel"]
            item.note = f"{failed_channel} не доставил, бот попробует {CHANNEL_TITLES.get(item.channel, item.channel)}"
            outcome = f"{item.note}."
        else:
            # a list of its own: these clients are not cold anymore and not written to again until the admin decides
            item.decision = ColdClient.Decision.UNDELIVERED
            item.note = reason
            outcome = "Другого чата у клиента нет, он в списке «Не доставлено» и ждёт вашего решения."

        item.save(update_fields=("decision", "send_after", "chat_id", "channel", "note", "sent_at", "updated_at_utc"))

        self._safe_call("crm.timeline.comment.add", {"fields": {
            "ENTITY_ID": item.deal_id,
            "ENTITY_TYPE": "deal",
            "COMMENT": f"Напоминание бота не доставлено в {failed_channel}: {error}\n{outcome}",
        }})
        self._notify(self.account.b24_user_id, f"Сообщение клиенту {self._deal_link(item)} не доставлено в {failed_channel} ({error[:100]}). {outcome}")

    def _record_reply(self, item: ColdClient, replies: List[str]):
        refused = any(is_stop_reply(reply) for reply in replies)
        item.replied_at = timezone.now()
        item.reply_text = "\n".join(replies)[:500]

        if refused:
            item.decision = ColdClient.Decision.EXCLUDED
            item.note = f"Клиент отказался: «{item.reply_text[:200]}»"

        item.save(update_fields=("replied_at", "reply_text", "decision", "note", "updated_at_utc"))

        outcome = "отказался, бот больше не пишет" if refused else "ответил на напоминание"
        self._safe_call("crm.timeline.comment.add", {"fields": {
            "ENTITY_ID": item.deal_id,
            "ENTITY_TYPE": "deal",
            "COMMENT": f"Клиент {outcome}:\n{item.reply_text}",
        }})

        if refused and self.settings.close_on_refusal and is_final_refusal(item.reply_text) and self._close_on_refusal(item):
            return

        if self.settings.replies_go_to_admin:
            decide = "" if refused else " Решите в приложении, передавать ли его менеджеру."
            self._notify(self.account.b24_user_id, f"Клиент {self._deal_link(item)} {outcome}.{decide}")
        elif refused:
            self._notify(item.manager_id, f"Клиент {self._deal_link(item)} {outcome}.")
        else:
            self.hand_over(item)

    def _close_on_refusal(self, item: ColdClient) -> bool:
        """The client said no: the deal is closed as lost, the manager and the admin hear of it."""
        try:
            closed = self.close_deal(item, by_client=True)
        except Exception as error:  # noqa: BLE001
            logger.warning("Closing the deal on a refusal failed", context={"deal_id": item.deal_id, "error": str(error)})
            return False

        if closed:
            message = (
                f"Сделка {self._deal_link(item)} закрыта как проигранная по ответу клиента: «{item.reply_text[:100]}». "
                "Вернуть её на стадию можно в CRM."
            )
            self._notify(item.manager_id, message)

            if self.account.b24_user_id != item.manager_id:
                self._notify(self.account.b24_user_id, message)

        return closed

    def close_deal(self, item: ColdClient, by_client: bool = False) -> bool:
        """
        The admin gives the deal up (or the client does, in a reply): it moves to the lost
        stage of its funnel, so does the sales process element bound to it, the deal's
        timeline says why, and the client leaves the bot's lists. Only the portal can bring
        it back.
        """
        deal = call(self.account, "crm.deal.get", {"id": item.deal_id})
        category = int(deal.get("CATEGORY_ID") or 0)
        stage = self._lost_stage(f"DEAL_STAGE_{category}" if category else "DEAL_STAGE")

        if not stage:
            logger.warning("No lost stage in the deal funnel", context={"deal_id": item.deal_id, "category": category})
            return False

        call(self.account, "crm.deal.update", {"id": item.deal_id, "fields": {"STAGE_ID": stage}})

        # the sales process element bound to the deal follows it
        for key in self.settings.process_stages or []:
            type_id = str(key).partition(":")[0]

            if not type_id.isdigit():
                continue

            items = (call(self.account, "crm.item.list", {
                "entityTypeId": int(type_id), "select": ["id", "categoryId", "stageId"], "filter": {"parentId2": item.deal_id},
            }) or {}).get("items") or []

            for element in items:
                element_stage = self._lost_stage(f"DYNAMIC_{type_id}_STAGE_{element.get('categoryId')}")

                if element_stage:
                    self._safe_call("crm.item.update", {"entityTypeId": int(type_id), "id": element["id"], "fields": {"stageId": element_stage}})

        last = timezone.localtime(item.last_communication_at).strftime("%d.%m.%Y") if item.last_communication_at else "—"
        reply = f"\nОтвет клиента: «{item.reply_text}»" if item.reply_text else ""
        why = "клиент отказался в ответе на напоминание" if by_client else f"клиент остыл, последняя связь {last}"
        self._safe_call("crm.timeline.comment.add", {"fields": {
            "ENTITY_ID": item.deal_id,
            "ENTITY_TYPE": "deal",
            "COMMENT": f"Сделка закрыта из бота напоминаний: {why}.{reply}",
        }})

        ReminderLog.objects.create(
            member_id=self.account.member_id,
            run_id=self.result.run_id,
            contact_id=item.contact_id,
            contact_name=item.contact_name,
            manager_id=item.manager_id,
            manager_name=item.manager_name,
            last_communication_at=item.last_communication_at,
            channel=item.channel,
            chat_id=item.chat_id,
            status=ReminderLog.Status.CLOSED,
            reason=(
                f"Сделка {item.deal_id} закрыта по ответу клиента «{item.reply_text[:120]}»: {item.deal_title}" if by_client
                else f"Сделка {item.deal_id} закрыта администратором: {item.deal_title}"
            )[:500],
        )
        item.delete()
        return True

    def _lost_stage(self, entity_id: str) -> Optional[str]:
        if not hasattr(self, "_lost_stages"):
            self._lost_stages: Dict[str, Optional[str]] = {}

        if entity_id not in self._lost_stages:
            self._lost_stages[entity_id] = lost_stage(self.account, entity_id)

        return self._lost_stages[entity_id]

    def hand_over(self, item: ColdClient) -> bool:
        """The reply becomes the manager's to-do; False leaves it to be handed over again."""
        if not item.manager_id:
            return False

        created = self._safe_call("crm.activity.todo.add", {
            "ownerTypeId": OWNER_TYPE_DEAL,
            "ownerId": item.deal_id,
            "responsibleId": item.manager_id,
            "deadline": (timezone.now() + timedelta(hours=1)).isoformat(),
            "title": REPLY_TODO_TITLE,
            "description": item.reply_text,
        })

        if created:
            self._notify(item.manager_id, f"Клиент {self._deal_link(item)} ответил на напоминание.")
            item.handed_over_at = timezone.now()
            item.save(update_fields=("handed_over_at", "updated_at_utc"))

        return created

    def _deal_link(self, item: ColdClient) -> str:
        return f"[URL=/crm/deal/details/{item.deal_id}/]{item.contact_name or item.deal_title}[/URL]"

    def _notify(self, user_id: Optional[int], message: str):
        if user_id:
            self._safe_call("im.notify.system.add", {"USER_ID": user_id, "MESSAGE": message})

    def _safe_call(self, method: str, params: Dict[str, Any]) -> bool:
        """Best effort, like the notes after sending: the reply is already on the screen."""
        try:
            call(self.account, method, params)
            return True
        except Exception as error:  # noqa: BLE001
            logger.warning("Reply hand-over failed", context={"method": method, "error": str(error)})
            return False

    # ---- entry point -----------------------------------------------------

    def _apply_outcome(self, item: ColdClient, log: ReminderLog):
        if log.status == ReminderLog.Status.SENT:
            item.decision = ColdClient.Decision.SENT
            item.sent_at = timezone.now()
            item.note = ""
        elif log.status == ReminderLog.Status.SKIPPED and log.reason.startswith(DEAD_CHAT):
            # nothing was sent and nothing can be: the admin decides, like after a refused message
            item.decision = ColdClient.Decision.UNDELIVERED
            item.channel = log.channel or item.channel
            item.chat_id = log.chat_id or item.chat_id
            item.note = log.reason[:500]
        elif log.status == ReminderLog.Status.SKIPPED:
            # the client changed since the decision: back to the list with the reason
            item.decision = ColdClient.Decision.NEW
            item.note = log.reason[:500]
        elif log.status == ReminderLog.Status.ERROR:
            pass  # _fail_over has already decided where the client goes
        else:
            item.note = ""

        item.save(update_fields=("decision", "sent_at", "note", "channel", "chat_id", "updated_at_utc"))

    def _sent_today(self, channel: Optional[str] = None) -> int:
        logs = ReminderLog.objects.filter(
            member_id=self.account.member_id,
            status__in=(ReminderLog.Status.SENT, ReminderLog.Status.TEST),
            created_at_utc__date=timezone.localdate(self.now),
        )
        return (logs.filter(channel=channel) if channel else logs).count()

    def _process_queued(self, item: ColdClient) -> ReminderLog:
        try:
            contact = call(self.account, "crm.contact.get", {"id": item.contact_id})
            last = _parse_b24_time(contact.get("LAST_COMMUNICATION_TIME")) or item.last_communication_at
            log = self._process_contact(contact, last)
        except Exception as error:  # noqa: BLE001
            logger.error("Reminder failed for contact", context={"contact_id": item.contact_id, "error": str(error)})
            self.result.errors += 1
            log = ReminderLog.objects.create(
                member_id=self.account.member_id,
                run_id=self.result.run_id,
                contact_id=item.contact_id,
                contact_name=item.contact_name,
                last_communication_at=item.last_communication_at,
                channel=item.channel,
                chat_id=item.chat_id,
                status=ReminderLog.Status.ERROR,
                reason=str(error)[:500],
            )

        if log.status == ReminderLog.Status.ERROR:
            # the failed chat is remembered through this row; the client does not sit in the queue retrying
            error = log.reason
            log.chat_id = log.chat_id or item.chat_id
            log.reason = error if error.startswith("Не доставлено") else f"Не доставлено: {error}"[:500]
            log.save(update_fields=("chat_id", "reason"))
            self._fail_over(item, error)

        return log

    def _is_due(self) -> Q:
        return Q(decision=ColdClient.Decision.QUEUED) & (Q(send_after=None) | Q(send_after__lte=timezone.now()))

    def run(self, rescan: bool = True) -> RunResult:
        # the daily run refreshes the list; a run started by a button sends right away
        # when the list is fresh enough, every queued client is re-checked one by one anyway
        stale = self.settings.last_scan_at is None or self.now - self.settings.last_scan_at > SCAN_FRESH

        if rescan or stale:
            self.scan()

        if self.settings.is_live and not in_send_window(self.settings):
            self.result.outside_window = True
            return self.result

        # the longest silence goes first
        queued = ColdClient.objects.filter(self._is_due(), member_id=self.account.member_id).values_list("pk", flat=True)

        for pk in list(queued):
            if self.settings.is_live and not in_send_window(self.settings):
                self.result.outside_window = True
                break

            # the send button starts a run per click: a locked client is being written to right now
            with transaction.atomic():
                item = ColdClient.objects.select_for_update(skip_locked=True).filter(self._is_due(), pk=pk).first()

                if item is None:
                    continue

                if self._acted_recently(item.contact_id):
                    continue  # one reminder per period without contact

                if not self.settings.is_live and self._logged_in_test_today(item.contact_id):
                    continue

                if self._sent_today() >= self.settings.daily_limit:
                    break

                # WhatsApp has its own, smaller share: the number is shared by everyone
                if item.channel == "whatsapp" and self._sent_today("whatsapp") >= self.settings.whatsapp_daily_limit:
                    continue

                self.result.candidates += 1
                log = self._process_queued(item)
                self._apply_outcome(item, log)

            if log.status == ReminderLog.Status.SENT:
                time.sleep(random.uniform(*SEND_PAUSE_SECONDS))

        return self.result


def run_reminders(member_id: Optional[str] = None, rescan: bool = False) -> Dict[str, Any]:
    account = get_master_account(member_id)

    if account is None:
        return {"error": "Приложение не установлено или токен администратора неактивен"}

    settings = ReminderSettings.for_member(account.member_id)
    result = ReminderRun(account, settings).run(rescan=rescan)

    logger.info("Reminder run finished", context=result.as_dict())
    return result.as_dict()


def check_replies(member_id: Optional[str] = None) -> Dict[str, Any]:
    account = get_master_account(member_id)

    if account is None:
        return {"error": "Приложение не установлено или токен администратора неактивен"}

    return {"replied": ReminderRun(account, ReminderSettings.for_member(account.member_id)).check_replies()}


def scan_cold_clients(member_id: Optional[str] = None) -> Dict[str, Any]:
    """Refresh the list without sending anything."""
    account = get_master_account(member_id)

    if account is None:
        return {"error": "Приложение не установлено или токен администратора неактивен"}

    settings = ReminderSettings.for_member(account.member_id)

    if not settings.work_stages:
        return {"error": "Выберите в настройках стадии, с которыми работает бот"}

    return {"found": ReminderRun(account, settings).scan()}
