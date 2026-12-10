# Handoff: Alexa control of the desk lamp (plan, then implement)

Written 17 Nov 2026 for a fresh session. Goal: "Alexa, turn the desk lamp on / off" (and brightness) works, using Home Assistant already running on the NAS, reached from Alexa through a free Cloudflare Tunnel on the user's own domain and their own Alexa Smart Home skill. No Nabu Casa. Plan first, show the plan, then implement only after the user says go.

## Context in five lines

- Project: Desk Hub, a Sensing and IoT coursework (DESE71003). Due 4pm 10 Dec 2026. Solo student. Week-1 data run is recording until about 24 Nov, so do not disturb the Pi, the NAS database or the MQTT broker.
- Alexa is optional (not in the marked plan). Keep it to about two hours and do not let it slip the critical path (pipeline, estimator, close the loop, evaluation, report). The plan lives in the Notion database "Desk Hub Plan".
- Repo: `/Users/wpurcell/dev/bench` (git, branch main, no remote). Docs index: `docs/`. Read `docs/hardware.html`, `docs/radio.html` and `docs/lamp-protocol.html` only if you need the lamp protocol.
- Home Assistant already runs on the NAS and already has the lamp (see below). So the work is only the link from Alexa to Home Assistant.
- The user works with Claude Code on a Mac. Credentials and tokens go in git-ignored env files only, never in chat, a commit or a doc.

## What exists already (verify, do not assume)

- NAS: Home Assistant in Docker, stack at `/Volumes/docker/stacks/homeassistant` (share mounted on the Mac as `/Volumes/docker`; open `smb://nas.local/docker` in Finder if it is not mounted). Host networking, port 8123, so `http://nas.local:8123` on the LAN. Other stacks are next to it, managed with Dockge. DeskThing stack: `/Volumes/docker/stacks/deskthing` (Mosquitto, MongoDB, `hub-ingest`, Grafana). Do not edit that stack.
- Home Assistant's MQTT integration points at `localhost:1883` as user `bench`. Entities created by MQTT discovery: `light.desk_lamp_desk_lamp` (on/off, brightness 0-255, colour temperature) and `select.desk_lamp_desk_lamp_lights` (Front, Back, Both).
- The kiosk on the Pi (`deskpi.local`, user `wpurcell`) runs an MQTT bridge (`src-tauri/src/mqtt.rs`). Topics under base `desklamp`: it publishes retained `desklamp/light/state` (JSON), `desklamp/lights/state`, `desklamp/lamp/available`, `desklamp/status`, and subscribes to `desklamp/light/set` and `desklamp/lights/set` only when `commands = true`. On the Pi, `~/bench/bench.toml` has an `[mqtt]` block with `commands = true` (set 17 Nov). Backups sit next to it as `bench.toml.bak-*`.
- Lamp control is over a 2.4 GHz radio from the XIAO board. The radio has safety rules: rate limits, no transmission at start-up, and an arming rule. Read `docs/lamp-protocol.html` and `src-tauri/src/` before assuming a remote command will always transmit.
- The recorder logs lamp state changes into the data run (`source=lamp`), so Alexa commands will appear in the data as lamp changes. That is fine, but note it in the logbook so analysis does not mistake them for the controller.
- Pi SSH: `ssh -i ~/.ssh/id_ed25519_bench pi@deskpi.local`. MQTT/Mongo credentials: `hub/deploy/.env.local` (git-ignored).

## Hard rules for this task

1. Never expose MongoDB or MQTT to the internet. (A memory note says the app reaches the NAS only through an authenticated API.)
2. Do not change NAS or router security settings, and do not enter sudo passwords. Adding a `cloudflared` container to the NAS is a public-facing change: show the compose file and diff, and get the user's explicit go-ahead before it goes on the NAS.
3. Expose only what Alexa needs. Preferred: Cloudflare Tunnel public hostname limited to the paths `/api/alexa/smart_home` and the account-linking paths (`/auth/*`), not the Home Assistant web UI. Check the current Home Assistant and Cloudflare docs for the exact path rules and whether account linking needs more.
4. Tokens (Cloudflare tunnel token, Home Assistant long-lived or OAuth secrets, AWS and Amazon credentials) go only in git-ignored env files. Do not type them into forms for the user. The user does every sign-in.
5. Use the gstack `/browse` skill for web browsing, not the claude-in-chrome tools.
6. Do not commit `cad/` or `result.json`. Commit only when the user asks.

## Plan to propose (check against the current docs; the details below are from memory)

Step 0, before any Alexa work: prove the chain Home Assistant → MQTT → Pi → lamp with a real on/off from the Home Assistant UI. This has never been tested on the real lamp, and Alexa cannot work if it does not. Watch the Pi MQTT log or `desklamp/light/set` with a client to see the command arrive, and confirm the lamp actually changes. If the radio arming rule blocks remote commands, stop and tell the user.

Step 1, tunnel: a `cloudflared` container on the NAS with the token in an env file (the user creates the tunnel and copies the token). Public hostname such as `ha.<their domain>` to `http://localhost:8123`, with the path restriction in rule 3.

Step 2, Home Assistant config: `http` settings so it works behind a proxy (`use_x_forwarded_for`, `trusted_proxies` with the container's address), and an `alexa:` / `smart_home:` config that exposes only `light.desk_lamp_desk_lamp` (entity filter). Back up the existing config first and validate it before restarting Home Assistant.

Step 3, Alexa skill (user does the console work, you supply the values): Alexa Smart Home skill in the Amazon developer console, development mode (works for the owner's own account without publishing). Use the user's region (UK/EU endpoints). Lambda function (AWS free tier) that forwards directives to `https://<hostname>/api/alexa/smart_home` using the access token from account linking. Account linking against Home Assistant's OAuth (authorize and token URLs on the hostname, scope for smart home, the Alexa redirect URLs shown in the console). Write the Lambda code in the repo (for example `hub/alexa/lambda_function.py`) with no secrets in it.

Step 4, test: link the skill in the Alexa app, "Alexa, discover devices", then lamp off, on and a brightness change. Record the result with a screenshot or short clip for the report and the video.

Step 5, document: a logbook entry (Notion "Desk Hub Logbook" and `logbook/`), a short section in the docs, and update the Notion plan row "Optional: Alexa for the lamp (Nabu Casa)" to done, renaming it to the Cloudflare route.

## Unknowns to check first

- Home Assistant version, and whether `configuration.yaml` already has `http:` or `alexa:` blocks.
- Which domain the user owns and whether it is already on Cloudflare (if not, moving its nameservers is the user's call).
- That the NAS can reach Cloudflare outbound, and which user the Home Assistant container runs as.
- Whether lamp commands from MQTT actually transmit while the recorder is running (the XIAO has one owner at a time).
- Current Alexa developer console requirements for Smart Home skills (they change).

## Done when

- "Alexa, turn off the desk lamp" and "turn on" work from an Echo or the Alexa app, and the lamp changes.
- Only the lamp is exposed, only the needed paths are public, and there are no secrets in the repo.
- The change is documented and reversible (the compose stack and the Home Assistant config diff can be removed cleanly).
