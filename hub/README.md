# Hub

The data path behind the desk assistant: one event format, a simulator for testing without hardware, and an ingest service that validates and stores everything.

| File | What it does |
|---|---|
| `envelope.py` | The event envelope and its validator (standard library only) |
| `simulator.py` | Deterministic fake radar, ambient light and lamp state with ground truth. Design-stage emulation, never results |
| `ingest.py` | Validate, stamp `ts_ingest` and a hop, store to a file or MongoDB; subscribe to MQTT or replay a file. Bad messages go to a rejects store |
| `recorder.py` | Runs on the Pi: owns the XIAO and the light sensor, writes raw hourly files, publishes the same events to the NAS, and records health and the run manifest. Install steps in `deploy/RECORDER.md` |
| `recorder_api.py` | Read-only data service the recorder starts on 127.0.0.1:8765: `/api/status`, `/api/variables`, `/api/series`. The kiosk's Data page reads it |
| `verify_live.py` | Publishes 20 s of simulated sensors to the NAS broker and counts what MongoDB stored |
| `deploy/` | Compose files for a private broker, MongoDB and ingest on the NAS, with a README for the steps you do yourself |
| `tests/test_hub.py` | 38 tests: envelope, simulator, ingest, batching, recorder, data service |

```
python3 -m unittest discover -s hub/tests -v
python3 hub/simulator.py --minutes 10 --out /tmp/sim.jsonl --truth /tmp/truth.jsonl
python3 hub/ingest.py --file /tmp/sim.jsonl --sink-file /tmp/stored.jsonl
```

The raw files recorded on the Pi use the same envelope, so they can be replayed into the hub later.
