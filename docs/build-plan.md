# Build plan: order of operations, tests and checks

This is the delivery plan for the context-aware desk assistant, written so that it can also go into the report as evidence of planning, development and delivery (the 30% reporting mark asks for design, planning, development, delivery, analysis and reproducibility). Scope is the one in [report-and-video-requirements.md](report-and-video-requirements.md): three spines (A presence sensing and state inference, B lamp and ambient-light feedback loop, C perception and language), plus a **mobile app and a smart-home integration** (added 13 Nov, see stage 10), with email, the candidates inbox and embeddings deferred.

Today is 9 November 2026. Submission is 4pm on 10 December 2026.

## How to use this plan

- **Stage gates.** A stage is done only when its checks pass. Do not start the next dependent stage until they do. Record the outcome in the results log (section 4).
- **Targets marked "set after first measurement"** are deliberately not invented. Measure first, then write the number into the plan, then test against it.
- **Raw first.** From stage 2 on, every reading is stored raw with timestamps. Processing is built afterwards and replayed over recorded data, so the data run never waits for analysis code.
- **Three kinds of test.** Unit tests (functions with known answers, synthetic signals), integration tests (two or more components, simulator against real), and system tests (the whole loop on real hardware, with numbers).
- **Everything reproducible.** Each stage leaves a script or a command that reruns its checks. A stage that cannot be rerun does not count as done.

The data to collect at each integration step, with sample sizes, collection order and daily quality checks, is in [integration-data-plan.md](integration-data-plan.md).

## 1. Order of operations at a glance

| Stage | What | Planned dates | Critical path to the data run? |
|---|---|---|---|
| 0 | Preflight | 9 to 11 Nov | Yes |
| 1 | Envelope, simulator, storage, ingest | 9 to 13 Nov | Yes |
| 2 | Real sensors publish | 12 to 15 Nov | Yes |
| 3 | Labels and Mac activity | 13 to 15 Nov | Yes |
| 4 | Data run starts and is monitored | by 16 Nov, runs to about 23 Nov | The run itself |
| 5 | Pipeline: clean, detect, features | 16 to 23 Nov | No, runs on recorded data |
| 6 | State estimator and evaluation | 21 to 28 Nov | No |
| 7 | Lamp loop, spine B | 16 to 28 Nov | No, parallel with 5 and 6 |
| 8 | Close the loop, A/B days | 24 Nov to 3 Dec | No |
| 9 | Perception and language, spine C | 20 to 30 Nov | No |
| 10 | Mobile app and smart home | 24 Nov to 3 Dec | No |
| 11 | System evaluation | 30 Nov to 3 Dec | No |
| 12 | Freeze, report, video | 30 Nov to 9 Dec | No |

Features freeze on 4 December (moved from 30 November on 16 Nov, see section 6). Aim to submit on 9 December.

## 2. Stages in detail

Each stage lists what to build, what to test and check with the pass condition, and the evidence it gives the report.

### Stage 0: Preflight (9 to 11 Nov)

**Build / do**
- Replace the Pi power supply or cable (it has reported under-voltage; `vcgencmd get_throttled` returned `0x50005`).
- Talk to Dr Boyle about scope, the volume of data, and using Granola, post-it and Mac data.
- Download the cover page template from Canvas.
- Repo hygiene: check the tracked `.dash_token` file and rotate and remove it if it holds a real token.
- Confirm where MongoDB will run: check the NAS CPU supports it (AVX on x86, ARMv8.2 on ARM), or run it on the Mac first.

**Tests and checks**
- `vcgencmd get_throttled` reads `0x0` after an hour under load (radar, camera and radio running).
- `tests/lamp_light_identify.py --quick` shows a measurable sensor response to the lamp (step above 5 sigma of the noise).
- The radar streams 18 energy values at about 10 Hz with engineering mode on, after a radar restart (engineering mode is lost on restart, so it must be re-enabled at start-up).
- The Mac can run `docker compose` for a local Mosquitto and MongoDB.

**Evidence:** power fix before and after, the first lamp-to-sensor step plot, the ethics conversation noted with a date.

### Stage 1: Envelope, simulator, storage, ingest (9 to 13 Nov)

