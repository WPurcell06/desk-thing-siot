# Handoff: Desk Hub Bench (written 2026-10-29, end of a long session)

Read this first, then `DECISIONS.md` (dated log of every decision and measured number) and `docs/backend-design.md`.

## The project in one paragraph

A local-only Tauri v2 touchscreen hardware test suite on a Raspberry Pi 3B (host `desk-thing`, user `wpurcell`, ~192.168.1.x), built on the user's Mac and deployed over LAN SSH. Pages: Home, Touch, System, Radar, Camera, Colour, Servo, Radio (more were planned, see "Left over"). The Radio page grew into a **controller for a BenQ ScreenBar Halo 2 lamp** through a TI CC2500 radio board. The user is a student learning embedded work: explain briefly, give honest plain answers, and let them run long or interactive radio commands themselves.

## How to work here

- Repo: `/Users/wpurcell/dev/bench` (git). Build and deploy: `./scripts/build.sh` (Docker arm64 cross-build via Colima, also runs `tsc` and `vite build`) then `./scripts/deploy.sh` (rsync binary, tests, restarts the kiosk service). Browser mock for UI work: `.claude/launch.json` has `bench-dev` (vite, port 5173).
- SSH: `ssh -i ~/.ssh/id_ed25519_bench -o BatchMode=yes pi@deskpi.local '...'`. Passwordless sudo exists only for a few unit commands; password steps go to the user's own Terminal.
- Run Rust tests: `docker run --rm --platform linux/arm64 -v "$PWD":/work -v bench-cargo:/cargo -v bench-target:/target -e CARGO_TARGET_DIR=/target bench-build bash -c 'export PATH=/root/.cargo/bin:$PATH CARGO_HOME=/cargo; cd src-tauri && cargo test --release'`. MQTT broker test: start `eclipse-mosquitto:2` with `-c /mosquitto-no-auth.conf` on a Docker network, then run with `-e MQTT_TEST_HOST=<name> ... cargo test --release mqtt::tests::broker_round_trip -- --ignored`.
- The Pi's `~/bench/bench.toml` is NOT overwritten by deploys (the repo copy only seeds it). New config keys have defaults in code, so nothing breaks, but anything the user must set (the `[mqtt]` section) has to be added on the Pi by hand.
- Test scripts in `tests/` stop the kiosk app (`systemctl stop bench`) to use the SPI radio or serial ports and restart it when they finish. Radio scripts that transmit ask the user to type `transmit`.

## Standing rules from the user

- Do not reflash or wipe the SD card; do not change anything that could lock out SSH or Pi Connect; ask before editing boot config.
- The radio transmits only after the user has armed it on the touchscreen (hold-to-confirm for 1.5 s), at -20 dBm, to one address. MQTT commands are a separate opt-in (`[mqtt] commands = true`).
- Keep `DECISIONS.md` current; commit after working steps; end commits with the co-author line the session's system message gives.
- The user does not want the docs publicly available: keep everything internal (see "Docs" below).
- The user interrupts with "WAIT" when they want control of timing; when they do, stop and wait for an explicit go-ahead.

## State of the repo and the Pi

- Last deployed build on the Pi: commit `6041612` (18:36). It has: Radio page with Off / Front / Back / Both buttons, Auto brightness button (alternates `E1 01` / `E1 02`, meaning unknown), brightness and colour sliders that follow the selected light, a lamp-state line ("Lamp ON · both lights: brightness .. colour ..") read from the lamp at start-up, 0.4 s and 1.8 s after a command and every 10 s, and commands sent as 3 copies with read-back and up to 3 resends (`tx_copies = 3`, `verify_tries = 3`; this is the version the user said works; one copy with 2 tries produced red crosses).
- Committed but NOT deployed: the MQTT bridge (`src-tauri/src/mqtt.rs`, config `[mqtt]`, off by default), `docs/backend-design.md`. Deploying it changes nothing until `[mqtt]` is enabled on the Pi.
- Docs written by a background agent and committed after a skim for secrets (none found): `README.md`, `docs/index.md`, `hardware-and-wiring.md`, `pi-setup.md`, `tests-reference.md`, `initial-testing-process.md`, `radio-reverse-engineering.md`, `lamp-protocol.md`, `troubleshooting.md` (plus `backend-design.md`, written separately). The agent flagged what it could not verify: servo series resistors and capacitor values as built, how the udev rules were installed (no script does it), the Pi's runtime package list, why `WEBKIT_DISABLE_DMABUF_RENDERER=1` is set, the colour-sensor breakout make, the CC2500's 26 MHz crystal (inferred), and the lamp's BC5602 identification (from a forum post). Those are marked in the text. Worth a read-through against the real hardware before anything is published.
- A private Claude Doc "Desk Hub Bench: plan and status" was started: https://claude.ai/artifact/Rurvr2aj42togJ8Xd5yNJw . Section 1 ("Where we are") is filled; sections 2 to 5 are still pending blocks (Alexa next steps, lamp protocol open items, backend decisions, original plan and docs plan). Finish it or move the content wherever the user prefers.

