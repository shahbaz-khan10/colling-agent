#!/bin/sh
# Apply database migrations, then hand off to the container command.
# Set RUN_MIGRATIONS=false to skip (for example when a separate job runs them).
set -e

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "Applying database migrations..."
  alembic upgrade head
fi

exec "$@"
