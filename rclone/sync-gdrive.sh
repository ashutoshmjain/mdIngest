#!/usr/bin/env bash
# Two-way dd_hub sync via rclone bisync (Issue 182).
# Runs every 10 minutes via cron; excludes /vault/lease.json (owned by sync-lease.sh).
#
# Safety invariants (rclone v1.60.1-DEV compatible):
#   - flock per job (no overlap)
#   - log file created/appended even on failure; exact exit code propagated (no masking)
#   - NO unsupported flags (--conflict-resolve / --conflict-loser removed)
#   - dry-run pre-flight BEFORE applying changes
#   - mass-delete abort guard (aborts exit 2 if dry-run deletes > MAX_DELETES)
#   - local timestamped backups of any local file about to be overwritten or deleted
#
# Usage:
#   sync-gdrive.sh            # normal 10-min two-way bisync (dry-run -> guard -> backup -> bisync)
#   sync-gdrive.sh --dry-run  # dry-run only (no writes)
#   sync-gdrive.sh --resync   # explicit one-time baseline resync (operator-invoked only)

set -u -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RCLONE_BIN="${RCLONE_BIN:-/usr/bin/rclone}"
FLOCK_BIN="${FLOCK_BIN:-/usr/bin/flock}"
LOCAL_DIR="${DD_HUB_LOCAL:-/home/amj/gdrive/dd_hub}"
REMOTE_DIR="${DD_HUB_REMOTE:-gdrive:dd_hub}"
FILTERS_FILE="${FILTERS_FILE:-$SCRIPT_DIR/bisync-filters.txt}"
LOG_FILE="${RCLONE_HUB_LOG:-/home/amj/rclone-bisync.log}"
LOCK_FILE="${RCLONE_HUB_LOCK:-/tmp/rclone_bisync.lock}"
BACKUP_ROOT="${RCLONE_BACKUP_ROOT:-/home/amj/rclone-backups/dd_hub}"
MAX_DELETES="${RCLONE_MAX_DELETES:-10}"
WORKDIR="${RCLONE_WORKDIR:-$HOME/.cache/rclone/bisync}"

DRY_RUN_ONLY=0
DO_RESYNC=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN_ONLY=1 ;;
    --resync)  DO_RESYNC=1 ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 64
      ;;
  esac
done

mkdir -p "$(dirname "$LOG_FILE")"
touch "$LOG_FILE"

ts() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }
log() { printf '[%s] %s\n' "$(ts)" "$*" >> "$LOG_FILE"; }

# Non-blocking flock to prevent overlapping 10-minute runs
exec 8>"$LOCK_FILE"
if ! "$FLOCK_BIN" -n 8; then
  log "SKIP: lock busy ($LOCK_FILE)"
  exit 0
fi

if [ ! -x "$RCLONE_BIN" ]; then
  log "FAIL (exit 127): rclone binary not executable at $RCLONE_BIN"
  exit 127
fi
if [ ! -d "$LOCAL_DIR" ]; then
  log "FAIL (exit 2): local dd_hub directory missing: $LOCAL_DIR"
  exit 2
fi
if [ ! -f "$FILTERS_FILE" ]; then
  log "FAIL (exit 2): filters file missing: $FILTERS_FILE"
  exit 2
fi

COMMON_FLAGS=(
  --filters-file "$FILTERS_FILE"
  --workdir "$WORKDIR"
  --transfers 4
  --drive-chunk-size 64M
  --check-sync true
  --verbose
)
if [ "$DO_RESYNC" -eq 1 ]; then
  COMMON_FLAGS+=(--resync)
fi

DRY_OUT="$(mktemp /tmp/rclone_bisync_dry.XXXXXX.log)"
RUN_OUT="$(mktemp /tmp/rclone_bisync_run.XXXXXX.log)"
cleanup() { rm -f "$DRY_OUT" "$RUN_OUT"; }
trap cleanup EXIT

