#!/usr/bin/env bash
# Two-way dd_hub sync via rclone bisync (Issues 182 + 189).
# Runs every 10 minutes via cron; excludes /vault/lease.json (owned by sync-lease.sh).
#
# Safety invariants (rclone v1.60.1-DEV compatible):
#   - flock per job (no overlap)
#   - log file created/appended even on failure; exact exit code propagated (no masking)
#   - NO unsupported flags (--conflict-resolve / --conflict-loser removed)
#   - dry-run pre-flight runs against an isolated temp copy of WORKDIR so a transient
#     dry-run error (e.g. Drive 403) can NEVER rename/destroy real .path1.lst/.path2.lst
#   - mass-delete abort guard (aborts exit 2 if dry-run deletes > MAX_DELETES)
#   - local timestamped backups of any local file about to be overwritten or deleted
#   - guarded auto-resync recovery (Issue 189): when real bisync aborts ONLY because
#     prior Path1/Path2 listings are missing ("Must run --resync to recover"), runs a
#     guarded --resync (--resync --dry-run -> MAX_DELETES guard -> backups -> --resync)
#
# Usage:
#   sync-gdrive.sh            # normal 10-min two-way bisync (dry-run -> guard -> backup -> bisync)
#   sync-gdrive.sh --dry-run  # dry-run only (no writes, no auto-resync)
#   sync-gdrive.sh --resync   # explicit one-time baseline resync (operator-invoked)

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
AUTO_RESYNC="${RCLONE_AUTO_RESYNC:-1}"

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

mkdir -p "$WORKDIR"

BASE_FLAGS=(
  --filters-file "$FILTERS_FILE"
  --transfers 4
  --drive-chunk-size 64M
  --check-sync true
  --verbose
)

DRY_OUT="$(mktemp /tmp/rclone_bisync_dry.XXXXXX.log)"
RUN_OUT="$(mktemp /tmp/rclone_bisync_run.XXXXXX.log)"
DRY_WORKDIR="$(mktemp -d /tmp/rclone_bisync_dry_wd.XXXXXX)"
cleanup() { rm -rf "$DRY_OUT" "$RUN_OUT" "$DRY_WORKDIR"; }
trap cleanup EXIT

