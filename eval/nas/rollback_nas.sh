#!/bin/bash
# Undo eval/nas/deploy_nas.sh, in two levels:
#
#   eval/nas/rollback_nas.sh          back to the Mac: NAS watcher -> dry run, NAS reader -> standby (.env), the Mac
#                                     watcher and dashboard restarted. Then Dockge: Deploy (the NAS ones go quiet).
#   eval/nas/rollback_nas.sh --all    also take the NAS services out of compose.yaml and the NAS key off the Pi.
#                                     First stop postits-watch and postits-reader in Dockge (or after the Deploy,
#                                     remove them there). Restores compose.yaml from the backup made by the setup.
#
# Everything restored is backed up again first (…rollback-<time>). Files on the Mac (watch.py tunnel fix,
# dashboard.py todos, todos.py) are kept: they are compatible with the old setup.
set -euo pipefail
REPO="$HOME/dev/bench"
STACK=/Volumes/docker/stacks/deskthing
PI=pi@deskpi.local
PIKEY="$HOME/.ssh/id_ed25519_bench"
TS=$(date +%Y%m%d-%H%M%S)
cd "$REPO"
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
[ -d "$STACK" ] || { echo "the NAS share is not mounted"; exit 1; }

say "stack .env: NAS watcher dry run, reader standby (backup .env.rollback-$TS)"
cp -p "$STACK/.env" "$STACK/.env.rollback-$TS"
python3 - "$STACK/.env" <<'EOF'
import sys
p = sys.argv[1]
want = {"POSTITS_WATCH_MODE": "dry", "POSTITS_READER": "standby"}
lines = [l for l in open(p).read().splitlines() if l.split("=", 1)[0] not in want]
lines += ["%s=%s" % kv for kv in want.items()]
open(p, "w").write("\n".join(lines) + "\n")
EOF

say "Mac watcher and dashboard"
mkdir -p logs
if pgrep -f 'postits/watch.py --pi' >/dev/null; then echo "watcher already running"; else
  nohup uv run postits/watch.py --pi "$PI" --gesture tap > "logs/watch-$TS.log" 2>&1 &
  echo "watcher started (log logs/watch-$TS.log)"
fi
if pgrep -f 'postits/dashboard.py' >/dev/null; then echo "dashboard already running"; else
  POSTITS_MODEL=claude-sonnet-5-5 POSTITS_PROMPT=p4 POSTITS_BUDGET_USD=10 \
    nohup uv run postits/dashboard.py --effort low > "logs/dashboard-$TS.log" 2>&1 &
  echo "dashboard started (log logs/dashboard-$TS.log)"
fi

if [ "${1:-}" = "--all" ]; then
  say "compose.yaml: back to before the post-it services"
  B=$(ls -t "$STACK"/compose.yaml.bak-* 2>/dev/null | tail -1)      # the oldest backup = before the first setup
  if [ -n "$B" ] && grep -q "postits-watch:" "$STACK/compose.yaml"; then
    cp -p "$STACK/compose.yaml" "$STACK/compose.yaml.rollback-$TS"
    cp -p "$B" "$STACK/compose.yaml"
    grep -q "postits-watch:" "$STACK/compose.yaml" && { echo "backup $B still has the services?"; exit 1; }
    echo "restored from $B"
  else
    echo "nothing to restore"
  fi
  say "Pi: remove the NAS key line (backup ~/.ssh/authorized_keys.rollback-$TS)"
  KEYB64=$(awk '{print $2}' "$STACK/postits/ssh/id_ed25519.pub")
  [ ${#KEYB64} -gt 40 ] || { echo "can't read the NAS public key: not touching authorized_keys"; exit 1; }
  ssh -o BatchMode=yes -i "$PIKEY" "$PI" "cp -p ~/.ssh/authorized_keys ~/.ssh/authorized_keys.rollback-$TS && grep -v '$KEYB64' ~/.ssh/authorized_keys.rollback-$TS > ~/.ssh/authorized_keys; chmod 600 ~/.ssh/authorized_keys; wc -l < ~/.ssh/authorized_keys"
  echo "(the app, data and key files under $STACK/postits* are left in place; delete them by hand if wanted)"
fi
echo "$TS rollback ${1:-}" >> eval/nas/.last_deploy
say "NEXT (you): Dockge -> deskthing -> Deploy"