log "START: bisync local=$LOCAL_DIR remote=$REMOTE_DIR dry_only=$DRY_RUN_ONLY resync=$DO_RESYNC max_deletes=$MAX_DELETES"

# Step 1: Dry-run pre-flight
"$RCLONE_BIN" bisync "$LOCAL_DIR" "$REMOTE_DIR" "${COMMON_FLAGS[@]}" --dry-run >"$DRY_OUT" 2>&1
DRY_RC=$?
if [ "$DRY_RC" -ne 0 ]; then
  log "FAIL (exit $DRY_RC): dry-run pre-flight failed"
  sed 's/^/  [dry-run] /' "$DRY_OUT" >> "$LOG_FILE"
  exit "$DRY_RC"
fi

# Step 2: Mass-delete abort guard (parse dry-run output)
DELETE_COUNT="$(grep -c "Skipped delete as --dry-run is set" "$DRY_OUT" || true)"
COPY_COUNT="$(grep -c "Skipped copy as --dry-run is set" "$DRY_OUT" || true)"
log "DRY-RUN OK: planned copies=$COPY_COUNT deletes=$DELETE_COUNT (max_deletes=$MAX_DELETES)"

if [ "$DELETE_COUNT" -gt "$MAX_DELETES" ]; then
  log "ABORT (exit 2): planned delete count ($DELETE_COUNT) exceeds MAX_DELETES ($MAX_DELETES) -- refusing silent mass delete"
  grep "Skipped delete as --dry-run is set" "$DRY_OUT" | sed 's/^/  [would-delete] /' >> "$LOG_FILE"
  exit 2
fi

if [ "$DRY_RUN_ONLY" -eq 1 ]; then
  grep -E "Skipped (copy|delete) as --dry-run is set|Bisync successful" "$DRY_OUT" | sed 's/^/  [dry-run] /' >> "$LOG_FILE" || true
  log "DONE (dry-run only): exit 0"
  exit 0
fi

# Step 3: Local timestamped backups of any local file about to be overwritten or deleted
RUN_TAG="$(date -u +%Y%m%d-%H%M%S)"
BAK_DIR="$BACKUP_ROOT/$RUN_TAG"
BACKUP_COUNT=0
while IFS= read -r relpath; do
  [ -z "$relpath" ] && continue
  src="$LOCAL_DIR/$relpath"
  if [ -f "$src" ]; then
    dst="$BAK_DIR/$relpath"
    mkdir -p "$(dirname "$dst")"
    cp -p "$src" "$dst"
    BACKUP_COUNT=$((BACKUP_COUNT + 1))
  fi
done < <(
  python3 - "$DRY_OUT" <<'PY'
import re, sys
seen = set()
with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as f:
    for line in f:
        m = re.search(r"NOTICE:\s+(.+?):\s+Skipped (?:copy|delete) as --dry-run is set", line)
        if m:
            p = m.group(1).strip()
            if p and p not in seen:
                seen.add(p)
                print(p)
PY
)
if [ "$BACKUP_COUNT" -gt 0 ]; then
  log "BACKUP: saved $BACKUP_COUNT local file(s) to $BAK_DIR"
fi

# Step 4: Execute real two-way rclone bisync
"$RCLONE_BIN" bisync "$LOCAL_DIR" "$REMOTE_DIR" "${COMMON_FLAGS[@]}" --max-delete "$MAX_DELETES" >"$RUN_OUT" 2>&1
RUN_RC=$?
if [ "$RUN_RC" -ne 0 ]; then
  log "FAIL (exit $RUN_RC): rclone bisync failed"
  sed 's/^/  [bisync] /' "$RUN_OUT" >> "$LOG_FILE"
  exit "$RUN_RC"
fi

grep -E "Transferred:|Bisync successful|ERROR|NOTICE:.*conflict" "$RUN_OUT" | sed 's/^/  [bisync] /' >> "$LOG_FILE" || true
log "OK: bisync completed (copies=$COPY_COUNT deletes=$DELETE_COUNT backups=$BACKUP_COUNT)"
exit 0
