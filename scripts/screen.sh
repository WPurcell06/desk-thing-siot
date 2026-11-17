#!/usr/bin/env bash
# Switch the Pi touchscreen's backlight off or on from the Mac. No sudo: the backlight file is writable by the user.
#   ./scripts/screen.sh off      backlight to 0 (the kiosk and the recorder keep running)
#   ./scripts/screen.sh on       full brightness
#   ./scripts/screen.sh dim      about a quarter brightness (good at night)
#   ./scripts/screen.sh status
# Note: with the backlight off a touch still reaches the page, so tap only after "on".
set -euo pipefail
HOST=${BENCH_HOST:-pi@deskpi.local}
SSH="ssh -i $HOME/.ssh/id_ed25519_bench -o BatchMode=yes -o ConnectTimeout=8"
case "${1:-status}" in
  off)    LEVEL=0 ;;
  on)     LEVEL=max ;;
  dim)    LEVEL=quarter ;;
  status) LEVEL=status ;;
  *) echo "usage: $0 on|off|dim|status"; exit 1 ;;
esac
$SSH "$HOST" "B=\$(ls -d /sys/class/backlight/* | head -1); MAX=\$(cat \$B/max_brightness)
case '$LEVEL' in
  status)  ;;
  max)     echo \$MAX > \$B/brightness ;;
  quarter) echo \$((MAX/4)) > \$B/brightness ;;
  *)       echo $LEVEL > \$B/brightness ;;
esac
echo \"backlight \$(cat \$B/brightness) of \$MAX\""
