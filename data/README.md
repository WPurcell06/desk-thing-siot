# Data

Only a small, derived sample of the recorded data is in this repository. **The full data set is available on request from the author.**

Everything in `data/sample/` comes from the desk sensors and the Pi itself. It contains no camera images, no post-it photos or text, no computer/app activity, no window titles or URLs, no calendar data and no wearable or health data. Dates are replaced by a day index (day 0 = first day of the week-1 run, a Tuesday in November 2026). Time of day is kept, in UTC, which equals UK local time for this run.

Regenerate it from the raw recorder files with:

```bash
python3 scripts/export_sample.py --src <run folder with radar-*.jsonl, light-*.jsonl, lamp-*.jsonl, health-*.jsonl, events-*.jsonl> --out data/sample --day 8
```

## How the raw data is recorded

`hub/recorder.py` runs on the Pi. It owns the XIAO (radar, camera, mic) over USB serial and the OPT4048 light sensor over I2C, subscribes to the lamp bridge's MQTT state, and writes one JSONL file per source per hour. Every line is an event envelope (`hub/envelope.py`):

```json
{"v":1, "source":"radar", "signal":"frame", "ts_sensor":<unix s>, "ts_ingest":null, "seq":<per-source counter>,
 "value":{...}, "meta":{"run_id":"week1","cfg_hash":"...","node":"pi-recorder"}, "hops":[{"name":"recorder","t":<unix s>}]}
```

The same envelopes are published to MQTT (`desk/<source>/<signal>`) and stored in MongoDB on the NAS by `hub/ingest.py`. Rates: radar about 8 to 10 frames/s, light about 10 readings/s, lamp one event per change, Pi health one sample per few seconds.

## Files

| File | Rows | What it is |
|---|---|---|
| `sample/desk_state_15min.csv` | one per 15-minute bin of the whole run (22 days) | Radar, light and lamp aggregated per bin |
| `sample/daily_summary.csv` | one per day | Daily totals |
| `sample/day_sample/radar_1hz.csv.gz` | one per second of day 8 | Radar, last frame in each second |
| `sample/day_sample/light_1hz.csv.gz` | one per second of day 8 | Ambient light, last reading in each second |
| `sample/day_sample/lamp_state.csv` | one per lamp state change on day 8 | Lamp on/off, brightness, colour temperature |
| `sample/replay/replay_10min.jsonl` | about 12,000 envelopes | Ten minutes of raw radar, light and lamp events from day 8, timestamps shifted to start at 2000-01-01T00:00:00Z |
| `sample/eval/*.json` | | Model evaluation results (see below) |
| `sample/eval/postit_reader_bench.csv` | one per reader | Post-it reader benchmark (cost, speed, accuracy) |

### desk_state_15min.csv

| Column | Meaning |
|---|---|
| `day` | Day index, 0 = first day of the run |
| `time` | Start of the 15-minute bin, HH:MM UTC |
| `radar_frames` | Radar frames recorded in the bin (0 = recorder down) |
| `presence_frac` | Fraction of frames where the radar reported presence |
| `still_frac`, `move_frac` | Fraction of frames with target state still / moving |
| `dist_cm_median` | Median target distance (cm) over frames with presence |
| `light_readings` | Light readings recorded in the bin |
| `lux_mean`, `cct_mean` | Mean illuminance (lux) and correlated colour temperature (K) at the desk |
| `lamp_on_frac` | Fraction of the bin the lamp was on (last known state carried forward; blank before the first lamp event) |
| `lamp_brightness` | Lamp brightness (0 to 255 scale used by the bridge) at the end of the bin, if on |

### daily_summary.csv

`day`, `weekday`, `radar_hours_recorded`, `present_hours` (radar presence, hours), `lux_mean`, `lamp_on_hours`, `lamp_state_changes`, `pi_temp_c_mean` (Pi SoC temperature), `pi_throttled_frac` (fraction of Pi health samples flagged throttled or under-voltage), `recorder_starts` (recorder restarts that day).

Known artefact: on days 2 to 4 the radar reported presence for all 24 hours. That is a static reflection the firmware held as a still target, not a person; the analysis flags and removes these stretches.

### day_sample/radar_1hz.csv.gz

`t_s` seconds since 00:00 UTC of the day; `presence` (0/1); `state` (`none`, `still`, `moving`); `dist_cm` filtered target distance; `detect_cm` raw detection distance; `dist_move_cm`, `dist_still_cm` moving and still target distances; `energy_move`, `energy_still` (0 to 100); `gate_m` range-gate size in metres (0.2 or 0.75, the firmware switches); `gm0`..`gm8` and `gs0`..`gs8` per-gate moving and still energies.

### day_sample/light_1hz.csv.gz

`t_s`; `lux`; `cct` (K); `x`, `y` CIE 1931 chromaticity; `ch0`..`ch3` raw OPT4048 channel counts.

### day_sample/lamp_state.csv

`t_s`; `on` (0/1); `brightness`; `color_temp` (K). Only changes are listed.

### replay/replay_10min.jsonl

Raw envelopes in the recorder's format, for the replay path:

```bash
python3 hub/ingest.py --file data/sample/replay/replay_10min.jsonl --sink-file /tmp/replayed.jsonl
```

### eval/

| File | Experiment |
|---|---|
| `a2.json` | Desk-state classification on 1-minute bins (working / meeting / watching / away-or-off): macro F1 and balanced accuracy with day-block bootstrap CIs for baselines (majority, hour-of-day profile, radar chip rule) and models (logistic, random forest, gradient boosting) on physical, time and combined features; feature importances |
| `a2b.json` | "Working at the desk" detection on desk days only: ROC AUC, PR AUC, F1 for the radar chip rule, an hour profile and learned models, with the train/test day split |
| `a3.json` | Focus blocks: predicting the next block's start, its duration and a 15-minute hazard; MAE and hit rates against median and seasonal baselines |
| `b_next.json` | Next activity category in 10 minutes (top-1, top-3, log loss) for frequency, persistence and Markov baselines and learned models; distraction prediction |
| `postit_reader_bench.csv` | Post-it reading with Claude Haiku/Sonnet (with and without personal context) and local Qwen2.5-VL 7B: CER, WER, item/due/action accuracy, plan F1, latency, cost per note |

Model code: `analysis/models/` (state, focus, next activity) and `postits/bench.py`. The models were trained on the full data set, which includes computer-activity labels that are not public, so they cannot be retrained from the sample alone.
