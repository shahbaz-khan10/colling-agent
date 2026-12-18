#!/bin/sh
# Apply database migrations, then hand off to the container command.
# Set RUN_MIGRATIONS=false to skip (for example when a separate job runs them).
set -e

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "Applying database migrations..."
  # Like `alembic upgrade head`, but a rollback to an earlier image still starts.
  python -m app.database.migrate
fi

exec "$@"
