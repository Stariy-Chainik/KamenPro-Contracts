from datetime import time

from django.db import models

__all__ = [
    "ColdClient",
    "DEFAULT_TEMPLATE",
    "ReminderLog",
    "ReminderSettings",
]

DEFAULT_TEMPLATE = (
    "{имя}, добрый день! Это {менеджер} из {компания}. Давно не были на связи — "
    "подскажите, актуален ли ещё ваш запрос{по_сделке}? "
    "Если удобно, могу подобрать варианты или созвониться."
)


class ReminderSettings(models.Model):
    """Per-portal settings of the "cold client" reminder."""

    class Mode(models.TextChoices):
        TEST = "test", "Test"  # dry run: only the log, nothing is sent
        LIVE = "live", "Live"

    class ReplyHandling(models.TextChoices):
        MANAGER = "manager", "Straight to the manager"
        ADMIN = "admin", "The admin decides first"

    member_id = models.CharField(max_length=255, unique=True)
    days_without_contact = models.PositiveIntegerField(default=14)
    template = models.TextField(default=DEFAULT_TEMPLATE)
    company_name = models.CharField(max_length=255, blank=True, default="")
    mode = models.CharField(max_length=10, choices=Mode, default=Mode.LIVE)
    daily_limit = models.PositiveIntegerField(default=20)
    whatsapp_daily_limit = models.PositiveIntegerField(
        default=10, help_text="Part of the daily limit that may go to WhatsApp: a flagged number is shared by everyone",
    )
    todo_title = models.CharField(
        max_length=255, blank=True, default="Связаться с клиентом",
        help_text="Open to-dos with this title are closed in the client's deals after a reminder; empty = keep them",
    )
    work_stages = models.JSONField(
        default=list, blank=True,
        help_text="Deal stages the bot works with; a client with an open deal elsewhere is already in progress",
    )
    auto_new = models.BooleanField(default=False, help_text="Queue clients who have just gone cold without a manual decision")
    close_on_refusal = models.BooleanField(
        default=False, help_text="A plain refusal in the client's reply closes the deal as lost; a reply with a 'later' in it waits for the admin",
    )
    allowed_lines = models.JSONField(default=list, blank=True, help_text="Open line ids the bot may write to; empty = native Telegram/MAX only")
    process_stages = models.JSONField(
        default=list, blank=True,
        help_text='"entityTypeId:STAGE_ID" of smart process stages; set = only clients whose deal has an element on one of them',
    )
    busy_smart_processes = models.JSONField(
        default=list, blank=True,
        help_text="Smart process entityTypeIds: a deal with an element of one of them is in progress, its client is left alone",
    )
    run_time = models.TimeField(default="10:00", help_text="Local time of the daily run (APP_TIMEZONE)")
    send_from = models.TimeField(default=time(10, 0), help_text="Clients are written to only from this local time")
    send_to = models.TimeField(default=time(19, 0), help_text="...and until this local time")
    send_weekends = models.BooleanField(default=False)
    reply_handling = models.CharField(max_length=10, choices=ReplyHandling, default=ReplyHandling.MANAGER)
    last_run_date = models.DateField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0, help_text="Grows on every save from the settings form; a stale form may not overwrite a newer one")
    last_scan_at = models.DateTimeField(null=True, blank=True)
    updated_at_utc = models.DateTimeField(auto_now=True)

    @classmethod
    def for_member(cls, member_id: str) -> "ReminderSettings":
        # a freshly installed portal starts with a dry run: nothing reaches its
        # clients until an admin has looked at the log and switched to live
        settings, _ = cls.objects.get_or_create(member_id=member_id, defaults={"mode": cls.Mode.TEST})
        return settings

    @property
    def is_live(self) -> bool:
        return self.mode == self.Mode.LIVE

    @property
    def replies_go_to_admin(self) -> bool:
        return self.reply_handling == self.ReplyHandling.ADMIN


class ColdClient(models.Model):
    """A client found by the scan and what the portal decided to do with them."""

    class Decision(models.TextChoices):
        NEW = "new", "Not decided"
        QUEUED = "queued", "Queued for sending"
        LATER = "later", "Decide later"
        EXCLUDED = "excluded", "Do not write"
        SENT = "sent", "Reminder sent"
        UNDELIVERED = "undelivered", "Messenger refused the message"

    member_id = models.CharField(max_length=255, db_index=True)
    contact_id = models.IntegerField()
    contact_name = models.CharField(max_length=255, blank=True, default="")
    deal_id = models.IntegerField()
    deal_title = models.CharField(max_length=255, blank=True, default="")
    deal_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    deal_currency = models.CharField(max_length=8, blank=True, default="")
    deal_created_at = models.DateTimeField(null=True)
    source_id = models.CharField(max_length=64, blank=True, default="")
    source_name = models.CharField(max_length=255, blank=True, default="")
    manager_id = models.IntegerField(null=True)
    manager_name = models.CharField(max_length=255, blank=True, default="")
    last_communication_at = models.DateTimeField(db_index=True)
    channel = models.CharField(max_length=32, blank=True, default="")  # empty = no chat to write to
    chat_id = models.IntegerField(null=True)
    decision = models.CharField(max_length=16, choices=Decision, default=Decision.NEW, db_index=True)
    note = models.CharField(max_length=500, blank=True, default="")
    sent_at = models.DateTimeField(null=True)
    send_after = models.DateTimeField(null=True, blank=True, help_text="Until this moment the admin can take the decision back")
    replied_at = models.DateTimeField(null=True, blank=True)
    reply_text = models.CharField(max_length=500, blank=True, default="")
    handed_over_at = models.DateTimeField(null=True, blank=True)
    updated_at_utc = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("last_communication_at",)
        constraints = (
            models.UniqueConstraint(fields=("member_id", "contact_id"), name="unique_cold_client"),
        )


class ReminderLog(models.Model):
    """One decision of the bot about one contact."""

    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        TEST = "test", "Test (not sent)"
        SKIPPED = "skipped", "Skipped"
        ERROR = "error", "Error"
        CLOSED = "closed", "Deal closed as lost"

    member_id = models.CharField(max_length=255, db_index=True)
    run_id = models.UUIDField(db_index=True)
    created_at_utc = models.DateTimeField(auto_now_add=True, db_index=True)
    contact_id = models.IntegerField(db_index=True)
    contact_name = models.CharField(max_length=255, blank=True, default="")
    manager_id = models.IntegerField(null=True)
    manager_name = models.CharField(max_length=255, blank=True, default="")
    last_communication_at = models.DateTimeField(null=True)
    channel = models.CharField(max_length=32, blank=True, default="")
    chat_id = models.IntegerField(null=True)
    text = models.TextField(blank=True, default="")
    status = models.CharField(max_length=16, choices=Status)
    reason = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        ordering = ("-created_at_utc",)
