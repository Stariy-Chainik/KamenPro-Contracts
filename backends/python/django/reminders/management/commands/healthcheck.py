"""
`python manage.py healthcheck`: is the bot alive from the portal's point of view?

Exit code 1 and a Bitrix24 notification to the installing admin when the daily
scan has not happened for too long. `--notify "text"` only sends the text to the
admins (used by the host script after it had to restart the containers).
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from bitrix_auth.models import Bitrix24Account
from reminders.bitrix import call
from reminders.models import ReminderSettings

SCAN_MAX_AGE = timedelta(hours=36)
APP_TITLE = "Напоминания остывшим клиентам"


class Command(BaseCommand):
    help = "Check the reminder bot and tell the portal admin when something is wrong"

    def add_arguments(self, parser):
        parser.add_argument("--notify", help="Send this text to the admins instead of checking")

    def handle(self, *args, **options):
        accounts = Bitrix24Account.objects.filter(is_master_account=True, status=Bitrix24Account.Status.ACTIVE)

        if options["notify"]:
            for account in accounts:
                self._notify(account, options["notify"])
            return

        problems = []

        for account in accounts:
            settings = ReminderSettings.for_member(account.member_id)
            age = timezone.now() - settings.last_scan_at if settings.last_scan_at else None

            if not settings.work_stages:
                continue  # not set up yet: nothing to expect

            if age is None or age > SCAN_MAX_AGE:
                when = f"{age.days} дн. назад" if age else "ещё ни разу"
                text = f"Список остывших клиентов не обновлялся ({when}). Проверьте, запущен ли бот."
                problems.append(f"{account.domain}: {text}")
                self._notify(account, text)

        if problems:
            self.stderr.write("\n".join(problems))
            raise SystemExit(1)

        self.stdout.write("ok")

    def _notify(self, account: Bitrix24Account, text: str):
        try:
            call(account, "im.notify.system.add", {"USER_ID": account.b24_user_id, "MESSAGE": f"[b]{APP_TITLE}[/b]\n{text}"})
        except Exception as error:  # noqa: BLE001 - the check must still report on stdout
            self.stderr.write(f"{account.domain}: уведомление не доставлено: {error}")