**Build**
- The event envelope: `{source, signal, ts_sensor, ts_ingest, seq, value, meta, hops}` as a JSON schema.
- A simulator that publishes fake radar (scripted arrivals, departures, still periods, noise), fake ambient light with a lamp term plus an ambient drift, and a fake lamp. It writes its own ground truth.
- Compose file: Mosquitto with password auth, MongoDB with a time-series collection `samples`.
- Hub ingest: MQTT subscribe, validate against the schema, write to MongoDB, add the ingest timestamp.

**Tests and checks**
- Schema unit tests: valid and invalid envelopes accepted and rejected correctly.
- Simulator is deterministic with a fixed seed.
- Ten minutes of fake radar at 10 Hz: the stored count matches the published count, timestamps are monotonic per source, there are no duplicates.
- Ingest latency (ts_ingest minus ts_sensor) recorded as p50, p95, p99. Target set after first measurement.
- Restart tests: stop the Hub for 30 seconds and restart it. With a persistent MQTT session and QoS 1, the gap should be filled; record what was lost.
- MongoDB is not reachable from outside the LAN.

**Evidence:** envelope definition, simulator description (design-stage emulation, which the mark scheme asks for), first latency histogram.

### Stage 2: Real sensors publish (12 to 15 Nov)

**Build**
- The Tauri core publishes radar frames and ambient-light readings as envelopes, with the sensor timestamp taken as close to the source as possible.
- Engineering mode is switched on at start-up and re-applied after any radar restart.
- Lamp state (already read back by the app) is published in the same envelope format.

**Tests and checks**
- One-hour soak: dropped-frame rate and jitter (p95) measured against the fake feed. Targets set after first measurement.
- Clock offset between the Pi and the machine running the Hub estimated and logged. State the method (for example chrony, or a ping-pong round trip).
- Pi CPU and RAM during the soak; the throttling flag stays at `0x0`.
- Recovery tests: unplug and replug the XIAO; restart the broker; reboot the Pi. The app must come back and resume publishing without a crash.
- Replay check: a recorded real hour, played back through the simulator path, produces the same stored data.

**Evidence:** sampling-rate and jitter figure, the clock-offset method, the first honest data-quality table (gaps, drops).

### Stage 3: Labels and Mac activity (13 to 15 Nov)

**Build**
- Touch buttons on the kiosk to log your current state (for example away, arrived, working, idle, break). Stored in a `labels` collection with a timestamp.
- Mac activity logger (a `launchd` script): frontmost app category and idle seconds only, posted to the Hub with a token.

**Tests and checks**
- A label round trip lands in MongoDB within one second.
- The logger survives sleep and wake and a network drop, and queues and resends.
- Privacy: no window titles, URLs or document names are stored. Check by inspecting the stored documents.
- Label and sensor timestamps agree to within a stated tolerance.

**Evidence:** the labelling protocol (when and how you label), a privacy statement for the report.

### Stage 4: Data run (start by 16 Nov, about a week)

**Readiness checklist** (tick all before starting)
- Stage 1 to 3 checks pass.
- Auto-restart on failure for the app and the Hub (systemd or compose restart policy).
- Disk space on the NAS covers more than a week; estimate size from the first hour of data, then multiply.
- Backup of the collection (a nightly dump) and a restore tested once.
- A daily health script: expected sample count against actual, last-seen time per source, throttling flag, disk free. Run it each morning and log the result.

**During the run**
- Label your state at natural transitions each day, and note anything unusual (a power cut, a guest, a changed light).
- Do not change code on the live path without logging the change and the time.

**Tests and checks**
- Per-day completeness: at least the stated percentage of expected samples. Target set after the first day.
- Gap list per source, with causes.

**Evidence:** the dataset description, completeness table, the daily log.

### Stage 5: Pipeline (16 to 23 Nov, on recorded data)

**Build:** timestamp alignment and resampling to a common grid; spike rejection; per-gate noise floor from an empty-room calibration; adaptive thresholds with hysteresis and hold timers; change-point detection; range tracking; windowed features; spectral features.

