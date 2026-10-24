#!/usr/bin/env bash
# One-time Pi setup, idempotent. Run from the Mac:  ssh -t pi@deskpi.local 'bash -s' < scripts/setup-pi.sh
# (Boot config changes are NOT done here; see DECISIONS.md. This only installs the service and a scoped sudo rule.)
set -euo pipefail
mkdir -p ~/bench ~/bench-logs
sudo tee /etc/sudoers.d/bench >/dev/null <<'SUD'
wpurcell ALL=(root) NOPASSWD: /usr/bin/systemctl restart bench, /usr/bin/systemctl stop bench, /usr/bin/systemctl start bench, /usr/bin/journalctl -u bench *
SUD
sudo chmod 440 /etc/sudoers.d/bench; sudo visudo -cf /etc/sudoers.d/bench
sudo cp ~/bench/bench.service /etc/systemd/system/bench.service
sudo systemctl daemon-reload
sudo systemctl disable getty@tty1.service 2>/dev/null || true
sudo systemctl enable bench.service
sudo systemctl set-default graphical.target
echo "setup-pi done. Start with: sudo systemctl restart bench"
