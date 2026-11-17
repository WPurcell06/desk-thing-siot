# Integration data plan: what to collect, how, and why

Written 13 Nov 2026. This is the list of primary data to collect when the parts are joined into one running system (stages 2 to 4 and 8 to 11 of [build-plan.md](build-plan.md)). Primary data means measurements taken from the running system, not numbers worked out afterwards. Every figure and table in the report's results section should trace back to a row here.

Rules that apply to everything below:
- **Raw first.** Store what the sensor produced with timestamps. Derived signals are computed afterwards and can be recomputed.
- **Freeze, then record.** Sensor, firmware and `bench.toml` settings are frozen for the data run. Every run stores a config hash so a change is visible later.
- **One header per run.** Each run writes a `manifest.json` (section 1) before any data.
- **Targets are set after the first measurement.** Write the number into the plan, then test against it.
- **No personal data in the repo.** Mac activity detail, transcripts, post-it photos and secrets stay out of git (section 6).

## 1. What every run records (manifest.json)

| Field | Why |
|---|---|
| run id, start and end time | join logs from different devices |
| git commit and a hash of firmware, `bench.toml` and radar settings | proves nothing changed during the run |
| ambient condition (`dark`, `ceiling on`, `daylight`, and so on) | lamp calibration is only comparable inside one condition |
| `vcgencmd get_throttled` before and after, and Pi temperature | under-voltage invalidates timing and throughput numbers |
| clock offsets: Pi against NTP, Mac and NAS against the Pi | latency numbers are only as good as the clocks |
| who labelled, and how | ground-truth provenance |

## 2. Data sets to collect

| ID | Data | Source and rate | Fields | Used for |
|---|---|---|---|---|
| D1 | Radar raw stream | XIAO, about 10 Hz, CSV through `tools/radar_log.py` | time, presence, state, state_raw, dist, dist_raw, energy move and still, nine-gate move and still energies, gate size | O1, O2, E1 to E3 |
| D2 | Ambient light | OPT4048, about 10 Hz | time, lux, X, Y, colour temperature, raw channels | O3, O4, E4, E5 |
| D3 | Lamp command and state log | Pi radio | time sent, frame bytes, copies, packet id, read-back reply and its time, flags, brightness, colour | E4, E5, E6 |
| D4 | Mac activity | Mac helper, one sample per 5 s | time, app category, idle seconds. No window titles, no URLs | ground truth, O2 |
| D5 | Labels | kiosk touch buttons and Mac | time, state label, source | O2 |
| D6 | Calendar and Canvas feed snapshots | iCal feeds, daily | event, start, end, source | deadline pressure |
| D7 | Post-it set | camera still and a typed transcription | image (kept local), lighting note, true text, local OCR text, cloud text, latency, cost | O5, E7 |
| D8 | Event envelope with hop stamps | every message | source, signal, sensor time, ingest time, sequence number, hops | latency, loss, jitter |
| D9 | System health | Pi and hub, every 10 s | CPU, RAM, temperature, throttling flags, link drops, queue length | O7, efficiency |
| D10 | Interaction probes | scripted | phone to lamp, sensor to Home Assistant, API auth results | O6 |
| D11 | Simulator against real | simulator and recorded traces | same scenario both ways | design-time prediction |

## 3. Integration tests that produce data

Each test names what is varied, what is measured and how many repeats. Counts are minimums.

| Test | What | Measure | Repeats |
|---|---|---|---|
| I1 Clock check | ping-pong between Pi, hub and Mac | offset and drift in ms | once per run, again after 24 h |
| I2 Per-hop latency | stamp each hop: sensor, Pi, MQTT, hub, store, then hub to Pi to lamp | median and 95th percentile per hop | 30 or more messages per hop, sensor to store over a full day |
| I3 Actuation time, end to end | send a lamp command, find the step in D2 | time from command to light change at the sensor, includes radio, lamp and sensor | 30 per condition. The sensor is the reference, so no extra hardware |
| I4 Loss and jitter | sequence numbers per source over 24 h | gaps, duplicates, interval distribution | whole run |
| I5 Soak and restart | 24 h run, then restart the Pi, then the broker, then take the NAS offline | recovery time, data gap, nothing lost silently | one each |
| I6 Radar baseline | empty room, 30 s per position; then scripted walk in and out | detection delay, false alarms per hour | 20 or more entries and exits with timestamps |
| I7 State labels | normal desk day with kiosk and Mac labels | agreement between label sources | one week |
| I8 Lamp calibration and step | `tests/lamp_light_identify.py --mode both` | gain, linearity, dead time, time constant | 5 repeats per condition, two conditions |
| I9 Controller A/B | alternating days, fixed schedule against PI against PI with observer, with a deliberate ambient disturbance | settling time, overshoot, steady-state error | 3 or more days each |
| I10 Radio link | copies from 1 to 5, read-back delay varied | command success rate | 30 trials per setting, fixed distance and power |
| I11 App and Home Assistant | phone on wifi and mobile data | latency phone to lamp, sensor to Home Assistant | 30 each |
| I12 Security checks | bad token, no token, outside port scan, rate limit | pass or fail per check | once each, repeated after any change |
| I13 Resource profile | idle, kiosk only, full pipeline | CPU, RAM, bytes per day | 10 minutes per state, throttling logged |
| I14 Post-it set | about 30 notes, three lighting conditions | word error rate, latency, cost | each note both readers |

