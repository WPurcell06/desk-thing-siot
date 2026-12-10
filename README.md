# Desk Thing

Code and data for **Desk Thing: Sensing Study Behaviour to Predict Focus Blocks and Prioritise Tasks for University Students**, coursework for DESE71003 Sensing and Internet of Things (Dyson School of Design Engineering, Imperial College London), by William Purcell.

| | |
|---|---|
| Documentation (written for the marker) | https://w-purcell.mintlify.app |
| Recording window | 17 Nov to 5 Dec 2026 (19 days) used for evaluation; the data sample spans the full 22-day run |
| Video (under 5 min) | https://youtu.be/2-G0IIy5uMI |
| Data | [`data/`](data/README.md): a derived sample of the recorded sensor data, with column definitions and the script that regenerates it |
| Report source | [`report/`](report/) |

## What it is

A desk device (Raspberry Pi 3B with a 5-inch touchscreen, a XIAO ESP32S3 Sense with 24 GHz mmWave radar and camera, an OPT4048 light sensor, and radio control of a BenQ ScreenBar Halo lamp) records how the desk is used. Events go over MQTT to a Docker-based hub on a home NAS, which stores them in MongoDB, fuses them with laptop activity, and runs the models that forecast focus blocks and suggest tasks. Results show on the kiosk and an iOS app.

Raw data is processed and stored on the home network. Three parts reach outside it: the MongoDB database is backed up to Google Cloud once a day, a Cloudflare tunnel exposes the hub API for remote access and the Alexa skill, and the post-it reader sends only the cropped note image to Claude Sonnet 5.5 (a local Qwen model is the fallback). See the [data residency](docs/data-residency.html) page.

## Repository map

| Path | What is in it |
|---|---|
| `hub/` | Pi recorder (`recorder.py`), event envelope, MQTT publisher, MongoDB ingest, derived features, recorder API, Alexa skills, deploy units, tests |
| `nas/desk-forecaster/` | Docker stack on the NAS: forecasting service and desk history from MongoDB |
| `eval/` | Experiments behind the report's results: latency, load, presence agreement, lamp/light, label checks, live prediction. Numbers and methods in [`eval/FINDINGS.md`](eval/FINDINGS.md) |
| `postits/` | Post-it capture, detection, reading, benchmark and fine-tuning |
| `analysis/` | Health-signal analysis (HRV) |
| `data/` | Sample data extract and its documentation |
| `src/`, `src-tauri/`, `firmware/`, `tests/`, `pi/`, `scripts/`, `build/` | The kiosk hardware bench app and device firmware (described below) |
| `ios/` | DeskThing iOS app |
| `cad/case-v2/` | Enclosure CAD |
| `logbook/` | Project logbook and daily health logs |
| `docs/` | Design, wiring, architecture and protocol write-ups |
| `report/` | LaTeX source of the report |
| `DECISIONS.md` | Dated decision log with every measured number |

## Reproducing the results

1. **Data.** Start from `data/sample/` (see [`data/README.md`](data/README.md)). To rebuild it from raw recorder files: `python3 scripts/export_sample.py --src <run folder> --out data/sample --day 8`.
2. **Replay without hardware.** Feed ten minutes of real events through the ingest path: `python3 hub/ingest.py --file data/sample/replay/replay_10min.jsonl --sink-file /tmp/replayed.jsonl`.
3. **Evaluation.** The scripts in `eval/` produce the figures and JSON summaries used in the report; methods, sample sizes and confidence intervals are listed in `eval/FINDINGS.md`. Model results are also in `data/sample/eval/`.
4. **Tests.** `python3 -m pytest hub/tests` for the hub; device tests in `tests/` run on the Pi.
5. **Hardware.** Wiring is in [docs/hardware-and-wiring.md](docs/hardware-and-wiring.md); the bench app build and deploy steps follow below.

The full raw data set (radar at about 8 to 10 frames/s, light, lamp, Pi health, laptop activity) is available on request from the author. Laptop activity, calendar, camera and health data are not published, for privacy.

