#!/usr/bin/env bash
# Undo fix B (deploy.sh): restore recorder_api.py on the Pi + restart it, restore watch.py (keeps the reconnect patch),
# then start the watcher here.  bash ~/dev/bench/eval/e2e/fixB/rollback.sh
set -euo pipefail
cd ~/dev/bench
PI=pi@deskpi.local
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=8 -i ~/.ssh/id_ed25519_bench "$PI")
TS=$(cat eval/e2e/fixB/.last_deploy)

echo "== recorder: restoring ~/bench/hub-backup-$TS/recorder_api.py =="
"${SSH[@]}" "cp -p ~/bench/hub-backup-$TS/recorder_api.py ~/bench/hub/recorder_api.py && systemctl --user restart desk-recorder"
sleep 4
"${SSH[@]}" "systemctl --user is-active desk-recorder; md5sum ~/bench/hub/recorder_api.py; curl -s -m3 -o /dev/null -w 'api %{http_code}\n' http://127.0.0.1:8765/api/cam/status"
[ -f hub/backups/recorder_api.py.$TS ] && cp -p hub/backups/recorder_api.py.$TS hub/recorder_api.py

echo "== watcher: restoring postits/backups/watch.py.pre-dialgate-$TS =="
cp -p postits/backups/watch.py.pre-dialgate-$TS postits/watch.py
md5 -q postits/watch.py
if pgrep -f 'postits/watch.py --pi' >/dev/null; then
  pkill -INT -f 'postits/watch.py --pi' || true
  for i in $(seq 1 10); do pgrep -f 'postits/watch.py --pi' >/dev/null || break; sleep 1; done
  pkill -f 'postits/watch.py --pi' 2>/dev/null || true
  sleep 1
fi
exec uv run postits/watch.py --pi "$PI" --gesture tap
