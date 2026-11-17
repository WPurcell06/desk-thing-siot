#!/bin/bash
# Nightly copy of the Pi's raw files (the source of truth) to the Mac, then to the NAS, then a health check.
#   scripts/sync_pi_data.sh [run-id]          # default week1
# Stage 1: Pi -> data/raw/pi/<run>/ on the Mac (rsync over SSH, no sudo, safe to repeat).
# Stage 2: Mac -> NAS share (/Volumes/docker/stacks/deskthing/raw/<run>/pi/) when that share is mounted; otherwise it is skipped
#          and the next run catches up. Stage 3: tools/health_check.py writes logbook/health/<date>.md.
# Never deletes anything on either side. Scheduled by scripts/install_nightly.sh.
set -u
RUN=${1:-week1}
cd "$(dirname "$0")/.."
HOST=${BENCH_HOST:-pi@deskpi.local}
KEY=${BENCH_KEY:-$HOME/.ssh/id_ed25519_bench}
LOCAL=data/raw/pi/$RUN
NAS=/Volumes/docker/stacks/deskthing/raw/$RUN/pi
LOG=logs/sync-$(date +%Y%m%d).log
mkdir -p "$LOCAL" logs logbook/health
{
  echo "== $(date '+%F %T') sync $RUN"
  if rsync -a --partial --timeout=60 -e "ssh -i $KEY -o BatchMode=yes -o ConnectTimeout=15" "$HOST:bench-data/$RUN/" "$LOCAL/"; then
    echo "pi -> mac ok: $(find "$LOCAL" -type f | wc -l | tr -d ' ') files, $(du -sh "$LOCAL" | cut -f1)"
  else
    echo "pi -> mac FAILED (rc=$?); Pi unreachable or powered off"
  fi
  if [ -d /Volumes/docker/stacks/deskthing ]; then
    mkdir -p "$NAS" && rsync -rt --partial --timeout=60 "$LOCAL/" "$NAS/" && echo "mac -> nas ok: $NAS" || echo "mac -> nas FAILED"
  else
    echo "NAS share not mounted: skipped (connect to smb://nas.local/docker in Finder)"
  fi
  .venv/bin/python tools/health_check.py --run-id "$RUN" --env-file hub/deploy/.env.local --write
} >> "$LOG" 2>&1
tail -n 25 "$LOG"
