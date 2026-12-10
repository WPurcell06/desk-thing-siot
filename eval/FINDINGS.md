# Eval fact pack: performance, sensing, security (9 Dec 2026, 02:35–03:30 UTC)

Numbers and methods only. Branch `eval/perf-sensing` (worktree `~/dev/bench-eval`). Every script below runs from the Mac on the
home LAN with `~/dev/bench/analysis/.venv/bin/python`. Secrets are read from git-ignored files and never printed or committed.

## 1. Per-hop latency (`eval/latency.py`, n = 30 per hop, 9 Dec 02:37 UTC)

Median with bootstrap 95 % CI of the median (5000 resamples), p95, min, max, in ms. Raw data: `latency_raw.csv`, summary: `latency_summary.json`, figure: `fig_latency.png`.

| Hop | Metric | n | Median [95 % CI] | p95 | min | max |
|---|---|---|---|---|---|---|
| Mac→NAS | ICMP ping | 30 | 0.47 [0.42, 0.55] | 0.85 | 0.22 | 0.91 |
| Mac→NAS | MongoDB `ping` command | 30 | 1.41 [1.35, 1.60] | 2.34 | 0.47 | 3.50 |
| Mac→NAS | MongoDB `insert_one` (acknowledged, scratch DB, dropped after) | 30 | 1.94 [1.82, 2.15] | 2.60 | 1.33 | 50.89 |
| Mac→NAS | Hub API `GET /api/health` (gsd-api :8787) | 30 | 5.60 [5.28, 5.79] | 8.48 | 4.11 | 10.24 |
| Mac→Pi | ICMP ping (Pi on Wi-Fi) | 30 | 8.23 [5.68, 16.73] | 63.55 | 2.31 | 78.65 |
| Mac→Pi | Recorder `GET /api/status` via SSH tunnel | 30 | 46.97 [38.64, 56.42] | 175.73 | 21.81 | 230.03 |
| Pi local | Recorder `GET /api/status` on the Pi (no network) | 30 | 22.94 [19.19, 27.91] | 69.30 | 16.59 | 273.19 |
| Pi→NAS | ICMP ping | 30 | 11.45 [8.41, 18.25] | 53.22 | 2.24 | 121.00 |
| Pi→NAS | TCP connect :1883 (MQTT) | 30 | 9.04 [5.34, 27.72] | 72.18 | 2.51 | 87.15 |
| Pi→NAS | TCP connect :27017 (Mongo) | 30 | 5.85 [4.47, 8.39] | 17.52 | 2.76 | 25.62 |
| Pi→NAS | MQTT QoS 1 publish → PUBACK | 30 | 10.42 [7.13, 15.21] | 26.84 | 3.46 | 59.92 |
| Pipeline | sensor frame → recorder → MQTT → ingest → Mongo (hop stamps, last 30 frames) | 30 | 7.97 [5.55, 12.28] | 95.74 | 3.50 | 99.73 |
| Pipeline | same, every radar frame in the last 10 min | 5716 | 8.27 [8.01, 8.58] | 92.28 | 2.37 | 3868.36 |
| Pipeline | recorder → ingest only (last 10 min) | 5716 | 8.07 [7.80, 8.35] | 91.95 | 2.22 | 3868.07 |
| Kiosk | age of the newest radar value served by `/api/status` (sensor-to-kiosk data latency) | 30 | 27.48 [17.44, 42.01] | 66.70 | 4.69 | 78.79 |
| External | HTTPS via Cloudflare tunnel to NAS Home Assistant (`ha.example.com/manifest.json`, full origin round trip, hairpin from home) | 30 | 115.70 [108.07, 120.36] | 130.55 | 76.38 | 131.57 |
| External | HTTPS `gsd.example.com/api/health` without a service token (answered 403 by Cloudflare Access at the edge: edge only) | 30 | 133.41 [127.49, 146.07] | 180.85 | 110.79 | 182.35 |

Methods and caveats
- The recorder API binds 127.0.0.1 on the Pi, so Mac→Pi HTTP goes through an SSH local forward (adds encryption and a hop). "Pi local" is the same call on the Pi itself: the service takes about 23 ms because the Pi 3B is about 50 % busy (section 2).
- Pipeline latency uses the hop timestamps each stored frame already carries (`ts_sensor` = recorder receive time on the Pi, `hops.ingest` = NAS ingest time). The two clocks are on different machines (both NTP-synced, offset not measured), so the absolute value includes any Pi–NAS clock offset. The 3.9 s max is a single burst (reconnect or batch).
- Kiosk data age = Pi server `now` minus the newest radar sample time, both from the Pi clock. Radar frames arrive at about 10 Hz, so roughly 50 ms of the median is sampling interval.
- Pi Wi-Fi hops have heavy tails (p95 is 5–8× the median). The NAS is wired.
- The external path was measured from inside the home network: Mac → ISP → Cloudflare edge → tunnel → NAS and back.
- Sensor-to-NAS end to end: about 8 ms median (stored hop stamps). Sensor-to-kiosk: about 27 ms median.

