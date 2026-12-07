# XIAO ESP32S3 Sense + 24GHz mmWave bench firmware

Reads the Seeed "24GHz mmWave for XIAO" (Human Static Presence, LD2410-family) radar and prints
newline-delimited JSON over USB serial. No Wi-Fi, no Bluetooth (neither stack is initialised).

## Findings (verified on the bench, 24 Oct 2026)

| Item | Value |
|---|---|
| Radar | Seeed 24GHz mmWave for XIAO, FMCW 24-24.25 GHz, LD2410-style protocol. Radar firmware reports `V2.04.23022511` |
| UART | **256000 baud, 8N1**, 3.3V TTL |
| Pins | **XIAO RX = D2, XIAO TX = D3** (worked first time, no swap needed) |
| Output rate | ~10 frames/s, 0 bad frames in testing |
| Gates | 9 range gates (0-8); resolution index read back as `0` = 0.75 m/gate (so ~6.75 m max) |
| Sources | [Seeed wiki](https://wiki.seeedstudio.com/mmwave_for_xiao/), [Arduino page](https://wiki.seeedstudio.com/mmwave_for_xiao_arduino/), [User Manual PDF](https://files.seeedstudio.com/wiki/mmwave-for-xiao/24GHz_mmWave_for_XIAO-Usermanual-V1.00.pdf) |

### Frames (all multi-byte values little-endian)

```
data    F4 F3 F2 F1 | len(2) | body                          | F8 F7 F6 F5
command FD FC FB FA | len(2) | cmd word(2) + value          | 04 03 02 01   (ACK word = cmd | 0x0100)

basic body (type 0x02, len 0x0D):
  02 AA | status | move_cm(2) | move_energy | still_cm(2) | still_energy | detect_cm(2) | 55 00
status: 0 none, 1 moving, 2 still, 3 both
engineering body (type 0x01, len 0x23): same, then max_move_gate, max_still_gate,
  9 x move energy, 9 x still energy, 2 extra bytes, 55 00
```

Example from the dump: `F4F3F2F1 0D00 02 AA 02 4E00 00 4E00 4E 3700 55 00 F8F7F6F5` =
still target, moving 78 cm / energy 0, still 78 cm / energy 78, detect 55 cm.

Config commands used: `FF` enable config, `FE` end config, `60` max gate + timeout, `61` read params,
`62`/`63` engineering on/off, `64` per-gate sensitivity, `A0` firmware version, `AB` resolution.
Config values are stored in the radar (survive power cycles) except engineering mode.

### Quirks

- **The "detection distance" field is often 0 or differs from the per-target distances** (e.g. detect 55 cm
  vs target 78 cm). `dist_cm` uses detect if non-zero, otherwise moving, otherwise still. The raw values are
  also emitted as `detect_cm`, `dist_move_cm`, `dist_still_cm`.
- The manual contradicts itself on the resolution default (Table 8 vs its footnote); read it with `cfg?`.
- Gates 0 and 1 cannot have a still sensitivity (reads back 0).
- While a config command is being processed the radar pauses data frames for a moment; the output has a
  short gap after `cfg?` / `set ...`.
- Seeed's Arduino library (`limengdu/mmwave_for_XIAO`) was **not used**: it needs SoftwareSerial at 9600
  (reconfigured with a phone app), and `getStatus()` copies a frame into a stack array with indices that
  start at `startIndex`, which overruns when a frame does not start at byte 0. This parser is ~100 lines.

## Build and flash

PlatformIO CLI (installed with `uv tool install platformio --with intelhex`).

```bash
cd firmware/xiao
pio run -e bench -t upload --upload-port /dev/cu.usbmodemXXXX    # parser firmware
pio run -e raw   -t upload --upload-port /dev/cu.usbmodemXXXX    # raw hex dump + RX/TX auto-swap
```

Board config: `seeed_xiao_esp32s3`, USB CDC on boot, PSRAM `qio_opi` (8 MB OPI, reserved for the camera).
If upload cannot find the board: hold **B**, tap **R**, release **B**; after flashing press **R**.

## Serial protocol (115200, USB CDC; baud is ignored)

Output, one JSON object per line:

```json
{"type":"hello","fw":"xiao-bench","version":"0.1.0"}
{"t":2182,"type":"radar","presence":true,"state":"still","dist_cm":55,"energy_move":0,"energy_still":73,"dist_move_cm":78,"dist_still_cm":78,"detect_cm":55}
```

With `eng on` each radar line also has `"gate_move":[9 values]` and `"gate_still":[9 values]` (0-100 energy per 0.75 m gate).

Commands (one per line):

| Command | Does |
|---|---|
| `ping` | `{"type":"pong","t":..,"frames":..,"bad":..}` |
| `hello` | re-print the hello line |
| `raw on` / `raw off` | also emit every valid frame as `{"type":"raw","hex":"F4F3..."}` |
| `cfg?` | read radar firmware, max gates, per-gate sensitivities, timeout, resolution |
| `eng on` / `eng off` | engineering mode (per-gate energies in every frame) |
| `set maxgate <2-8> <timeout_s>` | max range gate and no-one delay (stored in radar) |
| `set sens <0-8\|all> <move 0-100> <still 0-100>` | per-gate sensitivity (stored in radar) |
| `cam on` / `cam off` | camera power (off = deinitialised, XCLK stopped); `snap` only works while on |
| `snap` | full-res still as one `BNCH` frame (kind 2). Blocks the loop for the whole transfer |
| `snap chunk` | fw 0.3.0: full-res still in 4 KB `BNCS`/`BNCK`/`BNCE` pieces with radar lines in between (see `src/cam_usb.h`); used by the recorder |

## Tuning (what each setting does)

- **Presence flickers / false positives** (fan, curtain, ceiling): raise `set sens all 40 40` or aim the board away.
- **Misses a still person**: lower still sensitivity on the gates where you sit, e.g. `set sens 2 40 25`.
- **Ignore the far side of the room**: `set maxgate 4 5` limits to ~3 m.
- **"None" takes too long after leaving**: the timeout (default 5 s) is the second argument of `set maxgate`.
- Energy is 0-100 and a gate triggers when energy exceeds its sensitivity, so *lower number = more sensitive*;
  100 disables a gate.

## Camera preview over Wi-Fi (`cam` env, separate firmware)

The radar firmware (`bench`) never touches Wi-Fi. The camera lives in its own env, so flashing one replaces the other.
The Sense board here has an **OV3660** (3 MP, up to 2048x1536; pid 0x3660); the code also handles OV2640 and OV5640.

```bash
cd firmware/xiao
cp include/wifi_secrets.example.h include/wifi_secrets.h   # then edit SSID/password (git-ignored); 2.4 GHz only
pio run -e cam -t upload --upload-port /dev/cu.usbmodemXXXX
```

On boot it prints NDJSON over USB, including `{"type":"wifi","ok":true,"ip":"...","url":"http://<ip>/"}`.
Open that URL (or `http://xiao-cam.local/`): live MJPEG stream (port 81), resolution picker, `/capture` for a
full-res JPEG. The stream rate drops at high resolutions; use SVGA/HD for smooth video and QXGA for stills.
There is **no authentication**: anyone on the same Wi-Fi can view it.
`/control?var=quality&val=4..63` sets JPEG quality (lower = better, bigger). To return to the radar: `pio run -e bench -t upload`.

## One dashboard for radar + camera (`combo` env)

One board runs one firmware, so for a single dashboard flash `combo`: the `bench` radar firmware plus the Wi-Fi
camera from `cam_server.h`. The dashboard reads radar over USB and pulls the camera stream straight from the board
over Wi-Fi (the `wifi?` command tells it the IP).

```bash
cd firmware/xiao && pio run -e combo -t upload --upload-port /dev/cu.usbmodemXXXX
cd ../.. && .venv/bin/python tools/dash.py      # http://127.0.0.1:8000
```

Envs: `bench` = radar only, no Wi-Fi (this is the one for the Pi); `cam` = camera only; `combo` = both.

Notes from bring-up:
- **Attach the Wi-Fi antenna** (u.FL connector by the USB-C port). Without it ping averaged 880 ms and the stream
  managed about 1 frame per 6 s; with it, ping ~50 ms, VGA ~16 fps, full res (2048x1536) ~5 fps and a 0.35 s snapshot.
- **Opening the USB serial port resets the board** (`rst:0x15 USB_UART_CHIP_RESET`), so starting `dash.py` or
  `radar_log.py` reboots it and it takes ~8 s to rejoin Wi-Fi. Only one program can hold the port at a time.
- The camera image orientation depends on how the board is held; the dashboard has a Rotate button (remembered).

## Distance resolution (`res`)

`res?`, `res 0.2`, `res 0.75` (dashboard buttons too). Stored in the radar; the firmware restarts the radar and turns
engineering mode back on. Gates are 9 wide, so 0.2 m gives 0-1.8 m and 0.75 m gives 0-6.75 m.
This is processing granularity, not a better antenna: 250 MHz of bandwidth is ~0.6 m true range resolution.

Tried on the bench, person typing about 75 cm away:

| | 0.75 m gates | 0.2 m gates |
|---|---|---|
| moving energy | pinned at 100 (saturated) | 10-25 per gate (usable) |
| still energy | gates 0-1 always 0, so nothing nearer than 1.5 m | gates 0-1 are 0-0.4 m only; still works from ~0.4 m |
| raw state | `both` 97% | `still` 62% / `both` 38% |
| detect vs still-target distance | ~15-30 cm apart | ~5 cm apart (74 vs 79 cm) |

Use 0.2 m for desk and close-range work, 0.75 m for room presence. After switching, re-run the baseline calibration:
thresholds are per gate and the gates now mean different distances.

## Adaptive resolution (`ares`)

On by default. Starts wide (0.75 m gates, whole room, 0-6.75 m). When someone has been closer than `enter_cm` (160)
for 1.5 s it switches to fine (0.2 m gates, 0-1.8 m, still detection from ~0.4 m). It returns to wide after `leave_s`
(20) seconds with nobody detected. Fine mode cannot see past 1.8 m, so "nobody" there can also mean "across the room";
wide mode then picks them up again. Presence is held across the ~4 s radar restart, so the indicator does not flicker.

Every switch restarts the radar and rewrites its flash, so there are at least `dwell_s` (30) seconds between switches
and at most 20 per hour. Commands: `ares?`, `ares on|off`, `ares <enter_cm 50-400> <leave_s 5-600> <dwell_s 10-3600>`.
A manual `res 0.2|0.75` turns adaptive mode off (dashboard "Auto" button or `ares on` re-enables it). Calibration
pauses it while it runs. Every radar line carries `gate_m` (0.2 or 0.75).

Known blind spot: in wide mode a completely motionless person within ~1.5 m is invisible (gates 0-1 have no still
energy). Walking in triggers the switch, so this only bites if the board boots, or leaves fine mode, while you sit
perfectly still at the desk: move or wave once and it switches.

## Output filter (damping + n-tap)

Raw frames flicker for someone sitting still and typing (distance spikes, `moving`/`both` flips). The firmware filters
every frame (`state`, `presence`, `dist_cm` are filtered; `state_raw` and `dist_raw_cm` are the unfiltered values):

- **distance:** median of the last `taps` (15) per-target distances, then EMA damping (`alpha` 20%), then a deadband (8 cm).
  Uses the *still* target's distance when there is one (your torso), else the moving target's.
- **state:** `moving` needs the smoothed motion score above `move_on` (60) **and** the shown distance to have travelled
  at least `travel` (40 cm) within ~2 s; so typing in place stays `still`, walking becomes `moving`. `both` is folded in.
- **presence:** lost only after `absent` (15) consecutive empty frames (~1.5 s), on top of the radar's own 5 s timeout.

On a 20 s typing capture: state changes 18 -> 0, distance changes 29 -> 2. Trade-off: waving an arm in place without
moving your body reads as `still`, and tracking lags about a second. Tune live (over serial or the dashboard command box):
`filt?`, `filt off`, `filt <taps 1-31> <alpha%> <deadband cm> <move_on> <move_off> <travel cm> [absent]`.
Caveat: the filtered distance follows the still target, while the old raw `dist_cm` preferred the radar's "detect"
field, and they disagreed by ~15 cm. Check against a tape measure before trusting either.

## Calibration (per-gate sensitivity)

The radar does not learn. Each gate reports a target when its energy (0-100) exceeds a stored threshold, and the
factory thresholds are generic. Calibrating sets each gate just above *that gate's* empty-room noise:
threshold = 99th percentile of the baseline + 8, never below 15, capped at 100 (`tools/calib.py`).

Web (works from a phone, see below) or CLI (stop the dashboard first):

```bash
.venv/bin/python tools/calibrate.py baseline            # leave the room: 15 s countdown, 30 s recording; shows proposal
.venv/bin/python tools/calibrate.py baseline --apply    # ...and writes it to the radar (refuses if the room was not empty)
.venv/bin/python tools/calibrate.py check 1.5           # stand 1.5 m away: confirms the expected gate lights up
.venv/bin/python tools/calibrate.py factory             # back to factory thresholds
```

Applied results are saved to `calibration/` (`latest.json`, with the previous values, so it is undoable).
If any gate shows strong baseline energy the proposal carries a warning (someone was in the room, or a fan or
screen is moving) and Apply refuses unless forced, because thresholds near 100 would make the radar deaf.
Gate 0 and 1 have no still threshold (kept at 0). Gates are 0.75 m wide: gate g covers g*0.75 to (g+1)*0.75 m.

## Phone / LAN access to the dashboard

```bash
.venv/bin/python tools/dash.py --lan
```

Prints `http://<mac-ip>:8000/?k=<token>`. Open that once on the phone (same Wi-Fi); a cookie remembers it. The token
lives in `.dash_token` (git-ignored, mode 600) and every request without it gets a 403. It is plain HTTP, so use it
on a network you trust. macOS will ask whether Python may accept incoming connections: click Allow. The phone also
loads the camera stream directly from the board, so the phone must be on the same network as the board, and the
camera itself has no password.

Fix found while doing this: `WiFi.begin()` can switch Wi-Fi modem sleep back on, which made the board unreachable
whenever it was idle (ping lost 100%, or ~880 ms average). `cam_server.h` now turns power-save off after the link is up.

## Files

- `src/main.cpp`: parser firmware (`bench` env). `src/raw_test.cpp`: hex dump (`raw` env). `src/cam_main.cpp`: camera over Wi-Fi (`cam` env).
- `../../tools/radar_log.py`: CSV logger. `../../tools/dash.py`: web dashboard. `../../tools/calibrate.py` + `calib.py`: calibration.

## Camera and radar on one USB link (fw 0.3.0)

Only one program can hold `/dev/xiao` (opening it resets the board), and on the Pi that is the recorder. So the camera
rides the same USB CDC link instead of a second channel (no Wi-Fi on the Pi firmware, no credentials on the device):
the recorder multiplexes it (`hub/camlink.py`) and serves it to the kiosk on `127.0.0.1:8765/api/cam/...`.
Bandwidth is not the limit (radar ~0.5 KB/s, QVGA preview at 4 fps ~20 KB/s, USB full speed ~1 MB/s in practice);
the problem was that a ~400 KB still written in one go blocked the loop for seconds. `snap chunk` sends it in 4 KB
pieces, one per `loop()` pass, so radar frames keep being parsed and emitted between pieces. The device does no
image processing: it forwards the sensor's JPEG.
