#!/usr/bin/env bash
# Build XIAO firmware on the Mac (PlatformIO), copy to the Pi, stop the app, flash with esptool, restart.
# Usage: ./scripts/flash-xiao.sh [env]   (default: bench)
set -euo pipefail
cd "$(dirname "$0")/.."
ENV=${1:-bench}
HOST=${BENCH_HOST:-pi@deskpi.local}
SSH="ssh -i $HOME/.ssh/id_ed25519_bench -o BatchMode=yes"
B=firmware/xiao/.pio/build/$ENV
pio run -d firmware/xiao -e "$ENV"
PIOPY=$(head -1 "$(readlink -f "$(command -v pio)")" | sed "s/^#!//")
ESPTOOL=$(ls ~/.platformio/packages/tool-esptoolpy/esptool.py)
BOOTAPP0=$(ls ~/.platformio/packages/framework-arduinoespressif32/tools/partitions/boot_app0.bin)
"$PIOPY" "$ESPTOOL" --chip esp32s3 merge_bin -o /tmp/xiao-merged.bin --flash_mode dio --flash_size 8MB \
  0x0 "$B/bootloader.bin" 0x8000 "$B/partitions.bin" 0xe000 "$BOOTAPP0" 0x10000 "$B/firmware.bin"
rsync -az -e "$SSH" /tmp/xiao-merged.bin "$HOST":bench/xiao-merged.bin
# Debian's esptool lacks the stub-flasher JSON, so use --no-stub (about 40 s for this image).
$SSH "$HOST" 'set -e; [ -e /dev/xiao ] || { echo "No /dev/xiao: plug the XIAO into the Pi and install pi/98-xiao.rules"; exit 1; }
  sudo -n systemctl stop bench
  trap "sleep 3; sudo -n systemctl start bench" EXIT
  esptool --chip esp32s3 -p /dev/xiao --no-stub -b 115200 write_flash 0x0 ~/bench/xiao-merged.bin
  echo flashed'
