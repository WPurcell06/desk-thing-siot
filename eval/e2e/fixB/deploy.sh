#!/usr/bin/env bash
# Fix B: ignore taps made by the dial. Run from anywhere on the Mac:  bash ~/dev/bench/eval/e2e/fixB/deploy.sh
#  1. recorder on the Pi: back up, install recorder_api.py + POST /api/dial, compile-check, restart desk-recorder, check
#  2. watcher on the Mac: stop it (Ctrl+C equivalent), apply the dial gate on top of the reconnect patch, start it here
# Each step checks md5s first and stops on anything unexpected. Undo: bash ~/dev/bench/eval/e2e/fixB/rollback.sh
set -euo pipefail
cd ~/dev/bench
PI=pi@deskpi.local
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=8 -i ~/.ssh/id_ed25519_bench "$PI")
SCP=(scp -q -o BatchMode=yes -o ConnectTimeout=8 -i ~/.ssh/id_ed25519_bench)
TS=$(date +%Y%m%d-%H%M%S)
REC_BASE=05fc5c608fa8d40c91ee662337aa95b9      # recorder_api.py deployed on 9 Dec 03:33
W_ORIG=a1561669e2f9d1a0e2860aea231cd4d0        # watch.py before the reconnect patch
W_A=568db1d087788cfd21e61353b104adfc           # + watch_reconnect.patch
W_B=01379f063e0319a029f2e43c91318815           # + watch_dial_gate.patch
D=eval/e2e/fixB
mkdir -p postits/backups hub/backups
echo "$TS" > $D/.last_deploy

echo "== 1. recorder =="
[ "$(md5 -q hub/recorder_api.py)" = "$REC_BASE" ] || { echo "local hub/recorder_api.py is not the deployed version: stopping"; exit 1; }
PI_MD5=$("${SSH[@]}" "md5sum ~/bench/hub/recorder_api.py" | cut -d' ' -f1)
[ "$PI_MD5" = "$REC_BASE" ] || { echo "recorder_api.py on the Pi is $PI_MD5, expected $REC_BASE: stopping"; exit 1; }
NEW=$(mktemp -t recorder_api).py
patch -s -o "$NEW" hub/recorder_api.py < $D/recorder_dial.patch
python3 -m py_compile "$NEW"
"${SSH[@]}" "mkdir -p ~/bench/hub-backup-$TS && cp -p ~/bench/hub/recorder_api.py ~/bench/hub-backup-$TS/"
"${SCP[@]}" "$NEW" "$PI:bench/hub/recorder_api.py.new"
"${SSH[@]}" "cd ~/bench/hub && python3 -m py_compile recorder_api.py.new && mv recorder_api.py.new recorder_api.py && systemctl --user restart desk-recorder"
echo "restarted desk-recorder; waiting for the API"
ok=""
for i in $(seq 1 20); do
  sleep 1
  if "${SSH[@]}" "curl -sf -m2 http://127.0.0.1:8765/api/dial >/dev/null && curl -sf -m2 http://127.0.0.1:8765/api/cam/status >/dev/null"; then ok=1; break; fi
done
[ -n "$ok" ] || { echo "recorder API did not come back: run eval/e2e/fixB/rollback.sh"; exit 1; }
"${SSH[@]}" "systemctl --user is-active desk-recorder; md5sum ~/bench/hub/recorder_api.py"
cp -p hub/recorder_api.py hub/backups/recorder_api.py.$TS && cp "$NEW" hub/recorder_api.py    # keep the repo copy in step
echo "recorder OK (Pi backup: ~/bench/hub-backup-$TS)"

echo "== 2. watcher =="
W=$(md5 -q postits/watch.py)
cp -p postits/watch.py postits/backups/watch.py.pre-dialgate-$TS
if [ "$W" = "$W_ORIG" ]; then patch -s -p0 < eval/e2e/watch_reconnect.patch; W=$(md5 -q postits/watch.py); fi
[ "$W" = "$W_A" ] || { echo "postits/watch.py is $W, not the reconnect version: stopping (recorder is already updated, which is harmless)"; exit 1; }
patch -s -p0 < $D/watch_dial_gate.patch
python3 -m py_compile postits/watch.py
[ "$(md5 -q postits/watch.py)" = "$W_B" ] || { echo "patched watch.py md5 unexpected"; exit 1; }
if pgrep -f 'postits/watch.py --pi' >/dev/null; then
  echo "stopping the running watcher (same as Ctrl+C)"
  pkill -INT -f 'postits/watch.py --pi' || true
  for i in $(seq 1 10); do pgrep -f 'postits/watch.py --pi' >/dev/null || break; sleep 1; done
  pkill -f 'postits/watch.py --pi' 2>/dev/null || true
  sleep 1
fi
echo "starting the watcher here (Ctrl+C stops it). Dial turns should print: ignored: dial turned within 600 ms"
exec uv run postits/watch.py --pi "$PI" --gesture tap
