# Adding the hub to the NAS

The NAS already runs a `deskthing` stack (Mosquitto with a password on 1883, MongoDB 8.0 with a login on 27017, Grafana on 3000), managed in Dockge at `docker/stacks/deskthing`. The hub reuses it: only the ingest service is new.

## Steps

1. Copy the repo's `hub/` folder into the stack folder, so you have `docker/stacks/deskthing/hub/ingest.py`.
2. In Dockge, open the `deskthing` stack, edit the compose, and paste the `hub-ingest` service from `ingest-service.yaml` under `services:`. Deploy.
3. Check the logs of `hub-ingest`: you should see `connected to broker`.
4. From the Mac, run the simulator against the broker (it reads the password from your environment):

   ```
   export MQTT_PASSWORD=...        # the stack's MQTT password, typed by you
   python3 hub/simulator.py --mqtt nas.local --port 1883 --user <the stack's MQTT user> --minutes 1
   ```

5. In the `deskhub` database, the `samples` collection should hold about 1,000 documents. That is the stage-1 check against the real services.

## Notes

- The ingest uses the MongoDB root login from the stack's `.env`. Later, create a user limited to the `deskhub` database and use that instead (a security row in the system evaluation).
- Do not forward ports 1883 or 27017 on the router. The phone app will use an authenticated API.
- Whatever is publishing on the broker now (for example Home Assistant) keeps working. The hub subscribes to `desk/#` only.
- `standalone/` holds a separate broker and MongoDB on other ports, only needed if you want the hub fully apart from the existing stack.
