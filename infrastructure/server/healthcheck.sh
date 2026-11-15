#!/usr/bin/env bash
# Hourly check of the production copy: containers up, the site answers, the bot scanned recently.
# A stopped container is started again; the admin gets a Bitrix24 notification about it.
#   healthcheck.sh /opt/kamenpro https://185-233-187-213.sslip.io
set -uo pipefail

DIR="${1:?stack directory}"
URL="${2:?public url}"
LOG="${LOG:-/var/log/kamenpro-healthcheck.log}"
COMPOSE=(docker compose --env-file .env -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.server.yml)

cd "$DIR"
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }

restarted=0
for service in database-postgres rabbitmq api-python python-worker frontend; do
  state=$("${COMPOSE[@]}" ps --format '{{.State}}' "$service" 2>/dev/null)
  if [ "$state" != "running" ]; then
    log "$service is '${state:-missing}', starting"
    "${COMPOSE[@]}" up -d "$service" >>"$LOG" 2>&1 && restarted=1
  fi
done

if [ "$restarted" = 1 ]; then
  sleep 60
fi

health=$(curl -s -m 20 "$URL/api/health" || true)
if ! echo "$health" | grep -q '"healthy"'; then
  log "api not healthy: ${health:-no answer}, restarting api and frontend"
  "${COMPOSE[@]}" up -d --force-recreate api-python frontend >>"$LOG" 2>&1
  restarted=1
  sleep 60
fi

if [ "$restarted" = 1 ]; then
  "${COMPOSE[@]}" exec -T api-python python manage.py healthcheck \
    --notify "Бот перезапущен после сбоя на сервере ($(date '+%d.%m %H:%M')). Проверьте вкладку «Сегодня»." >>"$LOG" 2>&1 || true
fi

# once a day the application itself checks that the scan is fresh and tells the admin if not
if [ "${CHECK_SCAN:-0}" = 1 ]; then
  "${COMPOSE[@]}" exec -T api-python python manage.py healthcheck >>"$LOG" 2>&1 || log "scan check reported a problem"
fi
