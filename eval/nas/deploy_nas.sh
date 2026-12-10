#!/bin/bash
# Move the post-it watcher (tap/hand check) and reader to the NAS deskthing stack. Run from anywhere on the Mac.
#
#   eval/nas/deploy_nas.sh            1. set up: watch.py tunnel fix, Pi key line, app + data + .env + compose on the share
#                                        -> then Dockge: deskthing -> Deploy. The NAS watcher runs as a DRY RUN next to
#                                        the Mac one, and the NAS reader waits on standby.
#   eval/nas/deploy_nas.sh compare    2. after ~5 double taps and some dial turns: Mac vs NAS decisions, tap by tap
#   eval/nas/deploy_nas.sh switch     3. NAS goes live: final data copy, .env live/on, stops the Mac watcher + dashboard
#                                        -> then Dockge: Deploy again, and do 3 confirm double taps
#   eval/nas/deploy_nas.sh mac-reader    (instead of 3, if the NAS isn't ready) restart the Mac dashboard on the new code
#                                        (server-side to-dos, prompt p4), so live reads carry "todos" now
#   eval/nas/rollback_nas.sh             undo (see that file)
#
# Every file it changes is backed up first with the same timestamp (written to eval/nas/.last_deploy).
# It never prints the API key.
set -euo pipefail
REPO="$HOME/dev/bench"
STACK=/Volumes/docker/stacks/deskthing
PI=pi@deskpi.local
PIKEY="$HOME/.ssh/id_ed25519_bench"
TS=$(date +%Y%m%d-%H%M%S)
cd "$REPO"
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { printf '\033[31mSTOP: %s\033[0m\n' "$*"; exit 1; }
pissh() { ssh -o BatchMode=yes -i "$PIKEY" "$PI" "$@"; }
[ -d "$STACK" ] || die "the NAS share is not mounted at /Volumes/docker"

WATCH_LIVE=01379f063e0319a029f2e43c91318815     # reconnect + dial gate (running now)
WATCH_COMPAT=c22112de2bccfe4e3a0cb450c9b8fd69   # + tunnel() for dashboard.py

watch_compat() {
  say "watch.py: put tunnel() back for dashboard.py (the running watcher needs no restart)"
  local m; m=$(md5 -q postits/watch.py)
  if [ "$m" = "$WATCH_COMPAT" ]; then echo "already applied"; return; fi
  [ "$m" = "$WATCH_LIVE" ] || die "postits/watch.py is not the version I expect ($m)"
  cp -p postits/watch.py "postits/backups/watch.py.pre-compat-$TS"
  patch -p0 --no-backup-if-mismatch < eval/e2e/watch_tunnel_compat.patch
  [ "$(md5 -q postits/watch.py)" = "$WATCH_COMPAT" ] || { cp -p "postits/backups/watch.py.pre-compat-$TS" postits/watch.py; die "patch result unexpected; restored"; }
  echo "ok (backup postits/backups/watch.py.pre-compat-$TS)"
}

env_set() {   # env_set KEY VALUE: set or replace one line of the stack .env
  python3 - "$STACK/.env" "$1" "$2" <<'EOF'
import sys
p, k, v = sys.argv[1:]
lines = [l for l in open(p).read().splitlines() if not l.startswith(k + "=")]
lines.append("%s=%s" % (k, v))
open(p, "w").write("\n".join(lines) + "\n")
EOF
}
env_has() { grep -q "^$1=." "$STACK/.env"; }

ask_key() {
  env_has ANTHROPIC_API_KEY && { echo "ANTHROPIC_API_KEY already in the stack .env"; return 0; }
  echo "The NAS reader needs an Anthropic API key (the Mac uses your 'ant auth login', which shouldn't be copied:"
  echo "two machines refreshing one login can sign the Mac out). Make one at console.anthropic.com -> API keys,"
  echo "ideally with a spend limit, and paste it here (hidden). Press Enter to skip for now."
  local k; read -r -s -p "API key: " k; echo
  [ -n "$k" ] || { echo "skipped: the reader stays on standby until a key is set"; return 1; }
  case "$k" in sk-ant-*) ;; *) die "that doesn't look like an Anthropic key (sk-ant-...)";; esac
  env_set ANTHROPIC_API_KEY "$k"; unset k
  echo "saved to the stack .env (not shown)"
}

