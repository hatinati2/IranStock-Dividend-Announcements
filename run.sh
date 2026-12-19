#!/usr/bin/env bash
set -Eeuo pipefail

APP_ROOT="/opt/iranstock-dividend/app"
BASE_DIR="/opt/iranstock-dividend"
ENV_FILE="$BASE_DIR/.env"

if [[ ! -r "$ENV_FILE" ]]; then
  echo "Missing environment file: $ENV_FILE" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

cd "$APP_ROOT"
exec "$BASE_DIR/venv/bin/gunicorn" \
  --bind "\${APP_HOST:-0.0.0.0}:\${APP_PORT:-8090}" \
  --workers 1 \
  --threads 4 \
  --timeout 180 \
  --access-logfile - \
  --error-logfile - \
  dividend_watcher.web:app
