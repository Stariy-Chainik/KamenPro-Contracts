# Сервер: копии базы и проверка здоровья

Скрипты для VPS, на котором работает приложение (две копии стека: `/opt/kamenpro` для
портала клиента и `/opt/kamenpro-test` для тестового портала).

| Файл | Что делает |
| --- | --- |
| `backup-db.sh DIR [PROJECT]` | `pg_dump` базы одной копии в `/opt/kamenpro-backups/PROJECT-ГГГГ-ММ-ДД.sql.gz`, хранит 14 дней (`KEEP_DAYS`). Пустой дамп не записывается. |
| `healthcheck.sh DIR URL` | Контейнеры запущены, `/api/health` отвечает; упавшее поднимает заново и шлёт администратору портала уведомление в Битрикс24. С `CHECK_SCAN=1` дополнительно запускает `manage.py healthcheck`. |
| `kamenpro.cron` | Расписание: копии в 03:10 и 03:20 UTC, проверка каждый час, проверка свежести сканирования в 06:30 UTC. Ставится в `/etc/cron.d/kamenpro`. |
| `nginx-site.conf` | Сайт Nginx перед контейнерами. |

Команда Django `python manage.py healthcheck` (в `reminders/management/commands/`): если список
остывших не обновлялся больше 36 часов, администратор получает уведомление, код выхода 1.
`--notify "текст"` только отправляет текст администраторам.

Логи: `/var/log/kamenpro-backup.log`, `/var/log/kamenpro-healthcheck.log`.

Восстановление копии:

```bash
gunzip -c /opt/kamenpro-backups/kamenpro-2026-11-08.sql.gz | docker compose --env-file .env -f docker-compose.yml exec -T database-postgres psql -U appuser appdb
```
