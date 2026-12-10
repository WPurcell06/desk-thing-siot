#!/bin/sh
# Assemble the stack folder: scripts from tools/, models and history seed from the analysis checkout.
set -e
HERE=$(cd "$(dirname "$0")" && pwd); TOOLS="$HERE/../../tools"; A=${DESK_REPO:-$HOME/dev/bench}/analysis
cp "$TOOLS/forecast_live.py" "$TOOLS/desk_history.py" "$TOOLS/nas_common.py" "$HERE/app/"
mkdir -p "$HERE/seed"
cp "$A/models/out/forecast_models.joblib" "$A/explore/cache/canvas_deadlines.csv" "$A/explore/out/grid_1min.parquet" "$HERE/seed/"
rm -rf "$HERE/seed/desk_minutes"; cp -R "$A/explore/cache/desk_minutes" "$HERE/seed/desk_minutes"
echo "assembled $HERE"
