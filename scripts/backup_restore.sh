#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
[[ -f .env ]] || { echo "Missing bundle .env" >&2; exit 1; }
env_value() {
  python3 - "$1" .env <<'PY'
from pathlib import Path
import shlex, sys
key, path = sys.argv[1:]
for line in Path(path).read_text().splitlines():
    name, sep, value = line.partition('=')
    if sep and name == key:
        parts = shlex.split(value, comments=False, posix=True)
        print(parts[0] if parts else '')
        break
PY
}
QDRANT_URL="${QDRANT_URL:-$(env_value QDRANT_URL)}"
QDRANT_URL="${QDRANT_URL:-http://localhost:6333}"
QDRANT_COLLECTION="${QDRANT_COLLECTION:-$(env_value QDRANT_COLLECTION)}"
QDRANT_COLLECTION="${QDRANT_COLLECTION:-docsearch_prod}"
BACKUP_ROOT="${BACKUP_ROOT:-$(env_value BACKUP_ROOT)}"
BACKUP_ROOT="${BACKUP_ROOT:-/mnt/nvme/docguru/backups}"
BACKUP_QUIESCE_HOOK="${BACKUP_QUIESCE_HOOK:-}"
BACKUP_RESUME_HOOK="${BACKUP_RESUME_HOOK:-}"
COMPOSE=(docker compose --env-file "$ROOT_DIR/.env" -f "$ROOT_DIR/compose/docker-compose.yml")

with_quiesced_ingest() {
  [[ -x "$BACKUP_QUIESCE_HOOK" && -x "$BACKUP_RESUME_HOOK" ]] || {
    echo "Set executable BACKUP_QUIESCE_HOOK and BACKUP_RESUME_HOOK in .env" >&2; exit 1;
  }
  "$BACKUP_QUIESCE_HOOK"
  trap '"$BACKUP_RESUME_HOOK"' EXIT
  "$@"
  trap - EXIT
  "$BACKUP_RESUME_HOOK"
}

trim_sets() {
  python3 - "$1" "$2" <<'PY'
from pathlib import Path
import shutil, sys
root, keep = Path(sys.argv[1]), int(sys.argv[2])
folders = sorted((p for p in root.iterdir() if p.is_dir() and
                  (p / "postgres.dump").is_file() and (p / "qdrant.snapshot").is_file() and
                  (p / "SHA256SUMS").is_file()), key=lambda p: p.name) if root.exists() else []
for expired in folders[:-keep]:
    shutil.rmtree(expired)
PY
}

backup_inner() {
  local stamp="$1" daily="$BACKUP_ROOT/daily/$stamp" response snapshot
  mkdir -p "$daily"
  "${COMPOSE[@]}" exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$daily/postgres.dump"
  response="$(curl -fsS -X POST "$QDRANT_URL/collections/$QDRANT_COLLECTION/snapshots")"
  snapshot="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["name"])' <<< "$response")"
  curl -fsS "$QDRANT_URL/collections/$QDRANT_COLLECTION/snapshots/$snapshot" -o "$daily/qdrant.snapshot"
  curl -fsS -X DELETE "$QDRANT_URL/collections/$QDRANT_COLLECTION/snapshots/$snapshot" >/dev/null
  (cd "$daily" && sha256sum postgres.dump qdrant.snapshot > SHA256SUMS)
  echo "Created paired backup files: $daily"
  trim_sets "$BACKUP_ROOT/daily" 7
}

weekly() {
  local source
  source="$(find "$BACKUP_ROOT/daily" -mindepth 1 -maxdepth 1 -type d -print 2>/dev/null | sort | tail -n 1)"
  [[ -n "$source" && -f "$source/SHA256SUMS" ]] || { echo "No complete daily backup to promote" >&2; exit 1; }
  (cd "$source" && sha256sum -c SHA256SUMS)
  mkdir -p "$BACKUP_ROOT/weekly"
  cp -a "$source" "$BACKUP_ROOT/weekly/$(basename "$source")"
  trim_sets "$BACKUP_ROOT/weekly" 4
  echo "Promoted paired backup set to weekly retention: $source"
}

restore_inner() {
  local set_dir="$1" answer
  [[ -f "$set_dir/postgres.dump" && -f "$set_dir/qdrant.snapshot" && -f "$set_dir/SHA256SUMS" ]] || {
    echo "Backup set is incomplete: $set_dir" >&2; exit 1;
  }
  (cd "$set_dir" && sha256sum -c SHA256SUMS)
  read -r -p "Restore PostgreSQL and overwrite Qdrant collection $QDRANT_COLLECTION? Type RESTORE: " answer
  [[ "$answer" == "RESTORE" ]] || { echo "Restore cancelled"; return 1; }
  "${COMPOSE[@]}" exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < "$set_dir/postgres.dump"
  curl -fsS -X POST "$QDRANT_URL/collections/$QDRANT_COLLECTION/snapshots/upload" \
    -F "snapshot=@$set_dir/qdrant.snapshot"
  "${COMPOSE[@]}" exec -T postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
  curl -fsS "$QDRANT_URL/readyz"
  local python="python3" audit
  [[ ! -x "$ROOT_DIR/.venv/bin/python" ]] || python="$ROOT_DIR/.venv/bin/python"
  audit="$("$python" scripts/run_maintenance.py --job drift-audit --dry-run)"
  python3 - "$audit" <<'PY'
import json, sys
result = json.loads(sys.argv[1])["drift_audit"]
problems = {key: result[key] for key in ("missing_in_qdrant", "orphaned_in_qdrant", "collection_contract_issues") if result[key]}
if problems:
    print(json.dumps(problems, indent=2), file=sys.stderr)
    raise SystemExit("Restored metadata and vectors do not match; keep ingestion quiesced")
PY
  echo "Restore health and metadata/vector drift audit passed."
}

case "${1:-}" in
  backup)
    stamp="$(date -u +%Y-%m-%dT%H%M%SZ)"
    with_quiesced_ingest backup_inner "$stamp"
    ;;
  weekly)
    weekly
    ;;
  restore)
    [[ -n "${2:-}" ]] || { echo "Usage: $0 restore BACKUP_SET_DIR" >&2; exit 2; }
    with_quiesced_ingest restore_inner "$2"
    ;;
  *) echo "Usage: $0 backup | weekly | restore BACKUP_SET_DIR" >&2; exit 2;;
esac
