# Radio reverse engineering: the BenQ ScreenBar Halo 2

How a Raspberry Pi came to control a BenQ ScreenBar Halo 2 lamp over its own 2.4 GHz link. The method was to listen to the lamp's wireless controller, work out the packet format from what it sends, and then send the same kind of packets.

Statements are labelled **Confirmed** (checked on the real lamp: it reacted, or a CRC passed, or the lamp reported the matching value), **Hypothesis** (fits the data, not tested directly) or **Unknown**. The precise reference is [Lamp protocol](lamp-protocol.md).

The BenQ ScreenBar Halo 2 home-automation project on GitHub (kuzmin-no) was read as documentation only for the approach. It has no licence, so none of its code was copied.

## 1. Starting point

The lamp comes with a wireless controller (a dial and buttons). The aim was a Radio page on the Pi that works as the controller. That reversed the original rule that the bench would never transmit, so transmitting was put behind a confirmation. The BenQ project suggested the lamp uses a Holtek BC5602 transceiver at 2405 MHz, GFSK, 125 kbps, which a BM5602-60-1 module (BC5602 inside) could talk to directly. **Hypothesis**, later partly borne out: the lamp's own chip is a BC5602-family part (a forum post infers this from the FCC filing; there was no teardown).

## 2. The BM5602 attempt

The module was wired to SPI and checked read-only.

- **Confirmed:** the chip answered over SPI (chip version 56 02 01) and all twelve non-volatile registers matched the datasheet's power-on values.
- **Confirmed:** the chip's receiver could never start. Turning receive on (the RX strobe, or CE high) reset the whole chip every time, 100% of attempts, while every other state (sleep, standby, flush, calibration) was fine.
- **Ruled out:** loose joints (wiggle test), a 470 uF bypass capacitor, the GIO wires, wiring order, a separate 3.3 V supply, and my own SPI code (a stock `spidev` library cross-check gave the same result).
- **Self-inflicted problem, fixed:** an early read-modify-write wrote 0xFF back into a register, which set the chip's core-reset bit and wrecked its calibration until a full power cycle. The helper now refuses to write when reads return all ones.
- **Unknown:** the cause. The leading explanation was a faulty module or damaged RF section. A pad then broke while rewiring, and the BM5602 was abandoned. Its listing's pad order was checked against the wiring and matched.

## 3. Switching to a CC2500

A TI CC2500 on a breakout board with a soldered header replaced it (the 247geek board). The lamp's signal is GFSK at 125 kbps on 2405 MHz, which the CC2500 can do. The BenQ project lists it as one of its supported transceivers. It needs a different frame handling, because the CC2500 has no 9-bit packet header and no automatic acknowledgements, so frames are built as raw bits (see the protocol page).

- **Confirmed:** `tests/test_cc2500.py` reads PARTNUM 0x80 and VERSION 0x03, and ten of eleven power-on registers match the datasheet. The odd one, IOCFG2, reads 00 where the datasheet says 29. It only sets what an unused output pin does and has not mattered.

## 4. Listening to the controller

This took several tries.

