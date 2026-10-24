#!/usr/bin/env bash
# Run the UI in a browser on the Mac with simulated devices.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d node_modules ] || pnpm install
exec pnpm exec vite --open
