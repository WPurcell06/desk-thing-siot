#!/usr/bin/env bash
# Build the arm64 binary in Docker (never on the Pi). Output: dist-bin/bench
set -euo pipefail
cd "$(dirname "$0")/.."
docker info >/dev/null 2>&1 || { echo "Docker not running: colima start"; exit 1; }
[ -d node_modules ] || pnpm install
pnpm exec tsc --noEmit && pnpm exec vite build
docker build -q --platform linux/arm64 -t bench-build build >/dev/null
mkdir -p dist-bin
docker run --rm --platform linux/arm64 \
  -v "$PWD":/work -v bench-cargo:/cargo -v bench-target:/target -e CARGO_TARGET_DIR=/target \
  bench-build bash -c 'export PATH=/root/.cargo/bin:$PATH CARGO_HOME=/cargo; cd src-tauri && cargo build --release && cp /target/release/bench /work/dist-bin/bench'
ls -lh dist-bin/bench
