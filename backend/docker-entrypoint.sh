#!/bin/sh
# Apply migrations and seed the synthetic demo database once, then run the given command.
# Only the API container migrates (NEXUS_MIGRATE_ON_START=true); workers just start.
set -e
if [ "${NEXUS_MIGRATE_ON_START:-false}" = "true" ]; then
  alembic upgrade head
  python -m app.demo.seed_demo_db --if-missing
fi
exec "$@"
