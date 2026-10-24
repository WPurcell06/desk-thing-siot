# Decisions

- 2026-10-24: Radar parser is hand-written from the manual rather than using Seeed's `mmwave_for_XIAO` library (SoftwareSerial at 9600 via phone app, stack-array overrun in `getStatus()`). Radar on D2 (RX) / D3 (TX) at 256000 baud, verified.
- 2026-10-24: XIAO talks USB serial only (NDJSON, 10 Hz cap); Wi-Fi/BT never initialised so it can be a Pi co-processor. Camera stays untouched; `snap` is a stub.
- 2026-10-24: Toolchain is PlatformIO CLI via `uv tool`; Python deps live in `.venv/` in this repo.
- 2026-10-24: Camera preview is a separate `cam` env (Wi-Fi, MJPEG on :81, no auth) so the radar firmware stays Wi-Fi-free. Sense board has an OV3660. Credentials in git-ignored `wifi_secrets.h`.
- 2026-10-24: Added `combo` env (radar over USB + camera over Wi-Fi) for the single dashboard; `bench` stays Wi-Fi-free for the Pi. Camera code lives in `cam_server.h`, shared by `cam` and `combo`.
- 2026-10-24: Calibration = per-gate thresholds from an empty-room baseline (p99+8, floor 15); Apply refuses on warnings. Dashboard gets `--lan` with a secret-token cookie for phone access (plain HTTP, trusted LAN only). Fixed idle Wi-Fi unreachability by disabling modem sleep after connect.
- 2026-10-24: Output filter in firmware (median+EMA+deadband on distance, travel-gated `moving`, absence hold). Raw kept as state_raw/dist_raw_cm. Distance now follows the still target.
- 2026-10-24: Added `res` command. 0.2 m gate mode removes the close-range energy saturation and makes still detection work from ~0.4 m, but limits range to 1.8 m; radar left in 0.2 m on the desk bench. Revert with `res 0.75`.
- 2026-10-24: Adaptive resolution in firmware (wide until someone is within 1.6 m for 1.5 s, back after 20 s empty; 30 s dwell, 20 switches/hour flash-wear cap). Dashboard gets a present/at-desk/in-room indicator and a running-average chart (client-side N-sample trailing mean, slider).