**Tests and checks**
- Unit tests on synthetic signals with known answers: injected arrivals and departures must be detected within a stated delay; a real step must survive spike rejection; resampling is idempotent.
- Detector comparison on the same data: fixed threshold, adaptive threshold, CUSUM. Report ROC and detection latency.
- Filter comparison: median, EMA, Kalman, by error against the simulator's truth.
- Sampling-rate study: downsample the radar from 10 Hz to 5, 2 and 1 Hz and report what is lost.
- Batch against streaming: the same code gives the same output either way within a stated tolerance.
- Test on the empty-room calibration: noise floor per gate is stable across days.

**Evidence:** the signal-processing figures for spine A.

### Stage 6: State estimator and evaluation (21 to 28 Nov)

**Build:** baselines first (the chip's own presence flag, a naive threshold, hand rules), then the hidden Markov model, then the supervised classifier. An evaluation script that reproduces every number.

**Tests and checks**
- Time-ordered split: train on early days, test on later days. No shuffling across time.
- Leakage test: shuffle the labels and confirm performance falls to chance.
- Per-state precision, recall and F1, confusion matrices, detection latency.
- Ablation: radar only, ambient light only, both, then add time of day and Mac idle.
- Learning curve: accuracy against the number of training days.
- Label quality: compare your tap labels with Mac-activity labels and report the agreement.
- One command reruns the whole evaluation from the stored data.

**Evidence:** confusion matrices against baselines, ablation, learning curve.

### Stage 7: Lamp loop, spine B (16 to 28 Nov, in parallel)

**Build:** dark-room calibration of the lamp-to-sensor map; the ambient estimate (reading minus the lamp term predicted from calibration); a PI controller with and without that estimate; a probe scheduler that runs small lamp steps when the radar says the room is empty.

**Tests and checks**
- `tests/lamp_light_analysis.py --selftest` passes.
- Run `tests/lamp_light_identify.py` under at least two ambient conditions (for example ceiling light on and off). Record gain, linearity (R squared), dead time and time constant for each condition.
- Check whether lamp and ambient light really add (superposition) and report either result.
- Design-stage simulation: simulate the PI controller against the identified model first, including the dead time, and choose gains from that. Only then try the hardware.
- Hardware: settling time, overshoot and steady-state error for a brightness target; repeat with a disturbance (switch the ceiling light, open the blinds). Compare plain PI with PI plus the ambient estimate.
- Radio link: command success against the number of copies sent, and read-back timing. Use the data to set `tx_copies` and the verification timing instead of guessing.
- Safety: rate limits on commands, hysteresis so the lamp does not oscillate, nothing transmitted on start-up, and the radio only transmits after the arming rule.

**Evidence:** lamp-to-sensor map, step response, controller comparison under disturbance, radio tuning table.

### Stage 8: Close the loop and A/B days (24 Nov to 3 Dec)

**Build:** the inferred state drives the lamp through the controller; per-state lamp preferences updated from your overrides.

**Tests and checks**
- Alternate days between the learned controller and a fixed schedule. Record minutes lit while the room is empty, override rate, and time from a presence change to the lamp changing.
- No oscillation: the lamp does not flip repeatedly on a noisy presence signal.
- Fail-safe: if the Hub goes down, the lamp holds its last value and the kiosk still works.

**Evidence:** the controller comparison table and the latency breakdown.

### Stage 9: Perception and language, spine C (20 to 30 Nov)

**Build**
- Post-its: trigger the camera on request, aim the servo at the desk, detect and rectify the note, read it with a local OCR tool and with Claude vision, store only the text.
- Granola: read each note's Next Steps section, add owner and deadline resolution.
- Canvas and calendar: poll iCal feeds, diff by event ID, compute deadline pressure.

**Tests and checks**
- Post-it set: about 30 handwritten notes under varied light. Report word error rate, latency and cost for each reader, and how it degrades in poor light.
- Deadline resolver: a table of unit tests for "next month", "by our next meeting" (a Friday), "end of the week", month ends and UK date formats. Then about 20 hand-labelled Next Steps lines: accuracy of the rules against an LLM.
- Feed diffing: a changed or deleted event updates the store once, not twice.
- Privacy: no raw transcripts or photos stored; only extracted fields and a link back.
- Raise Granola and post-it content with Dr Boyle before collecting.

**Evidence:** the OCR comparison, the resolution accuracy table, the deadline-pressure series.

### Stage 10: Mobile app and smart home (24 Nov to 3 Dec)

Added 13 Nov: the report needs an app and a home-integration piece that show the fused context, not only tiles. Start the hub API skeleton in iteration 2 so only the app screens and Home Assistant automations remain at the end.

**Build:**
- Hub API: a small authenticated API (token per device, rate limited) as the only way in from outside the house. MongoDB and the MQTT broker are never exposed.
- Phone app as an installable web app: live desk state, lamp control, the "I owe / waiting on" view, a history chart. Three screens at most.
- Public route without a VPN on the phone (Cloudflare Tunnel to the hub API only). Camera images never leave home.
- Home Assistant over MQTT discovery: the lamp as a light, plus desk state, presence and ambient light as sensors. One or two automations that use the inferred state (for example, desk state "away" dims the lamp; "focus" silences notifications). Spotify through Home Assistant's own Spotify integration.
- The Mac helper that writes tasks into Things stays optional.

**Tests and checks:**
- Unauthenticated and bad-token requests are rejected (automated test); a rate limit trips.
- Scan from outside the LAN: ports 27017 and 1883 closed, only the tunnel hostname answers.
- Latency, phone to lamp, n = 30 each on home wifi and mobile data: median and 95th percentile, with a per-hop breakdown. Sensor to Home Assistant entity update latency. Targets set after first measurement.
- Failure behaviour: with the Pi, the NAS or the internet down, the app shows a clear stale or offline state and nothing breaks silently.
- What a stolen phone token can and cannot do (written down and tested).
- No secret in the repo (secret scan); Spotify control needs a Premium account.

**Evidence for the report:** Section VII figure with app screens and the per-hop latency path, the metrics table rows for security and efficiency.

### Stage 11: System evaluation (30 Nov to 3 Dec)

**Tests and checks**
- Latency per hop (sensor, publish, broker, ingest, decision, command, lamp) as percentiles.
- Throughput and load: raise the publish rate five and ten times and note where something saturates.
- Failure injection: NAS down, broker restart, Pi reboot, XIAO unplugged. Record recovery time and data lost.
- CPU, RAM and disk on the Pi and the NAS over a day.
- Complexity: count containers, processes, languages, dependencies and lines of code per component.
- Scalability reasoning: what happens with ten rooms or a hundred sensors, using the measured numbers.
- Security: open ports checked from another machine; MQTT needs a password; MongoDB not exposed; secrets stored outside the repo; commands off unless explicitly enabled.
- Privacy: the table of what stays local and what goes to Claude.

**Evidence:** the metrics table and latency breakdown for the evaluation section.

### Stage 12: Freeze, report, video (30 Nov to 9 Dec)

- Freeze features on 30 November. Only fixes after that.
- Tag the release; put the tag on the cover page.
- A fresh clone must reproduce every figure from the committed data with one command (test this on another machine or a clean folder).
- Write the six-page paper and record the video following the requirements doc.
- Add the generative-AI notice to the cover page.

## 3. Cross-cutting checks (run at every stage)

- Every new script has a `--selftest` or `--dry-run` that runs without hardware.
- Time handling: all timestamps are UTC with a known clock offset; never mix local time.
- Nothing transmits to the lamp at start-up; commands need arming.
- No secrets, personal Mac activity, email, transcripts or post-it photos in the repo.
- Update `DECISIONS.md` with any decision and any measured number, with the date.

## 4. Planned against actual (fill in as you go, for the report)

| Stage | Planned finish | Actual finish | Checks passed | Notes and evidence link |
|---|---|---|---|---|
| 0 Preflight | 11 Nov | | | |
| 1 Envelope, simulator, storage | 13 Nov | | | |
| 2 Real sensors publish | 15 Nov | | | |
| 3 Labels and Mac activity | 15 Nov | | | |
| 4 Data run start | 16 Nov | | | |
| 5 Pipeline | 23 Nov | | | |
| 6 State estimator | 28 Nov | | | |
| 7 Lamp loop | 28 Nov | | | |
| 8 Close the loop | 3 Dec | | | |
| 9 Perception and language | 30 Nov | | | |
| 10 Thin integrations | 2 Dec | | | |
| 11 System evaluation | 3 Dec | | | |
| 12 Freeze, report, video | 9 Dec | | | |

## 5. Risks and what we do about them

| Risk | Why it matters | Response |
|---|---|---|
| Pi under-voltage or resets during the run | Gaps in the week of data | Fix power first; log the throttling flag; report gaps honestly |
| Sensor barely sees the lamp in some conditions | Spine B loses depth | Measure the signal-to-noise ratio early; reposition if needed |
| Radar chip is a black box | Limits what signal processing we can claim | Say so in the report; process its energy output; test on synthetic signals |
| Only one week and one person | Small data | Small interpretable models, split by day, no deep networks |
| Weak labels from Mac activity | Reading or phone use looks idle | Use tap labels as a correction and report the agreement |
| Too many features | Dilutes depth | Priority order: A, then B, then post-its, then Granola, then integrations; freeze on 30 Nov |
| Third-party data in Granola and post-its | Ethics | Talk to Dr Boyle first; store extracted fields only |
| Claude retention terms unknown | Privacy section | Check before sending any real text |

## 6. Status and re-plan, 16 November 2026 (evening)

Today is day 25 of 54 from the start of the plan. There are 24 days to the deadline (4pm, 10 December). The critical path is about three days behind: the data run was due to start today and has not.

### Where each stage stands

| Stage | Planned | Status on 16 Nov | Evidence |
|---|---|---|---|
| 0 Preflight | 9 to 11 Nov | Mostly done. Dr Boyle agreed the data scope. Pi reachable, clock within about 1 s of the Mac with NTP. Pi still under-voltage (`0x50005`), accepted and to be logged. Not done: nothing committed, `.dash_token` unchecked | logbook; clock check |
| 1 Envelope, simulator, storage, ingest | 9 to 13 Nov | **Not started** in code | none |
| 2 Real sensors publish | 12 to 15 Nov | Partly. Radar streams cleanly on the Pi (60 s: 9.7 frames/s, 0 gaps over 250 ms, 0 bad frames). No publishing, no soak | probe runs 16 Nov |
| 3 Labels and Mac activity | 13 to 15 Nov | Partly. Mac logger written and tested, not running. No label buttons | `tools/mac_activity_log.py` |
| 4 Data run | start by 16 Nov | **Not started** | none |
| 7 Lamp loop (spine B) | 16 to 28 Nov | Calibration and step scripts written and self-tested on the Mac. Never run on the lamp | `tests/lamp_light_*.py` |
| Extra, not in the plan | | Encoder tested and working (24 detents, no skipped states, switch clean with or without debounce). Case CAD v2 nearly done, full print sliced. Radar plot script. Report outline, logbook (33 entries), integration data plan, two review diagrams | `tests/test_encoder.py`, `report/`, `docs/` |

### The change that saves the schedule

Stage 1 assumed a hub (MQTT, MongoDB, ingest) before the data run. That is now the main cause of delay, and it is not needed to collect data. The rule "raw first, process afterwards" allows this instead:

- **Recorder v0 on the Pi.** One Python script that owns the XIAO, logs the raw radar frames (all nine gates, both energies) and the OPT4048 readings with timestamps to hourly JSONL files, writes the run manifest (config hash, throttling flags, clock offset), and logs `get_throttled`, CPU temperature and load every 10 s. It runs as a systemd service so it restarts after a power dip. The Pi's SD card has 109 GB free.
- **Daily copy** of the files to the Mac with rsync, plus a daily health check (expected against actual samples, gaps, throttling flags).
- **Mac activity logger** running from now. **Labels** by a small command-line tool on the Mac at first, kiosk buttons later.
- **The hub is built during the run week** and loads the raw files in afterwards, which also gives the replay check in stage 2.

While recorder v0 runs, the kiosk app is stopped, because only one program can own the XIAO. That is acceptable for the run. The lamp experiments are run before the run starts, or inside marked windows listed in the manifest.

### Revised dates

| Stage | New dates | Note |
|---|---|---|
| 0 finish | Tue 17 Nov | commit, `.dash_token`, manifest |
| Recorder v0, soak, labels CLI | Tue 17 Nov | one-hour soak before the run starts |
| 4 Data run | Tue 17 to Tue 24 Nov | start the same evening |
| 1 Hub, simulator, ingest | 18 to 22 Nov | during the run, replays raw files |
| 5 Pipeline on recorded data | 18 to 25 Nov | start on the first day's data |
| 6 State estimator and evaluation | 24 to 30 Nov | |
| 7 Lamp calibration | Tue 17 Nov (before the run) or marked windows | two ambient conditions |
| 9 Perception and language | 20 to 30 Nov | post-it photo set can start now |
| 8 Close the loop, A/B days | 26 Nov to 3 Dec | second observation window, the lamp is under control |
| 10 App and smart home | 26 Nov to 3 Dec | API skeleton from 20 Nov |
| 11 System evaluation | 30 Nov to 3 Dec | |
| 12 Freeze, report, video | features freeze Fri 4 Dec, report and video 4 to 9 Dec | |

### Decisions needed

1. Cut stage 1 to recorder v0 as above, and build the hub later by replay.
2. Kiosk off during the run, accepting no lamp control from the touchscreen for the week.
3. Raw data on the Pi, copied daily to the Mac.
4. Lamp calibration before the run starts, or in marked windows during it.
5. Case: print and assemble during the run, move the sensors into it after 24 Nov, and re-baseline once (stated as a limitation).

### Update, 16 Nov late evening: stage 1 started

- Built `hub/`: envelope and validator, deterministic simulator with ground truth, ingest service (file, MQTT and MongoDB sinks), compose files for a private broker, MongoDB and ingest on the NAS. 17 unit tests pass, including the stage-1 checks (10 minutes of fake radar: stored count equals published count, no gaps, no duplicates, monotonic timestamps).
- **Not yet tested:** the live MQTT and MongoDB paths. Only the file and in-memory sinks have run. The compose file parses as YAML but has not been run through Docker Compose (the plugin is not installed on the Mac).
- The NAS (`NAS`, 192.0.2.10) already runs UGOS Pro, Home Assistant (8123) and a `deskthing` Dockge stack (docker/stacks/deskthing, set up 30 Oct) with Mosquitto on 1883 (password), MongoDB 8.0 on 27017 (login) and Grafana on 3000. The hub reuses that stack: only an ingest service is added, reading the stack's own `.env` logins (`hub/deploy/ingest-service.yaml`). A standalone broker and database on other ports is kept in `hub/deploy/standalone/`.
- Still needed: copy `hub/` into the stack folder and add the `hub-ingest` service in Dockge (the user, or with go-ahead), then run the simulator against the broker.

### Update, 16 Nov midnight: first live check

`hub/verify_live.py` ran against the real broker and MongoDB on the NAS (logins from a git-ignored env file). Result: both logins accepted, the `hub-ingest` container received and stored the simulated messages with no gaps and no duplicates, and ingest latency was p50 15.9 ms, p95 77 ms, p99 101 ms (Mac to NAS clocks, not yet offset-corrected). It exposed a bug: the MongoDB sink waited for 200 documents before writing, so the last 20 of 420 messages were not stored. Fixed with a time-based batcher (writes after 1 s at most, retries failed writes, 3 new tests). The container must be restarted to pick up the fix, then the check rerun.

### Update, 16 Nov after midnight: live check passes

After the stack restart the same check passed: 420 of 420 stored, 0 gaps, 0 duplicates, 0 out of order. Ingest latency p50 17.4 ms, p95 84.4 ms, p99 100.5 ms (Mac to NAS clocks, not offset-corrected). Stage 1 is now done against the real broker and MongoDB. Next: the Pi recorder, which writes raw files and publishes the same envelopes.

### Update, 17 Nov: recorder v0 built and tested on the Pi

`hub/recorder.py` is the data run's source of truth. It owns the XIAO and the OPT4048, writes raw hourly JSONL files with a run manifest (config hash, firmware, radar settings, throttle flags), logs system health every 10 s, and publishes the same events to the NAS broker when it can. 26 hub tests pass, including a pseudo-terminal stand-in for the XIAO. A 60 s run on the real Pi (files only) wrote 574 radar frames (median interval 100 ms, p95 124 ms, max 202 ms), 601 light readings at exactly 10 Hz and 6 health samples, with no sequence gaps and no light errors. The Pi was under-voltage throughout and this is recorded in the manifest and every health sample. Not yet done: MQTT publishing from the Pi (needs `paho-mqtt` in a venv and the broker login on the Pi), installing the systemd service, and starting the run. Steps are in `hub/deploy/RECORDER.md`.

### Backlog item added 17 Nov: display sleep (kiosk app)

Turn the touchscreen off when nobody is there, and sooner at night. Belongs in the kiosk app, so it waits for the kiosk to come back after the data run (the recorder owns the XIAO until then).

Proposed behaviour, all tunable in `bench.toml` under `[display]`:

| Situation | Rule |
|---|---|
| Daytime, no presence and no touch | off after 5 minutes |
| Daytime, presence but no touch | stays on (reading the screen counts) |
| Night (22:00 to 07:00), no touch | off after 30 seconds, even if someone is present |
| Waking | touch always wakes it; in the daytime a new arrival (presence) also wakes it, at night only touch does |

Implementation sketch: the Rust backend already receives presence from the radar and sees touch; add a small idle timer with the schedule, and switch the output off and on with `wlr-randr` inside the cage session (or the DSI backlight). Tests: unit tests for the timer and schedule (including midnight wrap and a presence flicker), then a real-hardware check of wake latency. This is also a good small context-aware actuator for the report: the display reacts to inferred presence and time of day.

### Update, 17 Nov: data collection UI built (mock-verified)

The kiosk's home page is now a data collection view: a left menu of variables in four groups (Radar, Gates, Light, System), up to six variables shown at once as small-multiple charts with live values and ranges, time windows of 1 min, 5 min, 30 min and 3 h, Live and Pause, and status pills (recording state and run id, sample rates, radar gap, under-voltage). The hardware pages are one tap away under Devices. The page reads the recorder's local data service (`hub/recorder_api.py`, tested on the Pi) instead of opening the sensors, which is what lets the kiosk coexist with the recorder.

Verified in the browser at 1280 by 720 in mock mode (type-check clean, variable selection, gate tab, Devices navigation). **Not yet deployed.** To run it on the Pi beside the recorder: (1) add an `[xiao] enabled = false` switch to the Rust backend, which currently always opens the XIAO; (2) cross-build and deploy with `scripts/build.sh` and `scripts/deploy.sh`; (3) set that switch on the Pi; (4) install the recorder service. The display-sleep feature can then read presence from the same data service.

### Update, 17 Nov: new kiosk deployed to the Pi

The Rust backend has an `[xiao] enabled` switch (default true; 2 new unit tests, 17 Rust tests pass). The kiosk with the Data page was cross-built and deployed (`scripts/build.sh`, `scripts/deploy.sh`), and the service is active. The real kiosk shows "NO RECORDER" instead of any invented data when the recorder is not running. The recorder (v0.2.1) now refuses to start while another process holds the XIAO, so a split radar stream cannot be recorded by accident. Order for the run: install the Python environment and MQTT login, set `[xiao] enabled = false` and restart the kiosk, then start the recorder service. Steps are in `hub/deploy/RECORDER.md`.

### Update, 17 Nov 00:17 UTC: the data run has started

Run id `week1`, recorder 0.2.1, config hash `d7ffa3cc1e8cd4f2`, ambient condition recorded as `ceiling-on` (change it in `~/.config/desk-recorder.env` and restart the service if the room lighting differs, and note the time). Installed as a user systemd service on the Pi (linger on, so it restarts after a power dip or reboot). The kiosk is a viewer (`[xiao] enabled = false`); the old config is saved as `~/bench/bench.toml.before-recorder`.

First checks, 40 s in: radar 10.0 Hz and light 10.0 Hz, no radar gap, `mqtt_connect rc=0`, 770 messages published. MongoDB on the NAS held 575 radar and 578 light messages for `week1` a minute later, radar sequence 0 to 574 with no gaps and no duplicates, newest message 0.2 to 0.4 s old. The Pi remains under-voltage (`0x50005`), recorded in the manifest and every health sample.

Rules from here: do not change the sensors, firmware, radar settings or recorder code on the live path without logging the change and its time in the iteration log. Still to start: the Mac activity logger (`tools/mac_activity_log.py`), a labelling tool, the calendar snapshots, and the daily health check.

### Update, 17 Nov 00:30 UTC: Mac logger and labels running, calendar tool built

- **Mac activity logger** running as run `week1`, every 5 s, as common envelopes (category and idle seconds only), written to `data/raw/mac/week1/` and published to the NAS. Rows reached MongoDB with an ingest lag of about 50 to 80 ms.
- **Labelling tool** (`tools/label.py`) running: one line per change (`w` working, `b` break, `a` away, `m` meeting, `n` note, `u` undo, minutes-ago to backdate), saved and synced at once, published to the NAS.
- **Calendar snapshot tool** (`tools/calendar_snapshot.py`) written and tested (stores times, calendar name, coarse kind and a salted title hash only). Its first run could not get macOS Calendar permission from the embedded terminal: the request got no answer. Options: run it once from the macOS Terminal app and approve the prompt, or supply a Canvas or other calendar feed URL (kept in the git-ignored `hub/deploy/calendars.txt`). Past events stay readable, so a later snapshot still covers the week, apart from events added or deleted during it.
- `scripts/screen.sh on|off|dim|status` switches the Pi touchscreen backlight from the Mac with no sudo.
- 53 hub and tool tests pass.

## 7. Status and re-plan, 24 November 2026

There are 16 days to the deadline (4pm, Thursday 10 December) and 10 to the feature freeze (Friday 4 December).

### Where things stand

| Item | Status on 24 Nov | Evidence |
|---|---|---|
| Week-1 data run, Pi side | Running. Radar, light and health had 0 gaps over the 24 hours to 04:11 UTC. The Pi rebooted at 00:07 UTC on 22 Nov and is still under-voltage (`0x50005`), as before | `logbook/health/2026-11-24.md` |
| Week-1 data run, Mac side | **Gap.** The Mac restarted at 02:03 UTC on 22 Nov. The logger had been started from a terminal, so it did not come back until 17:07 UTC on 24 Nov: about 63 hours of Mac rows are missing. It now runs as the launch agent `com.deskhub.maclog` (starts at login, restarts within 30 s if it stops) | `data/raw/mac/week1/`, `~/Library/LaunchAgents/com.deskhub.maclog.plist` |
| Health check | Missed the gap: it treats Mac rows as optional, so a day with 0 Mac rows was still marked Healthy. Fix: warn when there are no Mac rows for 24 hours | `tools/health_check.py` |
| Hand labels | 0 rows; labels come from the Mac auto-state since 17 Nov | health report |
| Stages 5 to 10 | No commits or logbook entries since 17 Nov, so they are treated here as not started. Correct this table if work exists outside the repo | `git log` |

### The change

The to-do app designed on 23 and 24 Nov (working name GSD, a Things replacement that knows about desk presence, calendar events and Granola) becomes the **stage 10 phone app**. It already covers what stage 10 asked for (the "I owe / waiting on" view, desk state, lamp control) and it is where the stage 9 Granola work lives: notes are pulled in, matched to their calendar events, and their Next Steps become to-dos. The same rules apply: the app reaches the NAS only through the authenticated API, MongoDB and MQTT are never exposed, and only extracted fields and a link back are stored, never raw transcripts.

An MVP is built on 24 Nov. The native extras (Live Activity, Dynamic Island, the Mac notch panel, hub add-ons and layouts) wait until after the freeze. The cost is one more day away from spine A, which is already behind; from 25 Nov the priority order is A, then B, as before.

### Proposed dates

| Work | Dates |
|---|---|
| GSD MVP: API and store on the NAS, Things import, client | Tue 24 Nov |
| 5 Pipeline and 6 state estimator on the week-1 data | 25 to 28 Nov |
| 7 Lamp calibration, two ambient conditions | evenings of 25 and 26 Nov |
| 8 Close the loop, alternating A/B days | 27 Nov to 3 Dec |
| 9 Post-it set (about 30 notes) and Granola deadline resolution | 28 to 30 Nov |
| 10 Stage 10 checks (auth, port scan, latency n = 30) and Home Assistant automations | 1 to 2 Dec |
| 11 System evaluation | 2 to 3 Dec |
| 12 Freeze, report, video | freeze Fri 4 Dec, report and video 4 to 9 Dec |