copy_app() {
  say "app files -> $STACK/postits/app"
  local A="$STACK/postits/app"
  [ -d "$A" ] && cp -Rp "$A" "$STACK/postits/app.bak-$TS"
  mkdir -p "$A/data/models"
  for f in watch.py detect.py tapmodel.py dashboard.py dashboard.html extract.py common.py evaluate.py style_profile.py todos.py context.md; do
    cp -p "postits/$f" "$A/$f"
  done
  cp -p postits/data/models/hand_landmarker.task "$A/data/models/"
  ( cd "$A" && python3 -m py_compile watch.py dashboard.py todos.py extract.py common.py && rm -rf __pycache__ )
  [ "$(md5 -q "$A/watch.py")" = "$WATCH_COMPAT" ] || die "app/watch.py is not the patched version"
  echo "ok"
}

record() { echo "$TS $1" >> eval/nas/.last_deploy; }

case "${1:-setup}" in
setup)
  watch_compat

  say "Pi: allow the NAS key to forward to the recorder only (127.0.0.1:8765, no shell)"
  PUB=$(cat "$STACK/postits/ssh/id_ed25519.pub")
  LINE="restrict,port-forwarding,permitopen=\"127.0.0.1:8765\",command=\"/bin/false\" $PUB"
  KEYB64=$(echo "$PUB" | awk '{print $2}')
  if pissh "grep -q '$KEYB64' ~/.ssh/authorized_keys"; then
    echo "already there"
  else
    pissh "cp -p ~/.ssh/authorized_keys ~/.ssh/authorized_keys.bak-$TS && printf '%s\n' '$LINE' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
    echo "added (backup on the Pi: ~/.ssh/authorized_keys.bak-$TS)"
  fi
  say "check the restriction from this Mac with the NAS key"
  NK=$(mktemp -d); cp "$STACK/postits/ssh/id_ed25519" "$NK/k"; chmod 600 "$NK/k"
  NOPT=(-o BatchMode=yes -o IdentitiesOnly=yes -o UserKnownHostsFile="$STACK/postits/ssh/known_hosts" -o ConnectTimeout=8 -i "$NK/k")
  if ssh "${NOPT[@]}" wpurcell@192.0.2.10 true 2>/dev/null; then rm -rf "$NK"; die "the NAS key can run commands on the Pi: not restricted"; fi
  echo "  shell refused: ok"
  ssh "${NOPT[@]}" -N -o ExitOnForwardFailure=yes -L 28795:127.0.0.1:8765 -L 28796:127.0.0.1:22 wpurcell@192.0.2.10 & SP=$!
  sleep 3
  curl -s -m4 http://127.0.0.1:28795/api/cam/status >/dev/null && echo "  recorder through the tunnel: ok" || { kill $SP; rm -rf "$NK"; die "recorder not reachable with the NAS key"; }
  if [ -n "$(nc -w3 127.0.0.1 28796 </dev/null 2>/dev/null | head -c 20)" ]; then   # an SSH banner = forwarding to :22 allowed
    kill $SP; rm -rf "$NK"; die "the NAS key can forward to other ports"
  fi
  echo "  other ports refused: ok"
  kill $SP 2>/dev/null; rm -rf "$NK"

  copy_app

  say "data -> $STACK/postits-data (results and labels, so nothing is read twice; photos)"
  D="$STACK/postits-data"; mkdir -p "$D/postits" "$D/snaps" "$D/fingers"
  for f in results.jsonl labels.jsonl adhoc.jsonl profile.json; do
    [ -f "postits/data/$f" ] || continue
    [ -f "$D/postits/$f" ] && cp -p "$D/postits/$f" "$D/postits/$f.bak-$TS"
    cp -p "postits/data/$f" "$D/postits/$f"
  done
  rsync -a data/raw/pi/week1/snaps/ "$D/snaps/"
  echo "ok ($(du -sh "$D" | cut -f1))"

  say "stack .env (backup .env.bak-$TS)"
  cp -p "$STACK/.env" "$STACK/.env.bak-$TS"
  env_set POSTITS_WATCH_MODE dry
  env_set POSTITS_READER standby
  ask_key || true
  echo "POSTITS_WATCH_MODE=dry, POSTITS_READER=standby"

  say "compose.yaml: add postits-watch and postits-reader (backup compose.yaml.bak-$TS)"
  if grep -q "postits-watch:" "$STACK/compose.yaml"; then
    echo "already there"
  else
    cp -p "$STACK/compose.yaml" "$STACK/compose.yaml.bak-$TS"
    python3 - "$STACK/compose.yaml" eval/nas/compose.postits.yaml <<'EOF'