## 4. Why these sample sizes

- Timing statistics need enough points for a median and a 95th percentile that mean something. Thirty per condition is the minimum, with a bootstrap confidence interval reported.
- State inference needs a time-ordered split, so the week must contain several transitions of each state. The scripted walks in I6 supply labelled transitions even on a quiet day.
- The controller comparison alternates days to spread out daylight and weekday effects.

## 5. Order of collection

| When | Do | Gate before moving on |
|---|---|---|
| Before the run starts (by 16 Nov) | replace the Pi supply, check the clocks, freeze config, write the manifest | no throttling flags, clocks within a known offset |
| Day 1 | I1, I4 on the first 24 h, I6 baseline | gaps and jitter table filled, thresholds set from data |
| Days 1 to 7 | D1 to D6 run continuously; I7 labels | per-day data check passes (section 7) |
| Iteration 1 | I8 calibration in two conditions | gain and linearity for both conditions |
| Iteration 2 | I3, I9, I10, I14 | controller comparison and radio table filled |
| Iteration 3 | I2, I5, I11, I12, I13 | metrics table filled, security checks all pass |

## 6. Storage, naming and what stays out of git

- Layout: `data/raw/<run_id>/<source>.csv|jsonl` plus `manifest.json`. Derived output goes under `data/derived/`, never overwriting raw.
- Commit sensor data (D1, D2, D3, D8, D9), labels, and synthetic or redacted samples.
- Do not commit: Mac activity detail, calendar and Canvas contents, meeting notes or transcripts, post-it photos, secrets, tokens. The file `.dash_token` appears to be tracked in git: check it and rotate it before the repository link is shared.
- Speak to Dr Boyle before collecting D4, D6 and D7, because they can contain other people's information.

## 7. Daily data quality check (before any analysis)

- Frames per source against the expected rate, with gaps listed.
- Sequence numbers continuous, duplicates counted.
- Config hash unchanged since the start of the run.
- No throttling flags in D9.
- Clock offset still inside the recorded bound.
- Labels present for each hour with data.

A day that fails a check is kept but marked, and the failure is written in the iteration log.

## 8. Map from objective to data to figure

| Objective | Data | Tests | Report figure or table |
|---|---|---|---|
| O1 detect presence | D1, D4, D5 | I6, I7 | ROC and F1 table |
| O2 infer state | D1, D2, D4, D5 | I7 | confusion matrices, ablation |
| O3 identify lamp model | D2, D3 | I8 | calibration map, step response |
| O4 hold light steady | D2, D3 | I9 | controller comparison |
| O5 notes to tasks | D6, D7 | I14 | OCR and date-resolution table |
| O6 app and Home Assistant | D8, D10 | I2, I3, I11, I12 | latency per hop, security table |
| O7 private and efficient | D9 | I4, I5, I13 | metrics table |
| Simulator against real | D11 | simulator replay | design-time prediction figure |

## 9. Decisions to make before starting

1. Which ambient conditions count as the two for calibration (suggested: ceiling light off, ceiling light on).
2. Sampling rate for Mac activity (suggested one per 5 s) and how labels are entered during a normal day.
3. Where raw data lives during the run: the Pi's SD card, the Mac, or the NAS. A Pi on a failing supply is the riskiest place.
4. Whether the phone latency tests use home wifi and mobile data, or wifi only.
5. The retention rule for post-it images and for any text sent to the cloud.
