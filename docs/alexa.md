# Alexa control of the desk lamp (optional extra)

"Alexa, turn the desk lamp on / off / to 30 percent" works from an Echo or the Alexa app, and the Alexa app shows the lamp's real state. This is an optional extra outside the marked plan. It was built on 17 Nov 2026 in about three hours, without Nabu Casa.

## The chain

```
Alexa (voice or app)
  -> Alexa Smart Home skill "Desk Hub" (development stage, English UK, owner's account only)
  -> AWS Lambda desk-hub-alexa (eu-west-1, Python 3.15, hub/alexa/lambda_function.py)
  -> https://ha.example.com/api/alexa/smart_home   (Cloudflare Tunnel nas-alexa, outbound only)
  -> cloudflared container on the NAS (host network) -> Home Assistant :8123
  -> MQTT desklamp/light/set -> kiosk bridge on the Pi (src-tauri/src/mqtt.rs, [mqtt] commands = true)
  -> CC2500 radio -> lamp; the lamp's read-back state comes back on desklamp/light/state
Home Assistant -> Alexa event gateway (api.eu.amazonalexa.com/v3/events): ChangeReport on every lamp change
```

The bearer token in each directive comes from account linking against Home Assistant's own OAuth (`/auth/authorize`, `/auth/token`, client ID `https://layla.amazon.com/`, scope `smart_home`). It is linked to a non-admin Home Assistant user `alexa`.

## What is exposed

- `ha.example.com` serves all of Home Assistant through the tunnel, so the Home Assistant phone app also works without Tailscale (the user chose this). It is protected by Home Assistant's login, two-factor login on the admin account, and IP banning after 5 failed attempts.
- Tunnel routes, matched in order: `^/api/alexa/smart_home$`, `^/auth/token$`, then everything on `ha.example.com`. **Back to Alexa-only:** delete the third route. Then everything except the two Alexa paths returns 404.
- Home Assistant and, since 25 Nov 2026, the GSD to-do API are routed. GSD has its own route on the same tunnel: `gsd.example.com`, path `^/api/`, to `localhost:8787`, behind a Cloudflare Access service-token policy (details in `~/dev/gsd/docs/deploy.md`). MongoDB, MQTT, Dockge and the other NAS services stay Tailscale-only.
- Home Assistant exposes one entity to Alexa: `light.desk_lamp_desk_lamp` (filter in `configuration.yaml`).

## Where things live

| Piece | Location |
|---|---|
| Lambda code (no secrets) | `hub/alexa/lambda_function.py` |
| cloudflared stack | `hub/alexa/cloudflared-compose.yaml`, deployed to `/Volumes/docker/stacks/cloudflared/` (token in its `.env`, NAS only) |
| Home Assistant config | `hub/alexa/ha-config.yaml` (a copy of what was added), deployed in `configuration.yaml` on the NAS; client ID and secret in `secrets.yaml` on the NAS |
| HTTP / reverse-proxy settings | Home Assistant UI, Settings > System > Network > HTTP server (since 2026.8 a YAML `http:` block is ignored) |

## Measured

- Discovery returns exactly one device, "Desk lamp" (PowerController, BrightnessController, ColorTemperatureController).
- Voice "turn on" at 19:05:11.4 reached `desklamp/light/set`, and the lamp confirmed ON at 19:05:13.0 (about 1.6 s on the lamp side).
- A change made in Home Assistant at 19:04:57.9 was confirmed by the lamp at 19:04:59.4, pushed to Alexa, and the app showed it without being refreshed.

## Problems met

1. **The `http:` YAML block was ignored.** Home Assistant 2026.8 moved the HTTP settings into the UI, so requests through the tunnel were rejected ("not set-up for reverse proxies"). Fixed in the UI: trust X-Forwarded-For only from `127.0.0.1` and `::1`. Saving there needs a confirmation in a dialog within 60 seconds, or it reverts.
2. **Test requests banned the home IP.** Unauthenticated test requests count as failed logins, so after 5 of them Home Assistant banned the home public IP. Fixed by removing the entry from `ip_bans.yaml` and restarting. Keep unauthenticated tests to two or three.
3. **Cloudflare blocked the Lambda.** Its bot check rejects Python's default user agent `Python-urllib/3.x` (403, error 1010). The Lambda now sends `desk-hub-alexa-lambda/1.0`.
4. **The Lambda had no `BASE_URL`.** The environment variable was never saved, so every directive stopped in about 2 ms without logging anything. Fixed, and every error path now logs.
5. **The Alexa app was out of sync.** Home Assistant answers a directive before the lamp confirms its new state, and nothing corrected Alexa afterwards. Fixed with proactive events: "Send Alexa Events", `endpoint`, `client_id` and `client_secret` in Home Assistant, and a re-link of the skill.
6. **Debug logging recorded tokens.** Home Assistant echoes the bearer token in its reply, so with `DEBUG` on the full reply leaked short-lived access tokens into CloudWatch. The Lambda now logs only the reported properties, and `DEBUG` is off.

## Known limitation

While the radio transmits, the kiosk publishes `desklamp/lamp/available offline` for about 0.5 s, so the lamp blinks "unavailable" in Home Assistant and Alexa on every command. It is cosmetic. Changing it means editing the kiosk on the Pi, which waits until the data run ends (about 24 Nov).

## Data-run note

Alexa and Home Assistant commands change the real lamp, so the recorder logs them as `source=lamp` state changes. The test commands on 17 Nov (17:52 to 17:53 UTC from Home Assistant, then 18:56 to 19:06 UTC from Alexa and Home Assistant) are listed in the logbook so the analysis does not mistake them for controller behaviour.

**Who changed the lamp.** Home Assistant records the context user of every lamp change: the `Alexa` user means a voice or Alexa app command, the admin user means the HA UI, and no user means the lamp itself (its own controls or a poll correcting the value). History retention was raised from 10 to 30 days on 17 Nov (`recorder: purge_keep_days: 30`), so the whole week-1 run is kept. For analysis, export it with `GET /api/logbook/<start>?entity=light.desk_lamp_desk_lamp` and join it to the recorder data by timestamp.

## Undo

1. Disable the skill in the Alexa app, delete the skill and the Lambda.
2. Stop and delete the `cloudflared` stack in Dockge, then delete tunnel `nas-alexa` and the `ha` DNS record in Cloudflare.
3. Restore `configuration.yaml.bak-20261117-alexa` and `secrets.yaml.bak-20261117-alexa`. In the UI, turn Trust X-Forwarded-For off, remove the trusted proxies and clear the Internet URL. Restart Home Assistant.
4. Delete the Home Assistant user `alexa`. That also revokes its tokens.
