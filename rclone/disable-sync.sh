#!/usr/bin/env bash
# One-command disable path for Issue 182 dd_hub cron sync jobs.
# Comments out all sync-lease.sh and sync-gdrive.sh entries in the current user's crontab.

set -euo pipefail

CURRENT="$(crontab -l 2>/dev/null || true)"
if [ -z "$CURRENT" ]; then
  echo "No crontab installed for $(whoami)."
  exit 0
fi

UPDATED="$(printf '%s\n' "$CURRENT" | sed -E '/^[[:space:]]*#/! { /sync-lease\.sh|sync-gdrive\.sh/ s/^/# [disabled] / }')"
printf '%s\n' "$UPDATED" | crontab -
echo "Disabled dd_hub cron sync entries. Current crontab:"
crontab -l
