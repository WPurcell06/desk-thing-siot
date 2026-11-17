#!/bin/bash
# Install (or remove) the nightly job: copy the Pi's raw files to the Mac and NAS, then write the health report.
#   scripts/install_nightly.sh            # runs every day at 04:00 (a missed run, for example Mac asleep, runs when it wakes)
#   scripts/install_nightly.sh remove
# A per-user launchd agent: no sudo. Output goes to logs/nightly.out and logs/nightly.err.
set -eu
cd "$(dirname "$0")/.."
ROOT=$(pwd)
LABEL=com.deskhub.nightly
PLIST=$HOME/Library/LaunchAgents/$LABEL.plist
WATCH=com.deskhub.watch
WPLIST=$HOME/Library/LaunchAgents/$WATCH.plist
if [ "${1:-}" = "remove" ]; then
  for l in $LABEL $WATCH; do launchctl bootout "gui/$(id -u)/$l" 2>/dev/null || true; done
  rm -f "$PLIST" "$WPLIST"
  echo "removed $LABEL and $WATCH"
  exit 0
fi
mkdir -p "$ROOT/logs" "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$ROOT/scripts/sync_pi_data.sh</string><string>week1</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>4</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>$ROOT/logs/nightly.out</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/nightly.err</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin</string></dict>
</dict></plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed $LABEL: daily at 04:00. Run now with: launchctl kickstart gui/$(id -u)/$LABEL"
# Every 30 minutes: look at the last hour and show a macOS notification only when a NEW fault appears (Pi unreachable, a source silent, a reboot).
cat > "$WPLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$WATCH</string>
  <key>ProgramArguments</key><array><string>$ROOT/.venv/bin/python</string><string>$ROOT/tools/health_check.py</string><string>--run-id</string><string>week1</string><string>--hours</string><string>1</string><string>--notify</string><string>--env-file</string><string>$ROOT/hub/deploy/.env.local</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>StartInterval</key><integer>1800</integer>
  <key>StandardOutPath</key><string>$ROOT/logs/watch.out</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/watch.err</string>
</dict></plist>
EOF
launchctl bootout "gui/$(id -u)/$WATCH" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$WPLIST"
echo "installed $WATCH: every 30 minutes, notifies only on a new fault"