1. **Sync word.** The BenQ recipe sets the controller to a known state (back light 10%, colour 3925 K) and uses a stretch of the payload as a sync word. The CC2500's sync word is only 16 bits, so the last two bytes (`0F 55`) were used. In a 25 second run this produced 39 matches, none of which looked like a frame. **Confirmed:** they were noise.
2. **Signal strength.** A first signal-strength run froze at exactly -103.0 dBm, which a live receiver cannot do. **Confirmed (my bug):** false syncs filled the 64-byte buffer, the chip left receive mode, and the reading froze. After the fix the readings moved, and spikes followed the controller's button presses. **Confirmed:** the CC2500 hears the controller at 2405 MHz. **Hypothesis:** that means the board's crystal is close to 26 MHz (not read off the board).
3. **Raw bursts.** A new mode recorded the raw bits of each transmission (carrier-sense start, no sync word) and searched them in software at every bit offset, in both polarities. With a 464 kHz receive filter, 80 bursts found nothing (the longest run of alternating bits was 15, which is what noise gives). With the filter widened to 812 kHz, clean bursts appeared after the first few noisy ones. **Hypothesis:** the narrow filter clipped the signal (the lamp's signal is roughly 445 kHz wide). Not proven: button presses also differed between the two runs.

## 5. Finding the address

In the clean bursts the same bit sequence appeared at different bit offsets: `55 32 96 48 B0` shifted by a few bits each time.

- **Confirmed:** a tally over 10 bursts put `32 96 48 B0` in 10 of 10, and every other candidate once.
- **Confirmed:** the frame format follows the BC5602 datasheet. A preamble of `01010101`, then the 4-byte address, then a 9-bit packet control field, then the payload, then a CRC. The CRC is CRC-CCITT (polynomial 0x1021, start value 0xFFFF) over the address, packet control field and payload. **27 of 28** complete frames captured from the real link carried a valid CRC. The one that failed was probably a bit error.
- **Unknown:** the datasheet says the address's top nibble should be `0001` or `1110`; `0x32` is neither, yet the frames decode with valid CRCs.
- The BenQ project says the address is not fixed, so **Hypothesis:** each lamp and controller pair has its own address and needs its own capture.

## 6. What the controller sends

- **Confirmed:** with nobody touching the controller it sends nothing at all (0 frames in 8 seconds). The link is event driven; there is no heartbeat.
- **Confirmed:** the control messages are 2-byte frames. The BenQ README describes 10-byte payloads; none were ever seen. **Hypothesis:** its README is for different firmware or a different layer of the protocol.
- **Confirmed:** the first byte selects a function and the second is a value. Brightness frames start `C5`, colour temperature frames start `C3`; turning the dial moves the value smoothly.
- **Confirmed:** the lamp answers with bare acknowledgements (no payload) and with 2-byte state words.
- Frames arrive several per burst, with the 2-bit packet counter (PID) cycling 0 to 3 but not in strict order.

A guided capture script walked through each controller function, tagged the frames by step, and showed which ones were new compared with a hands-off baseline. That produced the first list of frames per button.

## 7. First transmissions

The first transmission was a brightness frame replayed from the capture. **Confirmed:** the lamp reacted. The script reported no acknowledgement, which turned out to be a listening problem, not a delivery problem (section 8).

A guided probe then sent one candidate frame at a time and recorded what the lamp visibly did.

| Frame | Lamp did (confirmed by eye) |
|---|---|
| `C2 36` | on, front light only |
| `83 36` | on, back light only |
| `C3 10` / `C3 49` | both lights, white / warm |
| `C2 10` / `C2 49` | front only, white / warm |
| `43 3A`, `43 36` | off |
| `C5 59` / `C5 FE` | dimmer / brighter (both lights on) |
| `C4 80` | front only, about a quarter brightness |

So the first byte of the light frames selects the lights, and the second byte is the colour temperature. The commands are absolute (set this state), not toggles; an early guess that `C2 36` was a mode button was wrong, it was "on". Brightness first seemed broken because the app always sent `C5`, the both-lights brightness frame.

Some results depended on the state before the probe (the lamp was not reset between frames). The probe script now sends a reference state before every frame.

The dial ends were then read from the controller's own frames: brightness `4C` to `FE`, colour `00` (cool white) to `64` (warm). Each end repeats at the end of the dial.

## 8. Hearing the lamp's replies

The lamp answered the controller's polls, but never answered ours, in every probe ("nothing heard"). Three things were wrong with my listening:

1. The radio was left on 2-FSK modulation instead of the lamp's GFSK.
2. It relied on carrier detection to start receiving, which may have fired on the end of my own transmission.
3. The decoder demanded a perfect 8-bit preamble. The first bits of a reply are damaged while the receiver settles.

A new test sent each poll padded with a long run of alternating bits, so the chip's fixed packet length kept it receiving for about 2.5 ms straight after the frame, with no trigger. The decoder was changed to match the 32 address bits at any bit offset and let the CRC vouch for the frame.

**Confirmed:** with that, five of six poll windows contained a valid reply. The lamp had been answering all along.

| Poll sent | Reply |
|---|---|
| `FD 00` | `FB FE` (twice) |
| `FE 00` | `FC 64` (twice) |
| `FF 00` | `FA F8` (once; the other attempt was not decoded) |

**Hypothesis, supported:** the poll bytes `FD`, `FE`, `FF` ask for brightness, colour temperature and flags, and the replies start `FB`, `FC`, `FA`. The values match: `FE` was the maximum brightness, `64` the warmest colour, and earlier replies had matched values the dial had been set to.

The scope run (reading signal strength right after the poll) showed energy in the first millisecond. **Unknown** whether that was the lamp or leakage from my own transmission; the window decode is what actually proved the replies.

## 9. Decoding the flags word

The state script set the lamp to each state in turn and read the three words back, while the user confirmed each state by eye.

| State | Flags byte | Binary |
|---|---|---|
| off (last selection both) | `78` | 0111 1000 |
| off (last selection front) | `68` | 0110 1000 |
| front only | `E8` | 1110 1000 |
| back only | `F0` | 1111 0000 |
| both | `F8` | 1111 1000 |

**Confirmed:** bit 7 is power, bit 3 is the front light and bit 4 is the back light. The lamp keeps its light selection while off. Changing brightness did not change the flags. The Auto frames produced no reply in either step, so the auto bit is **Unknown**.

## 10. Making commands reliable

Three versions were tried:

1. Each command sent as three copies back to back, no check. Front, back and both light commands often needed a second tap.
2. The same three copies, then a read of the lamp's state about 0.35 seconds later, and a resend (up to three tries) if the lamp did not show the change. This worked, and is the current setting.
3. One copy per command with up to two tries. This produced many failures.

**Hypothesis:** the lamp misses a fair share of first frames, so repeats and a read-back matter. The cause of the misses is **Unknown**. The settings are `tx_copies` and `verify_tries` in `bench.toml`.

## 11. Still unknown

- Which of `E1 01` and `E1 02` (the two frames the controller sent for Auto brightness) turns Auto on, and where Auto shows in the lamp's replies.
- The controller's Favourite button sent three frames (`C4 FE`, `D0 00`, `C8 E0`). `D0` and `C8` are not decoded, and the app does not use them.
- `C1`, `C6`, `C7` and `82` frames: effects were seen but not understood, or not seen.
- Two single frames from the controller, `16 BF` and `45 4C`, are unexplained. **Hypothesis:** bit 7 of the first byte is a power-on flag (`C3` on versus `43` off, `C5` versus `45`).
- Why the lamp drops frames, and the exact timing of its reply.
