#!/usr/bin/env bash
# Runs ON the Pi. Prints the diff; applies only with APPLY=1.
set -euo pipefail
D=$(date +%Y%m%d-%H%M)
for f in cmdline.txt config.txt; do sudo cp -n /boot/firmware/$f /boot/firmware/$f.$D.bak; done
cmd=$(cat /boot/firmware/cmdline.txt | tr -d '\n')
cmd=$(echo "$cmd" | sed -E 's/(^| )console=serial0,115200( |$)/\1/; s/ video=DSI-1:720x1280@60,rotate=90//')
echo "$cmd" > /tmp/cmdline.new
awk '!(/^dtoverlay=vc4-kms-dsi-ili9881-5inch/ && seen++)' /boot/firmware/config.txt > /tmp/config.new
grep -q '^enable_uart=1' /tmp/config.new || printf 'enable_uart=1\ndtoverlay=miniuart-bt\n' >> /tmp/config.new
grep -q '^dtparam=i2c_arm=on' /tmp/config.new || printf 'dtparam=i2c_arm=on\ndtparam=spi=on\n' >> /tmp/config.new
diff -u /boot/firmware/cmdline.txt /tmp/cmdline.new || true
diff -u /boot/firmware/config.txt /tmp/config.new || true
if [ "${APPLY:-0}" = 1 ]; then
  sudo cp /tmp/cmdline.new /boot/firmware/cmdline.txt; sudo cp /tmp/config.new /boot/firmware/config.txt; echo APPLIED
fi
