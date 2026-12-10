# Backend design: lamp gateway, MQTT, Home Assistant and Alexa

Goal: control the BenQ ScreenBar Halo from Alexa (and Home Assistant), with the Pi as the only device that talks to the lamp's radio, and the NAS running everything else.

## Where each piece runs

```
 Alexa / Echo  <--Matter or cloud-->  Home Assistant  <--MQTT-->  Mosquitto        (all on the NAS, Docker)
                                                                      ^
                                                                      | MQTT over the LAN (plain TCP 1883, username + password)
                                                                      v
                                                        Pi: bench app (kiosk) + radio  <--2.4 GHz-->  ScreenBar Halo lamp
                                                              SPI: CC2500 board
```

| Piece | Runs on | Why |
|---|---|---|
| CC2500 radio, lamp protocol, state polling | Pi | The radio board is wired to the Pi's SPI pins. Nothing else can reach the lamp. |
| MQTT bridge (`src-tauri/src/mqtt.rs`) | Pi, inside the bench app | Built. Publishes the lamp's real state, takes commands. Off by default. |
| Mosquitto (MQTT broker) | NAS (Docker) | Always on, one place for messages, Home Assistant subscribes to it. |
| Home Assistant | NAS (Docker) | Turns MQTT entities into a light that voice assistants understand. |
| Alexa link | NAS (Matter bridge container) or Home Assistant Cloud | See "Alexa" below. |

## The Pi side (built)

`mqtt.rs` runs inside the kiosk app. When `[mqtt] enabled = true` in `bench.toml` it connects to the broker and:

- publishes Home Assistant discovery messages (retained) so the lamp appears on its own: a **light** (on/off, brightness, colour temperature in Kelvin) and a **select** called "lights" (Front / Back / Both);
- publishes the lamp's **real state**, read back from the lamp (power, which lights, brightness, colour), not what was last commanded. State is retained, so a restarted Home Assistant knows the lamp immediately;
- publishes availability twice: the bridge itself (last-will message, so a dead Pi shows as unavailable) and the lamp (it answered a poll in the last 90 seconds);
- accepts commands, **only if `[mqtt] commands = true`**. That setting replaces the touchscreen's hold-to-arm, which a remote client cannot do. With it off the bridge only publishes.

Topics (base `desklamp`):

| Topic | Direction | Payload |
|---|---|---|
| `desklamp/status` | Pi to broker, retained | `online` / `offline` (last will) |
| `desklamp/lamp/available` | Pi to broker, retained | `online` / `offline` |
| `desklamp/light/state` | Pi to broker, retained | `{"state":"ON","brightness":1-255,"color_mode":"color_temp","color_temp":Kelvin}` |
| `desklamp/light/set` | broker to Pi | any subset of `state`, `brightness`, `color_temp` |
| `desklamp/lights/state` | Pi to broker, retained | `Front`, `Back` or `Both` |
| `desklamp/lights/set` | broker to Pi | `Front`, `Back` or `Both` |

Mapping rules (all unit-tested, and tested against a real Mosquitto broker):

- Brightness: the lamp's `4C`..`FE` maps linearly to Home Assistant's 1..255.
- Colour: the lamp's dial `00` (cool) .. `64` (warm) maps linearly to 6500 K .. 2700 K (`kelvin_cool` / `kelvin_warm` in `bench.toml`). The BenQ spec says 2700 to 6500 K; the dial being linear is an assumption.
- A light-select frame also switches the lamp on (that is what the real controller does), so a Kelvin change or a "Front" selection on a lamp that is off turns it on. Home Assistant normally sends `state: ON` with those anyway.
- ON uses the lamp's remembered lights and colour (it keeps them while off). OFF sends the off frame.
- Commands go through the same queue as the touchscreen: three copies per frame, read back from the lamp, resend up to three times.

## The NAS side (to build)

Three containers on the Ugreen NAS. This is a sketch: check each image's current documentation before relying on it.