## AI use

Claude (Anthropic) was used to help write code, analysis and documentation, and Granola for dictation. Design decisions, data collection and final judgements are the author's own. See the AI usage declaration in the report.

---

# Hardware bench app

A touchscreen hardware test suite for the Pi (host name `desk-thing`). It is a Tauri v2 app (TypeScript UI, Rust backend) that runs full-screen in a `cage` kiosk on a 1280x720 landscape display and exercises every device on the desk hub: a 24 GHz radar and camera on a XIAO ESP32S3 Sense, a colour sensor, a bus servo, and a 2.4 GHz radio that controls the lamp. Each device also has Python command-line tests in `tests/`, and the whole UI can be developed in a browser with simulated devices. The app is built on a Mac (Apple Silicon, Docker via Colima) and deployed to the Pi over SSH on the LAN.

## Bench hardware

| Item | Notes |
|---|---|
| Raspberry Pi 3B, 1 GB | Debian trixie, Python 3.13 on the Pi. Host `desk-thing`, user `wpurcell` |
| 5-inch DSI touchscreen | ILI9881 panel (overlay `vc4-kms-dsi-ili9881-5inch`), Goodix touch. Native portrait, used rotated to 1280x720 landscape |
| Seeed XIAO ESP32S3 Sense | Runs the radar and camera firmware, talks to the Pi over USB serial (`/dev/xiao`) |
| Seeed 24 GHz mmWave for XIAO | LD2410-family radar on the XIAO's D2/D3 pins, 256000 baud |
| Colour sensor | OPT4048 on I2C address 0x44 (STEMMA QT cable) |
| Waveshare SC09 servo | Feetech SCS-series bus servo on the Pi UART, powered from a separate supply |
| TI CC2500 breakout (247geek) | 2.4 GHz transceiver on SPI0, drives the lamp. It replaced a Holtek BM5602-60-1 module |
| BenQ ScreenBar Halo | The lamp, with its wireless controller |

Pin tables are in [docs/hardware-and-wiring.md](docs/hardware-and-wiring.md).

## Repository layout

| Path | What is in it |
|---|---|
| `src/` | TypeScript UI: `main.ts`, `api.ts` (types, Tauri calls and the browser mock devices), `ui.ts` (dialogs), `pages/` (home, radar, camera, colour, servo, radio, touch, system) |
| `src-tauri/` | Rust backend: `main.rs` (snapshot loop, commands), `config.rs`, `xiao.rs`, `colour.rs`, `servo.rs`, `radio.rs`, `system.rs` |
| `firmware/xiao/` | PlatformIO project for the XIAO (env `bench` is the one the Pi uses) |
| `tests/` | Python scripts that run on the Pi, see [docs/tests-reference.md](docs/tests-reference.md) |
| `tools/` | Mac-side radar helpers from early bring-up (`dash.py`, `calibrate.py`, `radar_log.py`), using `.venv` |
| `scripts/` | Build, deploy and setup scripts, described below |
| `pi/` | Files that go on the Pi: systemd unit, kiosk start script, udev rules |
| `build/Dockerfile` | arm64 Debian trixie image used to cross-build the Rust binary |
| `bench.toml` | Wiring and limits, read by both the app and the Python tests |
| `DECISIONS.md` | Dated log of decisions and measurements |

## Build and deploy

All commands run on the Mac from the repository root.

