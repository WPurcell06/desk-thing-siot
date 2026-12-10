# Desk Hub case v2

Car Thing layout with an R1-style camera eye (revision 7: new camera drum centred on the stack, rigid stack frame, keys that can't fall out). The front is one black face: the Touch Display 2 cover glass, and the case body itself over the control block (unibody, no separate face plate), flush with the glass with a 0.2 mm seam that follows the glass's rounded corners. The rounded camera corner rolls straight out of that face with no step. A 58 mm flat dial (Car Thing puck) covers the right end and overlaps the screen edge; the app UI should keep a ~7 mm right margin. The radar is behind the face in the middle. The camera drum forms the rounded bottom corner, with its lens behind a pill-shaped eye window, like the Rabbit Eye. Four symbol keys sit on the bottom edge, and the body is charcoal. It hangs under the monitor on 3M Dual Lock.

- **Fusion** (project SIOT): `Desk Hub Case v2` holds the printable parts, built by `build_case_v2.py` (Fusion API, run through the Fusion MCP). `Desk Hub Assembly v2` holds those parts plus your real Pi 3B+, Touch Display 2, XIAO Sense, OPT4048, SC09 and Cam Circle models. Your original casing document is untouched.
- **Blender** (`blender/`): `build_scene.py` builds `desk_hub_v2.blend` from the Fusion exports and `harness.py`. That includes every wire, the hardware, the Dual Lock and a monitor/desk for context. It also checks wire clearance and renders `blender/renders/`. Open the `.blend` to keep working on the scene.

![on the desk](blender/renders/desk_charcoal.png)
![studio](blender/renders/studio_charcoal.png)

## Printable parts (STEP + STL here; Bambu A1)

| Part | Qty | Material | Print |
|---|---|---|---|
| `Case_Body` | 1 | PETG | front rim on the bed (open back up). Tree supports, build plate only, for the rounded camera-end corner (it rises almost flat off the bed). 186.7 x 91.6 x 42.4 mm, about 83 cm3 (v1 was 118). The display goes in from the front, the glass rests on the rim, and 4 screws go from the back through moulded tabs into the display's threaded bosses |
| `Camera_Drum` | 1 | PETG, dark | stood on its axle end (the curved eye surface prints as a vertical wall), no supports. Replaces the Cam Circle: Ø36.3 x 25 mm, centred on the XIAO stack so the ribbon runs straight. Open above a slab like the Cam Circle, so both FPC locks on the joining board can be opened and closed. The board sits in a 0.6 mm recess (tape or hot glue). The lens block drops into a seat on the axis and stops against a 0.8 mm front lip. Ø5.6 bearing hole for the end-wall stub axle, horn pilots Ø1.5 at 20 mm. **Privacy mode turns the camera UP, into the case** (servo turns the drum 90° so the lens faces the inside of the case): the drum's solid bottom then rolls round to the front, so from every outside angle you see only a plain black curve. Never turn it down: the open top (board and ribbons) would roll into view and the lens would still see the desk |
| `Back_Plate` | 1 | PETG | outside face down. Carries the stack keeper post |
| `Camera_Drum_Lid` | 1 | PLA, black | stood on its end like the drum. Completes the drum above the board plane so the joining board and connectors can't be seen from any angle. Snaps on with 4 hooks (no screws); pull straight up to reach the FPC locks. Holds the lens block down. One slot for the extension ribbon, at ~50° (hidden at rest and in privacy mode) |
| `Servo_Bracket` | 1 | PETG | flange down |
| `Key_Square`, `Key_Circle`, `Key_Cross`, `Key_Triangle` | 1 each | **TPU 95A** | face down. Fit the B3F through the key hole first, then squeeze the key in from outside: the 14.6 x 10.6 stepped flange folds through the 12.4 x 7.2 hole and can't pull back out |
| `Dial_Knob` | 1 | PETG or PLA (charcoal) | front face down; 58 x 7 mm smooth Car Thing puck over the right end (overlaps the screen edge ~7 mm), rear pocket hides the nut, blind D-bore. **Trim the encoder shaft by 5.7 mm** (hacksaw) so it ends 11.6 mm from the bushing shoulder |

## Hardware (owned unless noted)

M2.5 self-tapping screws: 8 for the back plate (6 mm), 4 machine screws M2.5 x 6 through the case tabs into the display's threaded bosses, 4 for the OPT4048 (6 mm), and 2 for the servo bracket flange (6 mm). Two M2 screws (5 mm) go through the servo ears. You also need the PEC11R-4215F encoder (the 24-detent one; the 4015 has no clicks) with its nut, 4 B3F-1000 switches, Adafruit 1954/1957 jumpers, the STEMMA QT cable, a 470 uF capacitor and two 1 k resistors for the servo line, and two 25 mm Dual Lock strips.

**Cables you may not own:**
- **USB-C to USB-A, right-angle at the USB-C end.** A straight plug does not fit above the XIAO.
- **Right-angle micro-USB for the Pi power.** It comes up through the top slot. This is the only cable into the hub.
- **An old USB-A cable to cut down** for the servo's 5 V (straight plug, overmould no wider than 12 mm and no thicker than 6 mm).

## Wiring (Pi physical header pins)

| Device | Pins | How it connects |
|---|---|---|
| OPT4048 | 1 3V3, 3 SDA, 5 SCL, 9 GND | STEMMA QT JST-SH to 4 Dupont sockets |
| Servo SC09 | 8 TX and 10 RX (1 k each, joined), 14 GND | splice near the servo with the USB 5 V lead and the 470 uF capacitor |
| CC2500 | 17 3V3, 19 MOSI, 20 GND, 21 MISO, 23 SCLK, 24 CE0 | Dupont, about 25 mm, from the board in the back-plate pocket |
| Encoder (proposed) | 29 A, 31 B, 30 C/GND, 33 and 34 switch | encoder behind the front wall, turned so its pin rows clear the drum; soldered + heat-shrink at the encoder (pins are only 3.7 mm long), Dupont at the Pi |
| Keys (proposed) | 36, 37, 38, 40, GND 39 | soldered on the B3F pins above the pocket roof |
| XIAO | Pi upper-right USB-A | USB data |
| Pi power | micro-USB | rides in the 5.4 mm Dual Lock gap between the strips, out behind the monitor |
| Servo 5 V | Pi lower-back USB-A port | cut-down USB-A cable, red + black only, to the splice by the servo. One external cable (the Pi's) powers everything; use a 2.5 A supply. The Pi's USB ports share about 1.2 A with the XIAO, so if the XIAO ever drops out when the camera moves, the servo is tripping the limiter |

The encoder and key pins are a proposal. Nothing in the code uses them yet.

## Verified (and how)

- **Fusion interference** (assembly): no case part intersects the XIAO, OPT4048, servo, drum or display parts.
- **Blender mesh overlap** (`check_parts.py`): the only contacts are the intended ones (plate on rim, bracket on pads, OPT4048 on its posts, encoder in its recess, joining board in its recess). There is no contact with the Pi.
- **Stack holder:** the radar board sits in four rigid corner guides (0.2 mm clearance) behind the 1.2 mm skin, and the back-plate keeper post stops it backing out. There are no flexing parts.
- **Servo:** moved 9.9 mm toward the drum. Its lead now leaves 11 mm clear of the Pi's USB block.
- **Blender wire clearance** (`clearance_report.json`): all 29 wires and the camera FFC clear every solid part. The worst cases rest against an edge (0.0 to 0.3 mm).

## Not verified, check on the real parts before printing

1. **Radar stack depth.** The keeper post on the back plate stops 0.35 mm behind the Sense microSD shell, assuming radar front to microSD back is about 22 mm. Measure it (TK6 in the test kit).
2. **Radar board size.** The corner frame assumes 18 x 22 mm, centred on the XIAO.
3. **Camera ribbon length** from the Sense connector to the joining board in the drum: about 38 mm in the model, plus slack for the drum turning 90° up into the case (privacy mode).
4. **Joining board size.** The drum recess is sized from the Cam Circle pocket (22 x 21 mm board).
5. **Dual Lock gap.** It is 5.4 mm for SJ3550 and 5.8 mm for SJ3560 (check your pack). The Pi power cord needs to fit in it.
6. **Display boss threads** (M2.5, confirmed in the display model at y -49.4 / 54.3, z +-25.5), and the B3F height (4.3 mm) in the 5.8 mm pocket.
7. **Print the test kit** (`test-kit/`, see `test-kit/CHECKLIST.md`) before the full case.

## Regenerate

- **Fusion:** run `build_case_v2.py` in a design document. Through the MCP: `exec` the file, then `build(True, True)` with the case document active.
- **Blender:** `/Applications/Blender.app/Contents/MacOS/Blender -b -P blender/build_scene.py -- --variant charcoal|bone --samples 96 --views desk,studio,front,bottom,inside,camera_end`
