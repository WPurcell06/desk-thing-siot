# Deploying the hub on the NAS

This starts a private broker (port 1884), a private MongoDB (port 27018) and the ingest service. It does not touch the broker, MongoDB or Home Assistant already on the NAS.

## You do these steps (passwords are yours to type)

1. Copy this `hub/` folder to the NAS (for example a shared folder), or paste `docker-compose.yml` and `mosquitto.conf` into the NAS Docker app.
2. `cp .env.example .env` and edit it. Choose two passwords. Keep `.env` out of git.
3. Create the broker's password file once. Run this in the `deploy` folder, and type the same password as `MQTT_PASSWORD` when it asks:

   ```
   docker run --rm -it -v "$PWD":/work eclipse-mosquitto:2 mosquitto_passwd -c /work/passwd hub
   ```
4. `docker compose up -d`, then `docker compose logs -f ingest`. You should see `connected to broker`.
5. Do not forward ports 1884 or 27018 on the router. They are for the LAN only.

## Check it works from the Mac

```
MQTT_PASSWORD=... python3 hub/simulator.py --mqtt nas.local --port 1884 --user hub --minutes 1
```

Then check the `samples` collection in the `deskhub` database has about 1,000 documents. That is the stage-1 check against the real services.

## If MongoDB will not start

`mongo:7` needs a CPU with AVX. If the container exits straight away mentioning AVX, change the image to `mongo:4.4`.
