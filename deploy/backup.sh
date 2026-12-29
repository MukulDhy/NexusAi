#!/usr/bin/env bash
# Runs inside the "backup" container. With --daily it repeats every 24 hours; without it, one backup is made.
set -uo pipefail
umask 077

backup_once() {
  local stamp; stamp=$(date -u +%Y%m%d-%H%M%S)
  # Write under a temporary name first, so a half-written file never looks like a good backup.
  if pg_dump -Fc -d nexus -f "/backups/.db.part" && tar -czf "/backups/.files.part" -C /storage .; then
    mv /backups/.db.part "/backups/nexus-$stamp.dump"
    mv /backups/.files.part "/backups/files-$stamp.tar.gz"
    # Old backups are removed only after a new one succeeded.
    find /backups -maxdepth 1 \( -name 'nexus-*.dump' -o -name 'files-*.tar.gz' \) -mtime +7 -delete
    echo "backup $stamp done"
  else
    echo "backup $stamp FAILED" >&2
    return 1
  fi
}

if [ "${1:-}" = "--daily" ]; then
  trap 'exit 0' TERM INT
  while true; do
    backup_once
    sleep 86400 & wait $!
  done
else
  backup_once
fi
