#!/usr/bin/env bash
# Dump diário, guarda 14 dias e copia para fora (remoto rclone "backup:", se configurado).
set -euo pipefail
set -a; . /srv/erp/.env; set +a
ARQ=/srv/backups/erp-$(date +%F-%H%M).dump
pg_dump -Fc --no-owner --no-acl "$DATABASE_URL" -f "$ARQ"
find /srv/backups -name 'erp-*.dump' -mtime +14 -delete
if rclone listremotes 2>/dev/null | grep -q '^backup:'; then
  rclone copy "$ARQ" backup:erp-vity-adv/ && rclone delete --min-age 14d backup:erp-vity-adv/
fi
echo "Backup ok: $ARQ"