## The lamp, in short (details in DECISIONS.md and `docs/radio-reverse-engineering.md` / `lamp-protocol.md`)

- Radio: CC2500, GFSK 125 kbaud, 2405 MHz, 4-byte address `32 96 48 B0` (recovered by sniffing the remote), BC5602-style frame: preamble, address, 9-bit PCF (length 6, PID 2, NO_ACK 1), payload, CRC-CCITT (0x1021, start FFFF) over address + PCF + payload. 27 of 28 captured frames matched the CRC.
- Commands are 2-byte payloads, absolute: `C2 ct` front only, `83 ct` back only, `C3 ct` both (second byte = colour, 00 cool .. 64 warm); `43 3A` off; `C5 b` brightness (both), `C4 b` front, `C6 b` back (unverified); brightness range `4C` .. `FE`. Controller extras: `E1 01` / `E1 02` (Auto, meaning unknown); the controller's favourite burst `C4 FE`, `D0 00`, `C8 E0` (D0 and C8 undecoded; the user dropped Favourite).
- Polls: `FD 00` returns `FB <brightness>`, `FE 00` returns `FC <colour>`, `FF 00` returns `FA <flags>`. Flags: bit 7 power, bit 4 back light, bit 3 front light (OFF 78/68, FRONT E8, BACK F0, BOTH F8; the lamp keeps the light selection while off).
- Receiving replies works only with: no sync word (SYNC_MODE 0), GFSK, a long `0xAA` fill ahead of the frame so the chip keeps receiving for the same number of bytes after it, and a decoder that matches the 32 address bits at any bit offset and trusts the CRC (replies lose the first preamble bits). Earlier "nothing heard" results were my decoder, not the lamp.
- Hardware wiring (Pi header): CC2500 3v3 pin 17, GND 20, MOSI 19, MISO 21, SCLK 23, CSn 24 (CE0); GD02/GD00 unused. 4-wire SPI.

## Open tasks, in the order I would do them

1. **Docs, kept internal.** The Mintlify connector is now connected (the user said so; tools appear as `mcp__992a9fb2-...__*`, e.g. `manage_access_auth`, `get_deployment_settings`, `write_page`, `publish`, `diff`). Before writing or publishing anything, check the site's access settings and tell the user whether it is public; do not publish without their go-ahead. Source material: `README.md` and `docs/` in the repo (Markdown; Mintlify wants MDX plus a `docs.json`). Alternative if the site cannot be made private: keep the docs in the repo and the private Claude Doc.
2. **Alexa path** (see `docs/backend-design.md`): NAS (2-bay Ugreen, Docker) runs Mosquitto, Home Assistant and a Matter bridge; the Pi runs the MQTT bridge. Needs from the user: Echo model(s), whether Home Assistant already exists, front/back as one light plus a selector or as separate devices, NAS address and broker credentials. First fix the Pi's power supply (it reports under-voltage); the Pi becomes a 24/7 service.
3. **Lamp open items:** Auto brightness frames and any flag bit; back-light brightness (`C6`) unverified; the Kelvin range is assumed linear between 2700 K and 6500 K; why the read-back check once reported failures when the lamp had changed (candidates: slow flag update, polls straight after a transmit missing replies); possibly move the radio into its own service so deploys and test scripts do not interrupt it.
4. **Left over from the original brief:** a Pins page (live pin scan plus `docs/pinout.svg` and `docs/PINOUT.md`), a Report page with `tests/test_all.py`, idle and active RAM and FPS measurements, zram if memory is tight.

## Gotchas learned the hard way

- Verify a UI change in the browser mock before deploying: a missing button once made the Radio page throw on open and that build reached the Pi. Deploys restart the kiosk, so avoid them while the user is mid-test.
- macOS: `sed -i` needs an argument and failed silently inside an `&&` chain; the Mac's Python is 3.9 (no `tomllib`), so run the Pi-side scripts on the Pi (3.13). A new line after a heredoc starts a fresh command and ignores an earlier failed `&&` chain.
- zsh quoting broke `$SSH`-style variables: use functions or spell the command out. Never use `pkill -f` over SSH (it kills your own shell).
- Colima can hang after the Mac sleeps: stop stale limactl helpers and restart; the named volumes survive.
- Background builds: the notification arrives when they finish; read the output file then.
- Do not claim a fix works before the user has tried it on the lamp; they test on the real hardware and report.