seed_dry_workdir() {
  rm -rf "$DRY_WORKDIR"/*
  if [ -d "$WORKDIR" ]; then
    cp -a "$WORKDIR"/. "$DRY_WORKDIR"/ 2>/dev/null || true
  fi
}

needs_resync_recovery() {
  local logfile="$1"
  grep -Eq "cannot find prior Path1 or Path2 listings|Must run --resync to recover" "$logfile"
}

backup_planned_files() {
  local dry_log="$1"
  local tag_suffix="$2"
  local run_tag
  run_tag="$(date -u +%Y%m%d-%H%M%S)${tag_suffix}"
  local bak_dir="$BACKUP_ROOT/$run_tag"
  local count=0
  while IFS= read -r relpath; do
    [ -z "$relpath" ] && continue
    local src="$LOCAL_DIR/$relpath"
    if [ -f "$src" ]; then
      local dst="$bak_dir/$relpath"
      mkdir -p "$(dirname "$dst")"
      cp -p "$src" "$dst"
      count=$((count + 1))
    fi
  done < <(
    python3 - "$dry_log" <<'PY'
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
  if [ "$count" -gt 0 ]; then
    log "BACKUP: saved $count local file(s) to $bak_dir"
  fi
  echo "$count"
}

run_guarded_sync() {
  local resync_flag="$1"
  local label="$2"
  local bak_suffix="$3"

  local flags=("${BASE_FLAGS[@]}")
  if [ "$resync_flag" -eq 1 ]; then
    flags+=(--resync)
  fi

  # Step 1: Dry-run pre-flight in an isolated copy of WORKDIR (Issue 189: a failed
  # dry-run can never rename/destroy real .path1.lst/.path2.lst in $WORKDIR).
  seed_dry_workdir
  "$RCLONE_BIN" bisync "$LOCAL_DIR" "$REMOTE_DIR" "${flags[@]}" --workdir "$DRY_WORKDIR" --dry-run >"$DRY_OUT" 2>&1
  local dry_rc=$?
  if [ "$dry_rc" -ne 0 ]; then
    log "FAIL (exit $dry_rc): ${label} dry-run pre-flight failed"
    sed 's/^/  [dry-run] /' "$DRY_OUT" >> "$LOG_FILE"
    return "$dry_rc"
  fi

  # Step 2: Mass-delete abort guard (parse dry-run output)
  local del_count copy_count
  del_count="$(grep -c "Skipped delete as --dry-run is set" "$DRY_OUT" || true)"
  copy_count="$(grep -c "Skipped copy as --dry-run is set" "$DRY_OUT" || true)"
  log "${label} DRY-RUN OK: planned copies=$copy_count deletes=$del_count (max_deletes=$MAX_DELETES)"

  if [ "$del_count" -gt "$MAX_DELETES" ]; then
    log "ABORT (exit 2): ${label} planned delete count ($del_count) exceeds MAX_DELETES ($MAX_DELETES) -- refusing silent mass delete"
    grep "Skipped delete as --dry-run is set" "$DRY_OUT" | sed 's/^/  [would-delete] /' >> "$LOG_FILE"
    return 2
  fi

  if [ "$DRY_RUN_ONLY" -eq 1 ]; then
    grep -E "Skipped (copy|delete) as --dry-run is set|Bisync successful" "$DRY_OUT" | sed 's/^/  [dry-run] /' >> "$LOG_FILE" || true
    log "DONE (dry-run only): exit 0"
    return 0
  fi

  # Step 3: Local timestamped backups of any local file about to be overwritten or deleted
  local backup_count
  backup_count="$(backup_planned_files "$DRY_OUT" "$bak_suffix")"

  # Step 4: Execute real two-way rclone bisync against real WORKDIR
  "$RCLONE_BIN" bisync "$LOCAL_DIR" "$REMOTE_DIR" "${flags[@]}" --workdir "$WORKDIR" --max-delete "$MAX_DELETES" >"$RUN_OUT" 2>&1
  local run_rc=$?
  if [ "$run_rc" -ne 0 ]; then
    log "FAIL (exit $run_rc): ${label} rclone bisync failed"
    sed 's/^/  [bisync] /' "$RUN_OUT" >> "$LOG_FILE"
    return "$run_rc"
  fi

  grep -E "Transferred:|Bisync successful|ERROR|NOTICE:.*conflict" "$RUN_OUT" | sed 's/^/  [bisync] /' >> "$LOG_FILE" || true
  log "OK: ${label} completed (copies=$copy_count deletes=$del_count backups=$backup_count)"
  return 0
}

log "START: bisync local=$LOCAL_DIR remote=$REMOTE_DIR dry_only=$DRY_RUN_ONLY resync=$DO_RESYNC auto_resync=$AUTO_RESYNC max_deletes=$MAX_DELETES"

run_guarded_sync "$DO_RESYNC" "bisync" ""
RC=$?
if [ "$RC" -eq 0 ]; then
  exit 0
fi

# Issue 189: Guarded auto-resync recovery ONLY when prior listings are missing
# (and not in --dry-run-only mode, not already an explicit --resync, and enabled).
if [ "$DRY_RUN_ONLY" -eq 0 ] && [ "$DO_RESYNC" -eq 0 ] && [ "$AUTO_RESYNC" -eq 1 ]; then
  if needs_resync_recovery "$DRY_OUT" || needs_resync_recovery "$RUN_OUT"; then
    log "AUTO-RESYNC: missing prior bisync listings detected -- starting guarded --resync recovery"
    run_guarded_sync 1 "AUTO-RESYNC" "-autoresync"
    REC_RC=$?
    if [ "$REC_RC" -ne 0 ]; then
      log "FAIL (exit $REC_RC): AUTO-RESYNC recovery failed"
      exit "$REC_RC"
    fi
    exit 0
  fi
fi

exit "$RC"
