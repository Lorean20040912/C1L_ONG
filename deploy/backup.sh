#!/bin/sh
# Copia de siguranță zilnică a bazei ContaHub: /backups/contahub-AAAA-LL-ZZ_HHMM.dump (format pg_dump -Fc).
# Restaurare: docker compose exec -T postgres pg_restore -U contahub -d contahub --clean < backups/<fișier>.dump
set -eu
while true; do
  f="/backups/contahub-$(date +%F_%H%M).dump"
  if pg_dump -Fc -f "$f.tmp"; then mv "$f.tmp" "$f"; echo "backup: $f"; else rm -f "$f.tmp"; echo "backup: EȘUAT"; fi
  find /backups -name 'contahub-*.dump' -mtime +"${BACKUP_DAYS:-30}" -delete
  sleep 86400
done
