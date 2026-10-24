#!/usr/bin/env bash
# Rsync the binary, config and tests to the Pi, restart the service, tail logs for 10 s.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${BENCH_HOST:-pi@deskpi.local}
SSH="ssh -i $HOME/.ssh/id_ed25519_bench -o BatchMode=yes"
[ -f dist-bin/bench ] || { echo "run ./scripts/build.sh first"; exit 1; }
rsync -az -e "$SSH" dist-bin/bench pi/bench.service pi/start.sh "$HOST":bench/
rsync -az --ignore-existing -e "$SSH" bench.toml "$HOST":bench/   # never clobber on-Pi edits
rsync -az --delete -e "$SSH" tests/ "$HOST":bench/tests/
$SSH "$HOST" 'sudo -n systemctl restart bench && timeout 10 sudo -n journalctl -u bench -f -n 20 || true'
