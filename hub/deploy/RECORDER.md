# Running the recorder on the Pi

The recorder owns the XIAO radar and the OPT4048, writes raw hourly files to `~/bench-data/<RUN_ID>/`, publishes the same events to the NAS broker, and serves a read-only local data service on `127.0.0.1:8765`. The kiosk's Data page reads that service, so the kiosk stays on during the run. Files are the source of truth: if the network or the NAS is down it keeps recording.

Tested on the Pi (60 s, files only): 574 radar frames (9.6 per second, median interval 100 ms, p95 124 ms, max 202 ms), 601 light readings (exactly 10 Hz), no sequence gaps, no light errors. Data service on the Pi: status, 39 variables and live series, recorder memory about 23 MB. The Pi was under-voltage (`0x50005`), recorded in the manifest and every health sample.

## One-time setup (steps that need you, and sudo)

The new kiosk is already deployed. Do these in order.

1. **Python environment with the MQTT library** (user level, no sudo; it sees the system `smbus2`):

   ```
   python3 -m venv --system-site-packages ~/recorder-venv && ~/recorder-venv/bin/pip install paho-mqtt
   ```

2. **Put only the MQTT login on the Pi**, from your Mac (the grep copies just those two lines), then add the run settings:

   ```
   grep -E '^(MQTT_USER|MQTT_PASSWORD)=' /Users/wpurcell/dev/bench/hub/deploy/.env.local | ssh -i ~/.ssh/id_ed25519_bench pi@deskpi.local 'mkdir -p ~/.config && cat > ~/.config/desk-recorder.env && chmod 600 ~/.config/desk-recorder.env'
   ssh -i ~/.ssh/id_ed25519_bench pi@deskpi.local 'printf "RUN_ID=week1\nCONDITION=ceiling-on\n" >> ~/.config/desk-recorder.env'
   ```

3. **Make the kiosk stop opening the XIAO** (one line in `bench.toml`, then restart the kiosk). Do this before the recorder starts, or two programs will split the radar bytes. The recorder refuses to start while another process holds the port, but fix it here first:

   ```
   ssh -i ~/.ssh/id_ed25519_bench pi@deskpi.local "sed -i 's/^\[xiao\]/[xiao]\nenabled = false/' ~/bench/bench.toml && sudo systemctl restart bench"
   ```

   With this set, the kiosk's Radar and Camera pages show "disabled: the recorder owns the XIAO". The Data page, Light, Servo and Radio pages still work. To undo: set `enabled = true` and restart `bench`.

4. **Install and start the recorder as a user service.** This needs no sudo: the Pi has linger on, so a user service starts at boot. (The system-level `desk-recorder.service` file is kept for reference but needs your sudo password.)

   ```
   mkdir -p ~/.config/systemd/user && cp ~/bench/hub/deploy/desk-recorder.user.service ~/.config/systemd/user/desk-recorder.service
   systemctl --user daemon-reload && systemctl --user enable --now desk-recorder
   ```

   (From the Mac: `scp hub/deploy/desk-recorder.user.service pi@deskpi.local:.config/systemd/user/desk-recorder.service`.)

## Check it

```
systemctl --user status desk-recorder
cat ~/bench-data/week1/events-*.jsonl              # expect mqtt_connect rc=0, then recorder_start (the user journal is not persisted)
ls -la ~/bench-data/week1
curl -s http://127.0.0.1:8765/api/status
```

The kiosk's Data page should show `REC week1` with the sample rates and live charts.

## Stop it and give the XIAO back to the kiosk after the run

```
systemctl --user disable --now desk-recorder
ssh -i ~/.ssh/id_ed25519_bench pi@deskpi.local "sed -i '/^enabled = false/d' ~/bench/bench.toml && sudo systemctl restart bench"
```

## Notes

- The ambient `CONDITION` is part of the manifest. Change it in the env file and restart the service when the room lighting setup changes, and note the time.
- A new start with the same `RUN_ID` continues the sequence numbers and adds a session to `manifest.json`.
- Copy the data to the Mac daily: `rsync -a pi@deskpi.local:bench-data/ ~/bench-data-copy/`.
- From the Mac you can view the real data in a browser dev server through a tunnel: `ssh -L 8765:127.0.0.1:8765 pi@deskpi.local`, then open `http://localhost:5173/?api=http://127.0.0.1:8765`.
