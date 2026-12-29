#!/usr/bin/env bash
# Makes a signed-up user a platform admin:  sudo ./deploy/make-admin.sh you@example.com
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# -eq 1 ] || { echo "Usage: $0 you@example.com" >&2; exit 1; }
found=$(docker compose --env-file .env.production -f docker-compose.prod.yml exec -T db \
  psql -U nexus -d nexus -qtA -v ON_ERROR_STOP=1 -v email="$1" <<'SQL'
UPDATE users SET is_platform_admin = true WHERE email = lower(:'email') RETURNING email;
SQL
)
[ -n "$found" ] || { echo "No account uses $1. Sign up on the website first." >&2; exit 1; }
echo "$found is now a platform admin."