| Script | What it does |
|---|---|
| `scripts/dev.sh` | Starts the Vite dev server and opens the UI in a browser with simulated devices (the page shows a MOCK badge) |
| `scripts/build.sh` | Type-checks and builds the web UI, then builds the arm64 Rust binary inside Docker (volumes `bench-cargo` and `bench-target` cache the build). Output: `dist-bin/bench`. Needs Docker running (`colima start`) |
| `scripts/deploy.sh` | Copies the binary, service file and start script to `~/bench/` on the Pi, copies `bench.toml` only if it does not exist there, replaces `~/bench/tests/` with the local `tests/`, restarts the service and tails the log for 10 seconds |
| `scripts/setup-pi.sh` | One-time Pi setup (idempotent): creates `~/bench` and `~/bench-logs`, installs a sudoers rule limited to restarting, stopping and starting the `bench` service and reading its log, installs the systemd unit, disables `getty@tty1`, enables the service and sets the graphical target |
| `scripts/flash-xiao.sh [env]` | Builds the XIAO firmware with PlatformIO on the Mac (default env `bench`), copies it to the Pi, stops the app, flashes with `esptool --no-stub` and restarts the app. About 40 seconds for the flash |
| `scripts/_bootcfg.sh` | Runs on the Pi. Prints the boot-config changes as a diff and applies them only when `APPLY=1` |

Typical loop:

```bash
./scripts/build.sh && ./scripts/deploy.sh
```

The deploy script reaches the Pi at `pi@deskpi.local` using the key `~/.ssh/id_ed25519_bench`. Set `BENCH_HOST` to use another host. The Pi keeps its own `bench.toml`, so edit that copy over SSH when you change wiring or radio settings on the device.

## Running the tests

The tests are Python scripts that run on the Pi, in `~/bench/tests/` after a deploy. They use only the standard library apart from `python3-smbus2` for the colour sensor. Scripts that open a port or the SPI device stop the kiosk app while they run, because only one program can own it, and start it again when they finish.

```bash
ssh -t -i ~/.ssh/id_ed25519_bench pi@deskpi.local 'cd ~/bench/tests && python3 test_xiao.py'
```

Scripts print `PASS`, `WARN` or `FAIL` with a likely fix. The Mac's system Python (3.9) lacks `tomllib`, so run them on the Pi. Every script and its options are listed in [docs/tests-reference.md](docs/tests-reference.md). Some radio scripts transmit; they say so in their first line and ask you to type `transmit`.

## Boot configuration changes on the Pi

`scripts/_bootcfg.sh` makes these changes (it keeps dated `.bak` copies of both files first):

| File | Change | Why |
|---|---|---|
| `/boot/firmware/cmdline.txt` | Remove `console=serial0,115200` | Frees the UART for the servo |
| `/boot/firmware/cmdline.txt` | Remove the duplicate `video=DSI-1:720x1280@60,rotate=90` | Leaves a single `rotate=270` entry (this rotates the text console only) |
| `/boot/firmware/config.txt` | Remove the duplicated `dtoverlay=vc4-kms-dsi-ili9881-5inch,...` line | Tidy-up |
| `/boot/firmware/config.txt` | Add `enable_uart=1` and `dtoverlay=miniuart-bt` | Puts the full PL011 UART on GPIO14/15 for the servo and moves Bluetooth to the mini-UART |
| `/boot/firmware/config.txt` | Add `dtparam=i2c_arm=on` and `dtparam=spi=on` | I2C for the colour sensor, SPI for the radio |

Screen rotation is not a boot setting: it is `wlr-randr --transform 270` in `pi/start.sh`. More detail in [docs/pi-setup.md](docs/pi-setup.md).

## Power notes

- The servo runs from its own 5 V supply with a common ground. Servo telemetry read 4.9 to 5.2 V during testing.
- The Pi reported under-voltage during the whole project (`vcgencmd get_throttled` returned `0x50005`, meaning under-voltage and throttling now and in the past). The supply or cable was never fixed. It is worth fixing before running the Pi as a 24/7 service.

## Packages on the Pi

The repository does not keep a complete package list. What the code and scripts rely on: `cage` and `wlr-randr` (kiosk), `python3-smbus2` (colour sensor tests), `esptool` (XIAO flashing). The Tauri runtime libraries (WebKitGTK 4.1 and GTK 3) are needed as well; the exact package names were not recorded, so check against the Dockerfile's `-dev` packages.

## Documentation

Start at [docs/index.md](docs/index.md).
