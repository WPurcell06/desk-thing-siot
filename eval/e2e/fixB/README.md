# Fix B: ignore taps made by the dial (after filming; NOT deployed)

The dial (PEC11R) is on the Pi's GPIO and only the kiosk reads it; its detent clicks reach the camera board's mic as knocks.

1. `recorder_dial.patch` (hub/recorder_api.py): `POST /api/dial` stores the time; `GET /api/dial` lists recent ones;
   `GET /api/cam/taps` adds `"dials"` (times from 10 s before `since`). Deploy = copy to the Pi + restart desk-recorder.
2. Kiosk (kiosk thread, src-tauri/src/main.rs or encoder.rs): on every Turn/Press, `POST http://127.0.0.1:8765/api/dial`,
   at most one per 200 ms, fire-and-forget. Rebuild + deploy the kiosk.
3. `watch_dial_gate.patch` (postits/watch.py, on top of watch_reconnect.patch): drops a tap within `--dial-quiet` ms
   (default 600) of any reported dial event. Without the recorder change there is no `dials` key and nothing changes.

Tested offline: recorder endpoint against a fake camera; watcher against `fake_recB.py` (tap 300 ms after a dial event
ignored; a later tap with no dial nearby goes to the camera check).
