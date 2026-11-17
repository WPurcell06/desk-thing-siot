#!/bin/bash
# Opens in the macOS Terminal app so macOS can show its Calendar permission prompt (click Allow).
cd /Users/wpurcell/dev/bench || exit 1
echo "Taking a calendar snapshot for run week1. If macOS asks for Calendar access, click Allow."
.venv/bin/python tools/calendar_snapshot.py --run-id week1 --coursework Imperial,Canvas --mqtt-host nas.local --env-file hub/deploy/.env.local
echo
echo "Done. You can close this window."
