#!/bin/sh
set -eu

: "${DATABASE_URL:?DATABASE_URL is required}"
secret="${AUTH_TOKEN_SECRET:-}"
if [ "${#secret}" -lt 32 ] || [ "${secret#CHANGE_ME}" != "$secret" ]; then
  echo "AUTH_TOKEN_SECRET must be a non-placeholder secret of at least 32 characters" >&2
  exit 2
fi
workers="${UVICORN_WORKERS:-4}"
case "$workers" in
  ''|*[!0-9]*|0) echo "UVICORN_WORKERS must be a positive integer" >&2; exit 2 ;;
esac

python /app/scripts/migrate.py
exec uvicorn docguru_backend.app:app \
  --app-dir /app/src \
  --host 0.0.0.0 \
  --port 8000 \
  --workers "$workers" \
  --proxy-headers \
  --forwarded-allow-ips="*"
