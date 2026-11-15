from django.urls import path

from reminders.views import (
    cold_clients,
    cold_close,
    cold_decide,
    cold_hand_over,
    cold_preview,
    cold_scan,
    process_stages,
    reminder_logs,
    reminder_run,
    reminder_settings,
    reminders_today,
)

urlpatterns = [
    path("api/reminders/settings", reminder_settings, name="reminder_settings"),
    path("api/reminders/today", reminders_today, name="reminders_today"),
    path("api/reminders/process-stages", process_stages, name="process_stages"),
    path("api/reminders/logs", reminder_logs, name="reminder_logs"),
    path("api/reminders/run", reminder_run, name="reminder_run"),
    path("api/reminders/cold", cold_clients, name="cold_clients"),
    path("api/reminders/cold/decide", cold_decide, name="cold_decide"),
    path("api/reminders/cold/hand-over", cold_hand_over, name="cold_hand_over"),
    path("api/reminders/cold/close", cold_close, name="cold_close"),
    path("api/reminders/cold/preview", cold_preview, name="cold_preview"),
    path("api/reminders/cold/scan", cold_scan, name="cold_scan"),
]
