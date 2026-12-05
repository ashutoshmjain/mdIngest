#!/usr/bin/env bash
# Two-way fast-path sync for dd_hub/vault/lease.json (Issue 182).
# Runs every ~30s via two offset crontab entries (* * * * * and * * * * * sleep 30; ...).
# Compatible with rclone v1.60.1-DEV; uses flock, atomic local replace, logs every
# run (including failures), and propagates non-zero exit codes without masking.

set -u -o pipefail

RCLONE_BIN="${RCLONE_BIN:-/usr/bin/rclone}"
FLOCK_BIN="${FLOCK_BIN:-/usr/bin/flock}"
LEASE_LOCAL="${LEASE_LOCAL:-/home/amj/gdrive/dd_hub/vault/lease.json}"
LEASE_REMOTE="${LEASE_REMOTE:-gdrive:dd_hub/vault/lease.json}"
LEASE_LOG="${LEASE_LOG:-/home/amj/rclone-lease.log}"
LEASE_LOCK="${LEASE_LOCK:-/tmp/rclone_lease.lock}"
LEASE_TIMEOUT="${RCLONE_LEASE_TIMEOUT:-20}"
RCLONE_FAST_FLAGS=(--contimeout 10s --timeout 15s --retries 1 --low-level-retries 2)

mkdir -p "$(dirname "$LEASE_LOG")"
touch "$LEASE_LOG"

ts() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }
log() { printf '[%s] %s\n' "$(ts)" "$*" >> "$LEASE_LOG"; }

# Non-blocking flock to prevent overlap across 30s triggers
exec 9>"$LEASE_LOCK"
if ! "$FLOCK_BIN" -n 9; then
  log "SKIP: lock busy ($LEASE_LOCK)"
  exit 0
fi

TMP_REMOTE="$(mktemp /tmp/rclone_lease_remote.XXXXXX.json)"
TMP_ERR="$(mktemp /tmp/rclone_lease_err.XXXXXX.log)"
cleanup() { rm -f "$TMP_REMOTE" "$TMP_ERR"; }
trap cleanup EXIT

if [ ! -x "$RCLONE_BIN" ]; then
  log "FAIL (exit 127): rclone binary not executable at $RCLONE_BIN"
  exit 127
fi

# Read remote lease.json (non-fatal only if file does not exist yet on Drive)
REMOTE_EXISTS=0
if timeout "$LEASE_TIMEOUT" "$RCLONE_BIN" cat "${RCLONE_FAST_FLAGS[@]}" "$LEASE_REMOTE" >"$TMP_REMOTE" 2>"$TMP_ERR"; then
  if [ -s "$TMP_REMOTE" ]; then
    REMOTE_EXISTS=1
  fi
else
  RC=$?
  ERR_TXT="$(tr '\n' ' ' < "$TMP_ERR" | cut -c1-240)"
  if printf '%s' "$ERR_TXT" | grep -qiE "object not found|directory not found|not found"; then
    REMOTE_EXISTS=0
  else
    log "FAIL (exit $RC): rclone cat $LEASE_REMOTE failed: $ERR_TXT"
    exit "$RC"
  fi
fi

LOCAL_EXISTS=0
if [ -s "$LEASE_LOCAL" ]; then
  LOCAL_EXISTS=1
fi

if [ "$LOCAL_EXISTS" -eq 0 ] && [ "$REMOTE_EXISTS" -eq 0 ]; then
  log "NOOP: neither local nor remote lease.json exists"
  exit 0
fi

# Decide direction by numeric JSON "heartbeat" (fallback: mtime)
DECISION="$(python3 - "$LEASE_LOCAL" "$TMP_REMOTE" "$LOCAL_EXISTS" "$REMOTE_EXISTS" <<'PY'
import json, os, sys

loc_p, rem_p, loc_ex, rem_ex = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])

def read_lease(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return None
        hb = float(d.get("heartbeat") or 0.0)
        return (hb, str(d.get("host") or "?"), str(d.get("app") or "?"), int(d.get("pid") or 0))
    except Exception:
        return None

loc = read_lease(loc_p) if loc_ex else None
rem = read_lease(rem_p) if rem_ex else None

if loc is None and rem is None:
    print("INVALID|both unreadable")
    sys.exit(0)
if loc is None:
    print(f"PULL|remote_only host={rem[1]} app={rem[2]} hb={rem[0]:.3f}")
    sys.exit(0)
if rem is None:
    print(f"PUSH|local_only host={loc[1]} app={loc[2]} hb={loc[0]:.3f}")
    sys.exit(0)

# Compare heartbeat with small epsilon
if rem[0] > loc[0] + 0.001:
    print(f"PULL|remote_newer remote_hb={rem[0]:.3f}({rem[1]}/{rem[2]}) > local_hb={loc[0]:.3f}({loc[1]}/{loc[2]})")
elif loc[0] > rem[0] + 0.001:
    print(f"PUSH|local_newer local_hb={loc[0]:.3f}({loc[1]}/{loc[2]}) > remote_hb={rem[0]:.3f}({rem[1]}/{rem[2]})")
else:
    print(f"NOOP|equal hb={loc[0]:.3f}({loc[1]}/{loc[2]})")
PY
)"

ACTION="${DECISION%%|*}"
DETAIL="${DECISION#*|}"

case "$ACTION" in
  PULL)
    mkdir -p "$(dirname "$LEASE_LOCAL")"
    LOCAL_TMP="${LEASE_LOCAL}.sync.tmp"
    cp "$TMP_REMOTE" "$LOCAL_TMP" && mv -f "$LOCAL_TMP" "$LEASE_LOCAL"
    RC=$?
    if [ "$RC" -ne 0 ]; then
      rm -f "$LOCAL_TMP"
      log "FAIL (exit $RC): atomic write to $LEASE_LOCAL failed ($DETAIL)"
      exit "$RC"
    fi
    log "OK PULL (Drive->WSL): $DETAIL"
    exit 0
    ;;
  PUSH)
    if timeout "$LEASE_TIMEOUT" "$RCLONE_BIN" copyto "${RCLONE_FAST_FLAGS[@]}" "$LEASE_LOCAL" "$LEASE_REMOTE" 2>"$TMP_ERR"; then
      log "OK PUSH (WSL->Drive): $DETAIL"
      exit 0
    else
      RC=$?
      ERR_TXT="$(tr '\n' ' ' < "$TMP_ERR" | cut -c1-240)"
      log "FAIL (exit $RC): rclone copyto $LEASE_LOCAL -> $LEASE_REMOTE failed ($DETAIL): $ERR_TXT"
      exit "$RC"
    fi
    ;;
  NOOP)
    log "OK NOOP: $DETAIL"
    exit 0
    ;;
  *)
    log "FAIL (exit 1): invalid lease comparison ($DECISION)"
    exit 1
    ;;
esac