import sys
p, add = sys.argv[1:]
s = open(p).read()
anchor = "volumes:\n  grafana-data:"
assert s.count(anchor) == 1, "compose.yaml layout changed"
s = s.replace(anchor, open(add).read() + anchor)
open(p, "w").write(s)
EOF
    echo "added"
  fi
  record setup
  say "NEXT (you): Dockge -> deskthing -> Deploy"
  echo "The first build takes a few minutes (mediapipe). Then postits-watch logs 'watching ... dry run', and"
  echo "postits-reader says 'on standby'. Do ~5 real double taps and a few dial turns, then: $0 compare"
  ;;

compare)
  python3 eval/nas/compare_decisions.py "${@:2}"
  ;;

switch)
  python3 eval/nas/compare_decisions.py | tail -2
  read -r -p "Switch the post-it camera to the NAS now? [y/N] " yn; [ "$yn" = y ] || exit 0
  env_has ANTHROPIC_API_KEY || ask_key || die "the NAS reader needs the API key"
  copy_app
  say "stop the Mac watcher and dashboard"
  pkill -INT -f 'postits/watch.py --pi' && echo "watcher stopped" || echo "no Mac watcher running"
  pkill -TERM -f 'postits/dashboard.py' && echo "dashboard stopped" || echo "no Mac dashboard running"
  sleep 2
  say "final copy of results/labels and photos (so the NAS doesn't read old photos again)"
  D="$STACK/postits-data"
  for f in results.jsonl labels.jsonl; do
    cp -p "$D/postits/$f" "$D/postits/$f.bak-$TS" 2>/dev/null || true
    cp -p "postits/data/$f" "$D/postits/$f"
  done
  rsync -a data/raw/pi/week1/snaps/ "$D/snaps/"
  cp -p "$STACK/.env" "$STACK/.env.bak-$TS"
  env_set POSTITS_WATCH_MODE live
  env_set POSTITS_READER on
  record switch
  say "NEXT (you): Dockge -> deskthing -> Deploy, then 3 double taps on a note"
  echo "Each should give a photo and a kiosk card within ~10 s. If anything is off: eval/nas/rollback_nas.sh"
  ;;

mac-reader)
  watch_compat
  say "restart the Mac dashboard on the new code (server-side to-dos, prompt p4, Sonnet, effort low, \$10/day)"
  pkill -TERM -f 'postits/dashboard.py' && sleep 2 || true
  mkdir -p logs
  POSTITS_MODEL=claude-sonnet-5-5 POSTITS_PROMPT=p4 POSTITS_BUDGET_USD=10 \
    nohup uv run postits/dashboard.py --effort low > "logs/dashboard-$TS.log" 2>&1 &
  sleep 8
  tail -3 "logs/dashboard-$TS.log"
  curl -s -m3 http://127.0.0.1:8791/ >/dev/null && echo "dashboard up: http://127.0.0.1:8791 (log logs/dashboard-$TS.log)" || die "dashboard not answering: see logs/dashboard-$TS.log"
  record mac-reader
  ;;

*) sed -n 2,14p "$0"; exit 2 ;;
esac
