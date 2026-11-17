# Desk Hub Bench documentation

These pages explain how the bench was built, how each device was brought up and tested, and how the BenQ ScreenBar Halo 2 lamp was reverse engineered. They are written for someone learning embedded work who wants to repeat the steps. The dated decision log with every measured number is `DECISIONS.md` in the repository root.

## Reading order

1. [Hardware and wiring](hardware-and-wiring.md): what is connected to what.
2. [Pi setup](pi-setup.md): operating system, boot configuration, the kiosk service, SSH.
3. [Initial testing process](initial-testing-process.md): the order devices were brought up, what was measured, what failed first.
4. [Tests reference](tests-reference.md): every script in `tests/`, how to run it and what a pass looks like.
5. [Radio reverse engineering](radio-reverse-engineering.md): the story of getting the lamp to work.
6. [Lamp protocol](lamp-protocol.md): the reference for the frames, polls and reply words, with confirmed facts separated from hypotheses.
7. [Troubleshooting](troubleshooting.md): problems met along the way and their fixes.
8. [Backend design](backend-design.md): the planned Pi radio service, MQTT and Home Assistant side (written separately).
9. [Alexa control of the lamp](alexa.md): optional extra, Alexa to Home Assistant through a Cloudflare Tunnel and an AWS Lambda, with what is exposed and how to undo it.

## How to read the confidence labels

The radio pages separate what was confirmed from what is a guess:

- **Confirmed** means it was checked on the real lamp: a command visibly changed the lamp, or a frame passed its CRC check, or the lamp reported the matching value.
- **Hypothesis** means it fits the data but was not tested directly.
- **Unknown** means the data did not say.

The pages are plain Markdown, so they can be published with any documentation generator later.