```yaml
# docker-compose.yml (sketch, unverified)
services:
  mosquitto:
    image: eclipse-mosquitto:2
    ports: ["1883:1883"]
    volumes: ["./mosquitto:/mosquitto/config", "./mosquitto-data:/mosquitto/data"]
    # config: allow_anonymous false, password_file, persistence true
  homeassistant:
    image: ghcr.io/home-assistant/home-assistant:stable
    network_mode: host            # Matter and mDNS need the real LAN
    volumes: ["./ha:/config"]
  matter-bridge:                  # e.g. Home-Assistant-Matter-Hub or Matterbridge: pick one
    network_mode: host
```

Notes:

- Home Assistant in a plain container has no add-on store, so the Matter bridge runs as its own container, not an add-on.
- Create a Mosquitto user for the Pi and one for Home Assistant. Do not leave the broker anonymous, and do not expose 1883 outside the LAN.
- In Home Assistant, add the MQTT integration pointing at Mosquitto. The lamp then appears by itself through discovery.

## Alexa

Options found (see also the sources in the main chat):

| Route | Cost | Notes |
|---|---|---|
| Matter bridge (Home-Assistant-Matter-Hub, Matterbridge) | free | Home Assistant entities published as Matter devices; add them in the Alexa app. Needs an Echo that supports Matter. Recommended. |
| Home Assistant Cloud | subscription | Easiest. Exposes entities to Alexa through the cloud. |
| Emulated Hue | free | Presents devices as Hue lights; local control reportedly only on some older Echo models. |
| Custom Alexa skill on AWS | free tier, more work | Overkill for one lamp. |

What Alexa can do with this lamp: on/off, brightness, colour temperature ("make the desk lamp warmer"), and state questions ("is the desk lamp on?"), because the Pi publishes the real state. Front/back/both is a Home Assistant select, which Alexa cannot use directly. Two ways round it, to decide later: scenes/scripts named "desk lamp front only" and so on, or separate light entities for front and back.

## Reliability and safety

- **Never sends at start-up.** The bridge first reads the lamp (polls need no arming, they are the controller's own queries) and only then publishes state.
- **State survives restarts**: retained messages on the broker, and the lamp's own memory.
- **If the Pi or the radio is down**: Home Assistant shows the lamp as unavailable (last will plus the `lamp/available` topic).
- **If someone uses the physical remote**: the next poll (every 10 seconds, `poll_secs`) picks it up and the state topic updates.
- **Rate**: a slider drag in Home Assistant produces many commands; only the last in a burst is read back and verified.
- **Security**: the broker is LAN-only with a password; commands are off unless `commands = true`; the radio transmits at -20 dBm to one address.
- The kiosk app owns the SPI radio. The test scripts in `tests/` stop the app to use it, which also pauses the MQTT bridge while they run.

## Stages

1. **Done**: MQTT bridge in the app, off by default, with unit tests and a broker round-trip test. Deploying it changes nothing until `[mqtt]` is enabled.
2. **Next**: NAS containers (Mosquitto, Home Assistant, Matter bridge), enable `[mqtt]` on the Pi, add the lamp in the Alexa app.
3. **Later, if it hurts**: move the radio into its own small service on the Pi so UI deploys and test scripts do not interrupt Alexa. The kiosk app would then talk to it over localhost.
4. **Extras**: Auto brightness (frames `E1 01` / `E1 02`, behaviour unknown), scenes for front/back.

## How to enable it (once the NAS side exists)

On the Pi, edit `~/bench/bench.toml` (deploys never overwrite it) and set:

```toml
[mqtt]
enabled = true
host = "<NAS address>"
username = "<mosquitto user>"
password = "<password>"
commands = false        # first just watch the state appear in Home Assistant; set true when you want control
```

Then restart the app and look for the lamp in Home Assistant under the MQTT integration.

## Open questions

- Which Echo model(s)? Matter support differs between models.
- Is Home Assistant already running anywhere?
- Front and back as one light plus a selector, or as separate Alexa devices?
- The colour range in Kelvin is assumed linear between 2700 K and 6500 K; check by comparing the lamp against a known reference.
