# Post-it camera: test on the Pi (branch claude/postit-camera)

Data recording pauses for steps 1 to 3 (about 2 minutes). Run from the Mac in `~/dev/bench`.

1. **Stop the recorder** (it holds `/dev/xiao`, so flashing would fail):
   `ssh -i ~/.ssh/id_ed25519_bench pi@deskpi.local 'systemctl --user stop desk-recorder'`
2. **Flash fw 0.3.0**: `./scripts/flash-xiao.sh bench` (stops and restarts the kiosk itself).
3. **Copy the new recorder and start it**:
   `rsync -az -e "ssh -i ~/.ssh/id_ed25519_bench" hub/ pi@deskpi.local:bench/hub/ && ssh -i ~/.ssh/id_ed25519_bench pi@deskpi.local 'systemctl --user start desk-recorder'`
4. **Check the link from the Pi** (no kiosk needed):
   ```
   curl -s http://127.0.0.1:8765/api/status | python3 -m json.tool | grep -A3 '"camera"'   # version 0.3.0, camera state off
   curl -s -X POST 'http://127.0.0.1:8765/api/cam/snap?tag=test'                          # ~3-6 s, then ok:true + file
   ls ~/bench-data/week1/snaps/*/                                                          # the JPEG and its .json
   grep -c radar_gap_start ~/bench-data/week1/events-*.jsonl                                 # should not rise per snap
   ```
5. **Kiosk**: `./scripts/build.sh && ./scripts/deploy.sh`, then Devices > Post-it camera: Aim (live preview), nudge
   the angle, Move (confirm once), tick "tap saves" and tap cam-1, Snap post-it, Snap all saved.
6. **Pipeline** (Mac, after `./scripts/sync_pi_data.sh` or a manual rsync of `bench-data/week1/snaps`):
   `ant auth login` (or set ANTHROPIC_API_KEY), then `uv run postits/extract.py --print` and `uv run postits/label.py`.

7. **Gesture capture** (Mac, after step 4 works): `uv run postits/watch.py --pi pi@deskpi.local --dry-run`
   and hold a post-it up: it should print `seen`, then `holding`, then `fire (hold)`. Cover the lens with your hand,
   then take it away: `covered`, `armed`, `settling`, `fire (reveal)`. Without `--dry-run` it takes the photo;
   the kiosk Post-it page shows it. If detection misses, rerun with `--debug-dir /tmp/pv` and send me a few frames.

What to tell me if something is off: the JSON from step 4, and `tail -20 ~/bench-data/week1/events-*.jsonl`.
