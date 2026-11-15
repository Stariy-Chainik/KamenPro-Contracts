from django.utils import timezone

from celery_app import celery_app
from reminders.models import ReminderSettings
from bitrix_auth.models import Bitrix24Account
from reminders.service import check_replies, run_reminders, scan_cold_clients

__all__ = [
    "check_replies_task",
    "daily_tick",
    "run_reminders_task",
    "scan_cold_clients_task",
]


@celery_app.task(name="reminders.run")
def run_reminders_task(member_id: str | None = None, rescan: bool = False):
    return run_reminders(member_id, rescan=rescan)


@celery_app.task(name="reminders.scan")
def scan_cold_clients_task(member_id: str | None = None):
    return scan_cold_clients(member_id)


def _active_members():
    return (
        Bitrix24Account.objects
        .filter(is_master_account=True, status=Bitrix24Account.Status.ACTIVE)
        .values_list("member_id", flat=True)
        .distinct()
    )


@celery_app.task(name="reminders.check_replies")
def check_replies_task():
    """Fired by beat: a reply should reach the manager while the client is still there."""
    return {member_id: check_replies(member_id) for member_id in _active_members()}


@celery_app.task(name="reminders.daily_tick")
def daily_tick():
    """
    Fired by beat every few minutes. Once a day after `run_time` each portal's
    list is refreshed and the approved queue is sent up to the daily limit: the
    admin decides who gets a message, the schedule decides when.
    """
    now = timezone.localtime()
    results = {}

    for member_id in _active_members():
        settings = ReminderSettings.for_member(member_id)

        if settings.last_run_date == now.date() or now.time() < settings.run_time:
            continue

        # mark first so an overlapping tick does not start a second run
        settings.last_run_date = now.date()
        settings.save(update_fields=("last_run_date", "updated_at_utc"))

        results[member_id] = run_reminders(member_id, rescan=True)

    return results