## 2. Pi and NAS load (`eval/load_sampler.py`, `eval/load_summary.py`)

40 min at 10 s (n = 236, 02:41–03:21 UTC, normal use: radar, light, camera off, kiosk on, a person at the desk; the port scan ran 02:41–02:44). Overnight logger: 60 s, 02:42–09:00 UTC on 9 Dec → `load_overnight.csv` (n = 377, no gaps over 120 s; the Mac stayed awake). Summary: `load_summary.json`. Figure: `fig_load.png`.

Pi 3 Model B (4 × Cortex-A53, 905 MB RAM):

| Metric | mean | median | p95 | max |
|---|---|---|---|---|
| CPU, all cores (%) | 48.9 | 48.9 | 54.8 | 68.2 |
| load average (1 min) | 2.41 | 2.35 | 3.49 | 4.57 |
| SoC temperature (°C) | 57.4 | 57.5 | 58.0 | 58.5 |
| RAM available (MB of 905) | 453 | 452 | 472 | 480 (min 441) |
| swap used (MB) | 51 | 54 | 55 | 56 |
| under-voltage now (`vcgencmd get_throttled` bit 0) | 100 % of samples | | | |
| throttled now (bit 2) | 100 % of samples | | | |

Per process (CPU in % of ONE core; RSS summed over the group's processes, so shared pages count more than once):

| Group | CPU mean | CPU p95 | RSS mean (MB) |
|---|---|---|---|
| kiosk (cage + WebKit + bench app) | 78.5 | 89.9 | 493 |
| recorder (`hub/recorder.py`) | 44.5 | 53.6 | 90 |
| whoop_hr | 0.27 | 0.39 | 20 |
| everything else | 26.8 | 35.2 | 356 |

Overnight, 9 Dec 02:42–09:00 UTC (60 s, n = 377; the desk was mostly empty from about 03:30, with the kiosk still on):

| Metric | mean | p95 | min | max |
|---|---|---|---|---|
| CPU, all cores (%) | 44.9 | 54.3 | 38.8 | 74.8 |
| kiosk group (% of one core) | 67.0 | 80.7 | 2.7 | 163.9 |
| recorder (% of one core) | 29.0 | 45.9 | 0.0 | 50.3 |
| load average (1 min) | 2.5 | 3.9 | 1.1 | 4.8 |
| SoC temperature (°C) | 53.7 | 58.6 | 50.5 | 60.7 |
| RAM available (MB of 905) | 463 | 503 | 442 | 611 |
| swap used (MB) | 32 | 54 | 17 | 56 |
| under-voltage now / throttled now | 100 % / 100 % of samples (0x50005 in all 377) | | | |

The Pi's load hardly drops overnight: the kiosk keeps rendering, and the recorder keeps sampling at 10 Hz whether or not anyone is there. The recorder's share falls (29 % vs 45 % of a core) because an empty desk publishes fewer radar targets. Pi SD-card use grew 25.35 → 25.55 GB in 6.3 h (≈ 0.76 GB/day, consistent with the raw-data rate below).

- `get_throttled` = 0x50005: under-voltage and throttling now, and both seen since boot, in every sample. The Pi runs throttled all the time (the supply is the known cause). CPU headroom is therefore smaller than the 49 % suggests.
- The kiosk browser is the largest consumer (≈ 0.8 core). The recorder takes ≈ 0.45 core for 10 Hz radar plus 10 Hz light plus MQTT publishing.

NAS (Ugreen DXP2800; no SSH on the NAS, so only MongoDB internals are read through the database login):

| Metric | mean | median | p95 | max |
|---|---|---|---|---|
| mongod resident memory (MB) | 378 | 337 | 900 | 936 |
| WiredTiger cache (MB) | 335 | 264 | 851 | 855 |
| inserts/s | 18.2 | 18.0 | 20.5 | 79.4 |

Overnight, the NAS readings cover only 02:42–05:27 UTC (n = 116): after 05:27 the sampler's MongoDB stats call failed on every sample, and the CSV header has no column for the error, so the reason was not logged. MongoDB itself stayed up (uptime 51 h at 09:12) and ingest carried on (266,587 samples written 05:20–09:12). Over 02:42–05:27: inserts/s mean 18.9 (p95 20.2), mongod RSS median 853 MB (max 928), WiredTiger cache median 851 MB.

The two steps in mongod memory (≈ 160 → 340 → 900 MB, at 02:56 and 03:14) line up with my own large reads (the first 48 h pull of the live predictor, then the 10-day count in storage.py). That is the WiredTiger cache filling, not ingest load.
NAS host CPU and temperature were **not measured**. They are on the Beszel dashboard (:8090), which needs a login I don't have.

Storage and scalability (`eval/storage.py`, `storage.json`):
- MongoDB `deskhub.samples`: 1.72 M documents/day (median of 29 Nov–8 Dec: radar ≈ 0.84 M, light ≈ 0.86 M, Pi health 8.6 k, Mac 3–17 k, lamp < 1 k).
- On disk (compressed time-series buckets): 1.144 GB after 22.1 days = **≈ 52 MB/day**. Over the 40-min window the growth rate measured 58 MB/day; overnight, storage grew 1142.8 → 1155.8 MB from 02:42 to 09:12 UTC (≈ 48 MB/day), and the logger's own fit over 02:42–05:27 gave 52.5 MB/day. Uncompressed BSON is ≈ 115 MB/day (2.54 GB data size).
- Pi raw hourly JSONL: 0.74 GB/day (6, 7 and 8 Dec: 738, 740, 741 MB). The SD card has 99.9 GB free, so **≈ 135 days** until full without rotation. The nightly rsync to the Mac makes rotation possible.
- Scaling per desk (one user = one Pi): NAS storage ≈ 19 GB/year per desk. The ingest rate is 20 docs/s per desk, against a measured insert capacity well above that (single-doc acknowledged insert ≈ 2 ms ⇒ hundreds/s on one connection). The binding limit per desk is the **Pi**, not the NAS: about 50 % CPU used while throttled, and 450 MB RAM free. Adding sensors or on-device processing on a Pi 3B leaves little room. A NAS disk-capacity figure needs the NAS volume size (not readable without NAS access).

## 3. Network exposure and security (`eval/portscan.py`, `portscan.json`)

Method: nmap is not installed and I don't install software on the Mac with brew, so this is a Python TCP connect() scan of **all 65 535 TCP ports** of the Pi (192.0.2.10) and the NAS (192.0.2.10) only, from the Mac on the LAN. Each open port got an unauthenticated banner/HTTP GET. No UDP, and no nmap-style version fingerprinting. The router (192.168.1.1) was asked for its UPnP IGD port-mapping table (read-only SOAP).

Open TCP ports
- **Pi**: 22 only (OpenSSH 10.0p2, key or password). `ss -ltnp` on the Pi shows the recorder API on 127.0.0.1:8765 (localhost only). The new derived-series API is on 127.0.0.1:8766 (localhost only).
- **NAS**: 80, 139, 443, 445 (SMB), 1400 (aiohttp), 1883 (MQTT), 3000 (Grafana), 3001 (Uptime Kuma), 5001 (Dockge), 5055 (Change Detection), 5443, 5678 (n8n), 8080, 8081 (ntfy), 8090 (Beszel), 8123 (Home Assistant), 8787 (Hub/GSD API), 9443, 9999, 18555, 20241 (cloudflared metrics), 27017 (MongoDB). SSH (22) is closed.
- **Router UPnP**: 4 mappings, all UDP, none to the Pi or the NAS (an Xbox at .161, devices at .20 and .79). No inbound port is forwarded to any Desk Thing host. The only public path is the outbound Cloudflare tunnel. Caveat: manually configured port forwards don't appear in UPnP. The router admin page was not checked.

Auth checks (no credentials sent): MongoDB `listDatabases` refused (auth required). MQTT anonymous connect refused ("Not authorized"). Hub API `/api/desk` and `/api/todos` 401. Through the tunnel, `gsd.example.com/api/desk` 403 (Cloudflare Access). `ha.example.com/api/states` 401. Grafana `/api/search` 401. **cloudflared `:20241/metrics` answered 200 with no auth.**

| Asset | Exposure | Auth | Risk | Mitigation |
|---|---|---|---|---|
| Radar/light/Mac/Whoop raw data (Pi files) | Pi disk; Pi SSH on LAN | SSH key (password also accepted) | LAN attacker with the password | Disable SSH password login; keys only |
| Recorder API :8765, derived API :8766 (Pi) | 127.0.0.1 only | none (local) | Readable by any local process on the Pi; reachable off-Pi only through SSH | Keep bound to localhost |
| MQTT broker :1883 (NAS) | LAN, plain TCP | username/password | Credentials and data in cleartext on the LAN (Wi-Fi Pi) | TLS on 8883, or keep LAN-only (as now) |
| MongoDB :27017 (NAS) | LAN, plain TCP | SCRAM login | Same as MQTT; one shared project login | Bind to Docker network or LAN only; per-service users with least privilege; TLS |
| Hub API :8787 (NAS) | LAN; public via tunnel at `gsd.example.com/api/` | bearer tokens (scoped); Cloudflare Access service token on the public route | Token theft from the app | Scoped tokens (exist); Access in front (exists) |
| Home Assistant :8123 | LAN; whole HA public via tunnel `ha.example.com` | HA login + 2FA on admin + IP ban after 5 fails | Largest public surface | Route only the two Alexa paths (documented roll-back in docs/alexa.md) |
| cloudflared metrics :20241 | LAN | **none** | Leaks tunnel stats and versions to the LAN | Bind metrics to 127.0.0.1 |
| Grafana, Dockge, n8n, Uptime Kuma, ntfy, Beszel, Change Detection | LAN | own logins (pages load the login form) | Admin UIs on the LAN; Dockge controls every container | LAN-only (as now); strong passwords |
| Camera stills (Pi) | Pi disk; metadata only on MQTT | — | Images of the desk/user | Stay on the Pi/Mac; never on MQTT or tunnel (as now) |
| Whoop API tokens | Pi `~/.config/whoop-api.json` | file permissions | Token theft gives health data | 0600 permissions; refresh-token rotation (exists) |

## 4. Whoop heart rate over Bluetooth (BLE 0x180D / 0x2A37)

It was already working before this session, so I spent no time on BLE (no scans or connects). User service `whoop-hr` on the Pi (bleak, `~/whoop-hr/whoop_hr.py`, same file as `claude/whoop-hr` hub/whoop_hr.py) subscribes to the strap's Heart Rate Broadcast. At 02:36 it had logged seq 98 031 (≈ 1 Hz). WHOOP 5.0 broadcast gives bpm only: no RR intervals in most packets, no contact bit.
New tonight: the HR is a live **series** through the derived service (`hr_bpm`, section 6). It is not in MongoDB: the hub's ingest only accepts the sources in `hub/envelope.py`, and redeploying ingest on the NAS needs Dockge (no SSH). The nightly WHOOP API pull stays as the HRV/sleep source.

## 5. Radar calibration (guided page + analyser)

- `tools/radar_cal.py` (page at http://127.0.0.1:8797, SSH tunnel to the recorder, spoken prompts plus beeps, **Sound** toggle or `?mute`). Steps: empty 60 s; seated 50, 80 and 120 cm, 60 s each; standing 60 s; each with a 10 s get-ready; then leave/return ×3 at 20 s each. Logs Mac time and Pi time (offset from the min-RTT of 5 `/api/status` calls, refreshed every 30 s) to `data/raw/radar_cal/radar-cal-*.jsonl`. `--fake` tested (11/11 steps logged), `--fast N` for tests.
- `eval/radar_cal_analyse.py`: per hold step (first 5 s dropped), dist_cm mean, SD, bias and MAE against the tape truth (95 % CI by 5-s block bootstrap). Presence rate under the chip flag and under flag & 0 < dist ≤ 150 cm. Leave/return latency = prompt → first moment the state changes and holds 3 s (includes walking time, so it is an upper bound). `--selftest` passes (recovers a +7 cm bias and a 4.0 s latency on synthetic data). It scores the last completed run in a log.
- Real session (user calibration, run 2, 03:17:03–03:27:00 UTC; run 1 aborted at 03:15:37 before any step). **11/11 steps completed.** Pauses happened during get-ready countdowns (4) and once in leave_1 (7 s, so leave_1 lasted 27 s). Pi clock offset 3–35 ms. Frames from MongoDB: 8.3 Hz; 2 gaps over 1 s (3.4 s in the empty step, 2.7 s in the 50 cm get-ready). Results: `radar_cal_results.json`, `fig_radar_cal.png`.

| Step | truth | frames | dist_cm mean ± SD (median) | bias | MAE [95 % CI] | presence (chip) | presence (chip & ≤150 cm) |
|---|---|---|---|---|---|---|---|
| empty | nobody | 412 | (36 on 4.9 % of frames) | | | 7.5 % [0, 18] **false** | 4.9 % [0, 15] false |
| seated 50 cm | 50 | 431 | 77.0 ± 0.0 (77) | +27.0 | 27.0 [27.0, 27.0] | 100 % | 100 % |
| seated 80 cm | 80 | 428 | 97.6 ± 4.2 (95) | +17.6 | 17.6 [15.3, 20.6] | 100 % | 100 % |
| seated 120 cm | 120 | 437 | 130.7 ± 4.0 (127) | +10.7 | 10.7 [8.2, 14.0] | 100 % | 100 % |
| standing | — | 540 | 85.0 ± 0.0 (85) | | | 100 % | 100 % |

(First 5 s of each step dropped as settling. CIs: 5-s block bootstrap, so a constant reading gives a zero-width CI.)
- Distance reads long, by an amount that shrinks with range (+27, +18, +11 cm). At 50 cm the reported distance is frozen at 77 cm (SD 0), which fits the firmware's deadband/median output filter holding a value, or the nearest resolvable still target sitting behind the chest. The 0.2 m gate mode starts at about 0.4 m. The standing reading was also constant (85 cm).
- Empty desk: the chip flag was set for 7.5 % of frames. The first absent frame came 7.8 s into the step, i.e. about 18 s after the "leave the room" prompt at the start of the 10 s get-ready. That is the time to walk out plus the firmware/chip absence hold.
- Leave/return ×3: **no absence was detected in any 20 s leave window** (presence 100 % of frames in all three; median distance 85, 34 and 97 cm), so return latency can't be measured either (the flag never dropped). The analyser's "return detected after 0.1 s" only means presence was already set. With the dist ≤ 150 cm rule, one leave was detected, at 16.7 s. Combined with the empty step (absence about 18 s after the prompt), the leave windows were shorter than the absence hold. For a leave/return latency measurement, leave windows need to be ≥ 45 s. The tool's step durations are in `STEPS` in tools/radar_cal.py.

### 5b. Distance correction and presence tuning, tested (9 Dec late; `eval/table6.py`, `table6.json`)

No distance correction had been applied anywhere after run 2 (checked git in bench, bench-eval, gsd and the Pi's config). The one presence change was in the kiosk (bench `bead1fe`, 04:32): waking from away now needs 3 consecutive present polls at 2 s (≈ 6 s) instead of one. The hub's rule (present after 120 s within 180 cm) did not change.

**Empty-desk false presence, replayed** (run 2's empty step, 55 s after a 5 s settle; block-bootstrap 95 % CI):

| Logic | n | false presence |
|---|---|---|
| chip flag, per frame | 412 frames | 7.5 % [0, 18] |
| old kiosk (single 2-s poll) | 28 polls | 7.1 % [0, 24]; 1 false wake |
| new kiosk (3 polls in a row) | 28 polls | 0 % [0, 0]; 0 false wakes |
| overnight 03:45–08:00, *assumed* empty (asleep): old / new | 7,650 polls | 4.2 % [3, 5] / 3.9 % [3, 5]; 12 / 12 false wakes |

The overnight blips last longer than 6 s, so the debounce removes the short flickers but not those.

**Linear correction** fitted on run 2's seated means: true = −48.41 + 1.2946 × raw.
Run-2 cross-checks (MAE, cm): in-sample 1.3 / 5.8 / 5.1 at 50 / 80 / 120. Leave-one-distance-out 5.1 / 6.1 / 8.1 (at 50 and 120 cm this is extrapolation). Half split 2.0 / 5.6 / 8.6.

**New-data test** (short run 23:29–23:32 UTC, `radar-cal-20261209-231618.jsonl`). Will sat at 70, 95 and 120 cm, by tape, during the steps labelled 50, 80 and 120. Each step was 45 s, scored after a 5 s settle with the run-2 coefficients fixed:

| truth | n | raw bias / MAE | corrected bias | corrected MAE [95 % CI] | corrected SD |
|---|---|---|---|---|---|
| 70 cm | 311 | +8.0 / 8.0 | −17.4 | 17.4 [17.4, 17.4] | 0.0 |
| 95 cm (whole step) | 395 | −10.7 / 27.0 | −34.2 | 36.8 [15.1, 70.5] | 43.4 |
| 95 cm (after the first 15 s) | 263 | +12.2 / 12.3 | −4.6 | 8.4 [5.1, 14.8] | 9.7 |
| 120 cm | 355 | +6.0 / 6.0 | −5.3 | 5.3 [5.3, 5.3] | 0.0 |
| all three | 1061 | MAE 14.4 | −19.6 | 20.6 [10.7, 35.9] | |
| all three (95 cm after 15 s) | 929 | MAE 8.5 | −9.2 | 10.2 [7.5, 13.2] | |

- At 70 and 120 cm the radar output one constant value for the whole step (78 and 126 cm), so the SD is 0 and the CI collapses.
- At 95 cm the radar locked onto something at 35 cm for the first ~15 s (the run was paused for 4 s within the step), then read 95–114 cm.
- **The run-2 correction does not carry over to tonight.** The raw bias tonight (+8 at 70, +6 at 120) is much smaller than this morning's (+27 at 50 reading 77, +11 at 120). Applying the morning fit therefore over-corrects, and corrected MAE (10.2) is worse than raw (8.5).
- The error is dominated by between-session offset, plus the radar's tendency to hold one value, not by a stable linear scale error. A fixed per-device correction is not supported by these data. Report the raw error with session-to-session spread instead, and keep the hub's ≤ 150–180 cm presence threshold, which tolerates errors of this size.

**Refit on both runs, by step statistic** (`eval/refit_combined.py`, `eval/refit_stat.py`). Usable steps: morning 80 and 120 cm; tonight 70, 95 and 120 cm (the morning 50 cm step is excluded: stuck at 77). Each step's reading is its mean, median or mode of raw dist_cm after the 5 s settle, so n = one value per step (2–3 per run). The verdict uses leave-one-run-out MAE in cm (raw → linear | offset):

| statistic | morning fit → tonight | tonight fit → morning | combined fit |
|---|---|---|---|
| mean (frames) | 8.2 → 16.8 \| 13.1 | 14.2 → 10.9 \| 13.1 | offset −6.3 |
| **median** | **7.7 → 5.4 \| 3.3** | **11.0 → 3.7 \| 4.0** | **offset −9.0**; linear slope ≈ 1.1 |
| mode | 24.7 → 32.4 \| 25.8 | 10.5 → 15.2 \| 25.8 | (95 cm mode = 35 cm lock) |

- With the 95 cm step taken from 15 s on, the median gives the same verdict (3.0 and 4.0 vs 8.0 and 11.0), and so does the mode (5.2 and 3.5 vs 11.0 and 10.5). The step mean then fails in one direction (9.0 vs 5.2).
- Frame-level fits (all frames, 95 cm after 15 s): linear a = 16.3 [−41.8, 80.5], b = 0.76 [0.06, 1.26]. The CI spans b = 1, and leave-one-step-out CV MAE is 12.1 against raw 12.3. **A linear (scale) term is not supported.** The residual is a session offset plus outliers, not a scale error.
- **Shipped:** constant offset −9.0 cm on step medians. It is the only form that beats raw in both directions under a robust statistic. It goes on the Pi as an additive `dist_cm_corrected` in desk-derived v0.2.0: `/api/derived/latest` → `dist`, and the 1 s series `dist_cm` and `dist_cm_corrected`. Raw `dist_cm` is unchanged everywhere. Only desk-derived was restarted. Backup: `~/derived/derived.py.bak-20261209` on the Pi.
- Limitation: with 5 steps from 2 sessions, the between-session drift (raw bias +6 to +27 cm) is as large as the correction. A per-session check is still advisable.

## 6. Breathing rate as a live series (`hub/derived.py`, Pi user service `desk-derived`)

Placement: the Pi (the brief allowed this as a fallback). The NAS has no SSH, so a NAS service would need a Dockge deploy. It runs beside the recorder without touching it: it tails the recorder's raw hourly files, so there was no recorder restart and the XIAO was not reopened.
Method: identical to the 8 Dec calibration (MAE 1.7 /min on accepted windows). 60 s window every 10 s; moving energy of the gate at the user's distance resampled to 10 Hz; quadratic detrend; Hann window; peak 4–40 /min with the sub-harmonic check. Accepted if peak/band-mean ≥ 5, rate > 5 /min, presence ≥ 95 % of frames and the gate size didn't change.
Endpoint (Pi, 127.0.0.1:8766, no auth, localhost only, the same model as the recorder API the kiosk already reads):
- `GET /api/derived/latest` → `{"now": 1796784539.9, "version": "0.1.0", "hr": {"t": …, "bpm": 87}, "breath": {"rate_bpm": 4.03, "quality": 6.89, "accepted": false, "reason": "weak_peak", "gate": 3, "gate_m": 0.2, "presence_frac": 1.0, "n_frames": 443, "t_start": …, "t_end": …, "t": …}}`
- `GET /api/derived/series?vars=breath_rate_bpm,breath_quality,breath_accepted,hr_bpm&seconds=600` → `{"now": …, "seconds": 600, "series": {"breath_rate_bpm": [[t, v], …], "breath_accepted": [[t, 0|1], …], …}}` (raw points, t = Unix s; seconds ≤ 86400)
- `GET /api/derived/variables` → catalogue with label and unit.
Also published retained on the NAS broker as `derived/breath` and `derived/hr` (envelope JSON; outside `desk/#`, so ingest doesn't reject them). A NAS consumer (gsd-api for the iOS app) can subscribe; that part is not built. Estimates are logged to `~/bench-data/week1/derived-YYYYMMDDHH.jsonl`.
Tests: `hub/tests/test_derived.py` (4 tests: rates 6–30 /min recovered within 1 /min, rejects without presence, too few frames, end-to-end tail → estimate → HTTP endpoints). Live check 02:47–02:49: values appear, and 1 of 7 windows was accepted while the user was working at the desk (typing and moving). In the calibration, typing windows were 0/6 accepted, so rejection while working is expected.
Roll back: `systemctl --user disable --now desk-derived` on the Pi.

## 7. Label check: radar presence vs laptop engagement (`eval/label_check.py`, `label_check.json`, `fig_presence_agreement.png`)

Source: the cleaned 1-min grid (16 Nov–6 Dec), minutes where both the radar and the Mac logger have data. Radar present = chip flag in ≥ 50 % of the minute's frames. Laptop engaged = keyboard/mouse input in the minute, or a meeting/video state, and not locked. CIs: day-block bootstrap (4000).

| Set | minutes | days | agreement [95 % CI] | Cohen's κ [95 % CI] |
|---|---|---|---|---|
| Main: stuck-flag days excluded | 11 206 | 14 | 59.4 % [47.3, 70.0] | 0.19 [0.00, 0.39] |
| Radar flag & dist ≤ 150 cm | 11 206 | 14 | 59.7 % [47.7, 70.4] | 0.20 [0.01, 0.39] |
| All days incl. stuck-flag days | 14 227 | 18 | 55.7 % [45.7, 65.9] | 0.11 [−0.08, 0.31] |

Confusion (main set): radar present & laptop engaged 2374 (21 %); radar present & laptop not engaged 1244 (11 %); radar absent & laptop engaged 3310 (30 %); both absent 4278 (38 %).
Where they disagree:
- **Laptop engaged, radar absent (3310 min, the larger error)**: laptop state "working" 2785, meeting 277, watching 225. The radar's mean distance in these minutes is ≈ 1 cm, i.e. nobody at the desk. The laptop is used away from the desk. Laptop activity is not a valid ground truth for desk presence.
- **Radar present, laptop not engaged (1244 min)**: laptop "away" 911 and locked in 73 %. The median radar distance is 82 cm (a person at the desk). 27 % were unlocked with no input (reading or thinking without typing). 15 % had video/audio playing.
- Daily agreement ranges from 8 % (29 Nov) to 99 % (16 Nov).

## 8. Live prediction logging (`eval/live_predict.py`, `eval/live_eval.py`)

- Models refit on the full cleaned history (16 Nov–6 Dec: 107 focus blocks; 1284 hazard slots, 98 positive; 14 286 next-activity rows) with the same features and hyper-parameters as `analysis/models/a3_focus.py` and `b_next_activity.py`. Stored in `data/derived/live_models/` (meta.json has counts and the training range).
  - hazard15: RF classifier, P(focus block starts in this 15-min slot), predicted at each slot start while not in a block.
  - next10: RF classifier, category 10 min ahead (10 classes), every 10 min.
  - blocklen: RF regressor, focus block length, predicted once the block has run 10 min.
- Runs every 5 min on the clock from a Mac launchd agent (`tools/launchd/uk.wpurcell.deskhub.predict.plist`, installed). It pulls 1-min aggregates from MongoDB (read-only on `samples`) and stops by itself after 23:59 on 10 Dec London. Each prediction is stored with prediction time, model version, inputs (JSON) plus SHA-1 inputs hash, the prediction (next10: top-1, top-3 and full probabilities), then the observed outcome and when it was resolved. Stored in `data/derived/live_predictions/log.jsonl` (source of truth), MongoDB `deskhub.predictions_log` (upsert, `_id` = model:key) and a daily `predictions-YYYY-MM-DD.csv`. Heartbeat per cycle: `heartbeat.jsonl`.
- Scorer: `eval/live_eval.py` gives hazard AUC and Brier (vs the training base rate), next10 top-1/top-3/log-loss (vs persistence) and blocklen MAE and ±15-min hits (2-h block bootstrap CIs). Checked on a synthetic log. On 11 Dec, run `analysis/.venv/bin/python ~/dev/bench-eval/eval/live_eval.py`.
- Caveat: it runs on the Mac, not the NAS (no NAS access), so cycles are skipped while the Mac sleeps or is off the home network. Each skipped cycle is a gap in the heartbeat, not a wrong prediction.

## 9. Lamp state from the light sensor (`eval/lamp_light.py`, `lamp_light.json`, `fig_lamp_light.png`)

Question: can the OPT4048 tell what the desk lamp is doing? Existing data only, 16 Nov–10 Dec. Ground truth is the lamp state the Pi records (source `lamp`: on, brightness 0–255, color_temp, 11,545 records). Light is the OPT4048 at 10 Hz, reduced in MongoDB to 5-s medians (397,770 bins).
- Lamp records are change-driven: dense on a few days, hours apart on others. Per-record rows would over-weight those few days, so the classifier uses **one row per minute** (n = 23,048 minutes over 25 days, lamp on 36.7 %). State is the last record, held up to 6 h; light is the median of the minute's bins. Minutes within 2 min of a state change are dropped.
- Time split: train 16 Nov–3 Dec (17,797 min), test 4–10 Dec (5,251 min, 7 days). CIs: day-block bootstrap (2,000 reps).

**Step changes at clean on/off transitions** (old state held ≥ 2 min and new state ≥ 2 min; light at −120…−30 s vs +10…+100 s):

| transition | n | Δlux median [IQR] | Δlog10 lux | ΔCCT median [IQR] |
|---|---|---|---|---|
| off → on | 29 | +5.5 [4.6, 6.0] lx | +0.58 (×3.8) | −428 [−856, −188] K |
| on → off | 29 | −5.6 [−5.9, −2.7] lx | −0.61 | +589 [241, 840] K |

At a single poll pair (≤ 30 s apart) the median step is 0: records often land a poll before or after the physical switch, and several are rapid toggles with no light change. The wider windows are needed.

**Lamp on/off from light alone** (held-out test days):

| model | slice | n (min) | accuracy [95 % CI] | balanced acc. | κ [95 % CI] | TP / FN / FP / TN |
|---|---|---|---|---|---|---|
| log-lux threshold (> 5.58 lx) | all | 5,251 | 0.986 [0.970, 0.998] | 0.989 [0.967, 0.999] | 0.97 [0.94, 0.995] | 1886 / 0 / 74 / 3291 |
| | night (17–07) | 3,451 | 0.982 [0.96, 1.0] | 0.984 | 0.96 [0.91, 1.0] | 1537 / 0 / 62 / 1852 |
| | day (09–15) | 714 | 0.983 [0.97, 1.0] | 0.991 | 0.74 [0.0, 1.0] | 18 / 0 / 12 / 684 |
| logistic (log lux, CCT, x, y, hour) | all | 5,251 | 0.901 [0.80, 0.99] | 0.866 | 0.77 [0.55, 0.96] | 1402 / 484 / 35 / 3330 |

The single threshold beats the logistic model. The model's time-of-day term over-fits the training days and misses "on" minutes in the evening.

**Colour preset and brightness** (lamp on):
- The lamp logged only two colour-temperature settings, 4296 and 4448. While on, the sensor's CCT medians are 4216 K (IQR 209) and 3818 K (IQR 798): the opposite order, and spread wider than the 152-unit difference. A CCT threshold learned on the training days scores accuracy 0.894 but **balanced accuracy 0.50 and κ 0.00** on the test days (it predicts the majority preset). **The preset cannot be recovered.**
- Brightness: at night with the lamp on, Spearman ρ(lux, brightness) = 0.24. A linear fit from lux gives held-out MAE 63 on the 0–255 scale. Brightness changes of ≥ 25 steps move log lux by a median of only 0.002.

**Confounders and placement.**
- The lamp adds only ≈ 5.5 lx at the sensor: lux is about 1.75 off and about 7.7 on, at night. So the sensor is outside the lamp's direct beam, and it sees the lamp mostly as diffuse light.
- In daylight the off-state lux spreads up to ≈ 5 lx, close to the threshold. That makes daytime the risky slice: all 12 daytime false positives came from it, and day κ has a CI of [0, 1] with only 18 "on" minutes.
- Room lights were not logged separately. Any minute with a room light on and the lamp off would also read as "on".
- Sensor CCT mixes the lamp with ambient light, which is why the preset can't be read from it.

**Result:** the OPT4048 detects lamp **on/off** reliably: κ 0.97 [0.94, 0.995] on held-out days, using a single 5.6 lx threshold, and κ 0.96 at night. It **cannot** tell the colour preset (κ 0.00) or the brightness (ρ 0.24). The lamp state should keep coming from the lamp's own state, with the light sensor used as an on/off cross-check.

## Still running / to do

- Overnight load logger: done (9 Dec 09:00), summarised in §2.
- Live prediction agent until end of 10 Dec (9 Dec 03:30–09:10 UTC: 58 predictions, 54 resolved, 69/69 five-minute runs on time; 59 in Mongo `predictions_log`). Then `eval/live_eval.py` on 11 Dec.
- Radar calibration: optional re-run with ≥ 45 s leave windows to measure leave/return latency.
