# Tests reference

Every script in `tests/`. They run on the Pi, from `~/bench/tests/` (the deploy script copies the directory there). Output lines start with `PASS`, `WARN` or `FAIL`, and a failure prints a likely fix. Scripts that open a serial port or the SPI device stop the kiosk app first (it owns the device) and start it again when they exit.

```bash
ssh -t -i ~/.ssh/id_ed25519_bench pi@deskpi.local 'cd ~/bench/tests && python3 SCRIPT.py [options]'
```

Use `-t` for any script that asks a question. Run them on the Pi, not the Mac: the system Python on the Mac is 3.9 and lacks `tomllib`.

Settings come from `bench.toml` (the Pi's copy, or the repository copy when you run from a checkout).

## Device tests

| Script | What it does | Moves or transmits? | Options | A pass looks like |
|---|---|---|---|---|
| `test_xiao.py` | Finds `/dev/xiao`, pings the XIAO and prints the firmware identity | No | none | `PASS ping answered (uptime N s)`, `PASS firmware bench <version>` |
| `test_radar.py` | 20 s of live radar readings, then asks you to sit still, move and leave and checks the state follows | No | `--quick` (data check only, no prompts) | `PASS N radar frames in 20 s (~10/s)` then one PASS per state |
| `test_camera.py` | Turns the camera on, measures live frame rate, saves one full-resolution snapshot to `~/bench-logs/`, turns the camera off | No | none | `PASS camera on (OV3660)`, `PASS snapshot 2048x1536, ~400 KB in ~3 s`, `PASS camera off, frames stopped` |
| `test_colour.py` | I2C scan, reads the OPT4048, asks you to cover the sensor and checks lux drops | No | `--quick` (skip the cover prompt) | `PASS I2C scan: 0x44 present`, `PASS device ID 0x0821 (OPT4048)`, `PASS reading: N lux, ...` |
| `test_encoder.py` | Tests the PEC11R-4215F rotary encoder and its push switch on GPIO5 (A, pin 29), GPIO6 (B, pin 31) and GPIO13 (switch, pin 33), with the internal pull-ups. All pins are inputs, nothing is driven. Guided: idle noise, 5 clicks each way, one full turn (24 clicks), 3 button presses with bounce count. The pins are a proposal from the CAD notes, not yet wired in code | No | `--quick` (3 s idle check), `--watch SECONDS` (live position and button), `--a`, `--b`, `--sw`, `--chip`, `--selftest` (decoder check, runs on any machine) | `PASS no edges at rest`, `PASS clockwise: +5.0 clicks`, `PASS full turn: +24.0 clicks`, `PASS 3 presses counted` |
| `test_servo.py` | Pings the servo and reads telemetry (position, volts, temperature, load). Read-only by default | `--move` moves it | `--scan` pings every ID 0 to 253; `--loopback` tests the UART with pin 8 jumpered to pin 10 and no servo; `--move` does a small slow sweep inside the soft limits and asks you to type `yes` | `PASS /dev/serial0 -> /dev/ttyAMA0`, `PASS servo ID 1 answered ping`, `PASS position ...` |

## Servo control prototypes

These drive the servo, and are the tuning ground for the logic later ported to the Rust app (`src-tauri/src/servo.rs`). They ask for confirmation unless run with `--yes`, and every exit path (Ctrl-C, timeout, SSH drop) ends with torque off.

| Script | What it does | Options |
|---|---|---|
| `servo_assist.py` | Hold-and-assist: the servo holds position at low torque and helps when the horn is pushed past its goal | `--seconds` and many tuning options (`--hold-torque`, `--assist-torque`, `--lead`, `--max-speed`, `--curve`, and others; see `--help`), `--yes` |
| `servo_detents.py` | Smart-switch feel: locks into positions (forward, down, back) and snaps to the neighbour on a nod | `--teach` (free the servo and record positions into `~/bench/bench.detents.toml`), `--names a,b,c`, `--seconds`, tuning options, `--yes` |
| `servo_safe.py` | Frees the servo: torque off and torque limit back to 1000. Safe to run at any time | none |

## Radio tests, CC2500 (current)

All of these use the CC2500 on SPI0. The lamp is a BenQ ScreenBar Halo; the `halo2_*` script names are historical. Scripts that write radio registers ask you to type `yes`; scripts that transmit ask you to type `transmit`.

| Script | Transmits? | What it does | Options |
|---|---|---|---|
| `test_cc2500.py` | No, reads only | Reads PARTNUM and VERSION and the power-on registers. The board's identity check | `--speed` (Hz, default 500000) |
| `halo2_sniff_cc2500.py` | No | Listens to the remote. Default: wait for a 16-bit sync word and keep the bytes after it. `--rssi` shows signal strength only. `--burst` records raw bits and searches for a pattern in software. `--frames` decodes every frame for an address and checks its CRC | `--seconds`, `--freq`, `--sync`, `--len`, `--invert`, `--burst`, `--frames`, `--address`, `--pattern`, `--chanbw` (default 812), `--rssi`, `--raw`, `--selftest`, `--yes` |
| `halo2_buttons.py` | No | Guided capture: names each remote function in turn, counts down, records for `--window` seconds and tags every CRC-valid frame with the step. Prints which frames were new compared with a hands-off baseline. Saves `~/bench-logs/halo2-buttons-*.json` | `--window`, `--address`, `--freq`, `--selftest`, `--yes` |
| `halo2_watch.py` | No | Live view of the conversation: controller frames decoded as far as known, lamp replies with their bits and which bits changed. Saves `~/bench-logs/halo2-watch-*.jsonl` | `--seconds` (default 300), `--address`, `--freq`, `--selftest`, `--yes` |
| `halo2_tx.py` | Yes | Builds one frame and sends it, with up to 5 tries, then listens for a reply (this listening never worked; see the reverse-engineering page). Default power -20 dBm | `--payload HEX` (required), `--pid`, `--no-ack`, `--power`, `--tries`, `--address`, `--freq`, `--dry-run` (prints the bytes, touches nothing), `--selftest` |
| `halo2_probe.py` | Yes | Guided probe: sets the lamp to a reference state, sends one candidate frame per Enter and asks what the lamp did. Logs to `~/bench-logs/halo2-probe-*.jsonl` | `--reset` (frames sent before every probe), `--max`, `--power`, `--address`, `--freq`, `--selftest` |
| `halo2_poll.py` | Yes | Sends the poll frames (`FD 00`, `FE 00`, `FF 00`) and listens for the lamp's reply two ways: a fast signal-strength scope and a fixed receive window. The window decode is the method the app uses | `--mode scope|window|both`, `--window-bytes`, `--rounds`, `--max`, `--address`, `--freq` |
| `halo2_state.py` | Yes | Sets the lamp to off, front, back, both and Auto in turn, reads back brightness, colour and flags, and asks what the lamp is doing. This produced the flags decode. Logs to `~/bench-logs/halo2-state-*.jsonl` | `--address`, `--freq` |
| `lamp_light_identify.py` | Yes | Measures how the lamp changes what the OPT4048 sees. `calibrate` sets a grid of brightness and colour codes and averages the sensor, with lamp-off baselines between colour blocks (gain, linearity, colour temperature, ambient level). `step` steps brightness low to high to low while logging the sensor, and estimates dead time and time constant. Restores the lamp's on/off, brightness and colour afterwards. Logs to `~/bench-logs/lamp-light-*.jsonl` | `--mode calibrate|step|both`, `--condition` (required: describe the ambient light), `--quick`, `--settle`, `--dwell`, `--rest`, `--hold`, `--repeats`, `--colour`, `--dry-run`, `--selftest` |

Every transmitting script sends at about -20 dBm and has no flag that skips its confirmation. The probe and state scripts change your lamp's state as they run.

Library modules (no command line): `cc2500.py` (register helpers, the frame builder, the CRC and the preamble-tolerant frame decoder), `xiaolink.py` (shared helpers, including stopping and restarting the app), `scs.py` (the servo protocol), `opt4048.py` (the colour sensor), `lamp_light_analysis.py` (pure-Python step-response and calibration analysis used by `lamp_light_identify.py`; `python3 lamp_light_analysis.py --selftest` runs on any machine).

## Radio tests, BM5602 (historical)

These were written for the Holtek BM5602-60-1 module that was replaced. They do not work with the CC2500 wiring and are kept as a record of the bring-up.

| Script | What it did |
|---|---|
| `bc5602.py` | Library: spidev driver and register map for the BC5602 |
| `test_radio.py` | Read-only chip check (`--peek`, `--gio1`, `--write`, `--speed`) |
| `halo2_rfcheck.py` | One clean receive bring-up check after a power cycle |
| `halo2_scan.py` | Signal strength watch (`--watch`) and a channel sweep (`--scan`) |
| `halo2_sniff.py` | Listen with a 3-byte sync word (`--sync`, `--channel`, `--len`) |
| `radio_powertest.py` | Triggers receive about three times a second and shows whether the chip survived or reset; used to find the fault in the module |

## Self-tests

Several radio scripts have `--selftest`, which checks the frame builder and decoder against frames captured from the real lamp, with no radio needed (for example `python3 halo2_tx.py --selftest`). The Rust app has matching unit tests; run them in the build container:

```bash
docker run --rm --platform linux/arm64 -v "$PWD":/work -v bench-cargo:/cargo -v bench-target:/target -e CARGO_TARGET_DIR=/target bench-build bash -c 'export PATH=/root/.cargo/bin:$PATH CARGO_HOME=/cargo; cd src-tauri && cargo test --release radio'
```

There is no combined `test_all.py` yet.
