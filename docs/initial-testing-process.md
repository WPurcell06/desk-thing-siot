# Initial testing process

The order the hardware was brought up (as it happened), what was measured at each step, and what went wrong first. The source for every number is the dated log in `DECISIONS.md`; the dates there are 24 to 29 October 2026.

## The approach

- **Read-only first.** Every new device was first read, never written: the servo's registers were dumped before any move, the radio's registers were compared with the datasheet before any transmit.
- **One owner per device.** A serial port or SPI device can only be opened by one program. The app owns it normally; the test scripts stop the app, run, and restart it.
- **Check against the datasheet, not memory.** Packet formats, register maps and checksums were taken from the manufacturer documents and verified with their worked examples before being trusted.
- **Confirm before anything moves or transmits.** The servo is armed from the UI after a confirmation, and the app sends radio commands only after the Arm button is held for 1.5 seconds (state polls, which are only questions, need no arming).
- **Measure before tuning.** The servo and radar tuning decisions rest on numbers recorded in the log, not on feel alone.

## 1. XIAO radar (bench, before the Pi)

The radar module was brought up on the Mac first, with a raw hex dump, then a parser.

| Finding | Value |
|---|---|
| UART | 256000 baud, 8N1, 3.3 V |
| Pins | XIAO RX = D2, TX = D3, worked first time with no swap |
| Frame rate | About 10 frames per second, no bad frames in testing |
| Range gates | 9 gates, 0.75 m each by default |

What went wrong first: Seeed's `mmwave_for_XIAO` library uses a 9600 baud software serial and has a stack-array overrun in `getStatus()`, so the parser was written by hand from the manual. The raw radar output flickers for a person sitting still and typing, so the firmware filters it (median plus smoothing on distance, a travel-gated "moving" flag, an absence hold). Close-range energy saturated the gates; a 0.2 m gate mode removed that and makes still detection work from about 0.4 m, at the cost of range (1.8 m).

Calibration uses an empty-room baseline per gate. A Mac-side dashboard (`tools/dash.py`) was used for it.

## 2. Display, touch and kiosk (Pi)

The Pi boots into a `cage` kiosk showing the app at 1280x720 landscape. Order of discovery: the screen came up portrait, then landscape upside-down, then touch was inverted, then taps stopped registering after gesture handling was added. The causes and fixes are in [Pi setup](pi-setup.md).

## 3. XIAO over USB on the Pi

The XIAO link is one thread in the app that owns `/dev/xiao`. The camera also goes over USB, as binary frames mixed in with the JSON lines, and is switched off whenever the app starts so a crash cannot leave it streaming.

| Measurement | Value |
|---|---|
| Camera, QVGA over USB | About 9.5 frames per second, about 5.5 KB per frame |
| Full-resolution still (OV3660) | 2048x1536, about 400 KB, in about 3 seconds |
| App memory (resident) | About 108 MB |
| App CPU | About 18% of one core, with the radar streaming |

These were measured with the Pi's under-voltage warning active. The XIAO's Wi-Fi was left off for the Pi build; an earlier Wi-Fi preview needed modem sleep disabled to stay reachable.

## 4. Colour sensor (OPT4048)

Found at I2C address 0x44, device ID 0x0821. The first reading was 296 lux, chromaticity x = 0.399, y = 0.402, about 3720 K, which is plausible for a warm LED. I2C is driven with raw ioctls through the `libc` crate instead of a higher-level library, to keep the dependency count down on a 1 GB Pi. The sensor's per-channel CRC is not checked.

## 5. Servo (Waveshare SC09)

| Measurement | Value |
|---|---|
| Full telemetry read | 0.5 ms median (about 1800 reads per second); about 1 in 4500 reads was slow (42 ms) |
| Register dump | Matched the Feetech SCS15 table (ID 1, baud code 0, angle limits 20 to 1003) |
| Power-up | Torque on, holding target 520, before anything was written |

The protocol (packet checksum, register addresses, byte order) was taken from Waveshare's manual and reproduces the manual's four worked examples.

What went wrong and what was learned:

- The servo's output logic level is not documented, so both Pi UART pins go through series resistors.
- The potentiometer is unreliable at the ends of travel: readings below about 25 or above about 1000 are garbage, so those zones are treated as hold-only and bad jumps are rejected.
- The first assist prototype could run away, because the servo's own motion counted as a push by hand. The fix was to assist only when the hand carries the horn past the goal.
- A read bug (`EAGAIN` after `select`) once left the servo powered with a raised torque limit. The scripts now retry and always release the servo on exit, and `servo_safe.py` exists to undo it.
- The servo moves about twice as slowly toward higher positions than lower ones (a 90 degree move took 0.69 s up and 0.37 s down at full command). It was not the supply or the loop. The detent code caps the downward speed so both directions take about 0.7 s.
- The detent lock drifted because the motor was pinned at its torque limit; a torque term plus a bounded position trim fixed it. Detent positions were set to even spacing: 205, 512 and 819.

## 6. Radio

The radio took the longest. A Holtek BM5602-60-1 was wired first and verified read-only (chip version 56 02 01, all twelve non-volatile registers matching the datasheet). Its receiver could not be made to work, a CC2500 replaced it, and the lamp was then reverse engineered from the remote's own transmissions. The full story is in [Radio reverse engineering](radio-reverse-engineering.md); the reference is [Lamp protocol](lamp-protocol.md).

## Lessons learned

- A read-modify-write with no check can destroy a working state. A BC5602 register write of `0xFF` (what a chip that does not answer reads back) set a reset bit and wrecked the chip's calibration until it was power cycled. Helpers now refuse to write when reads return all ones.
- When two explanations fit (bad module or bad code), test the one that costs least: a stock `spidev` cross-check ruled out the software in minutes.
- Capturing a real device's own traffic is worth more than any amount of guessing at its protocol.
- Keep the decision log. Most of the pages here were written from it.
- Under-voltage is easy to ignore and hard to debug later. Check `vcgencmd get_throttled` early.
