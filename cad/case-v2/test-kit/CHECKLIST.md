# Test-print kit (Desk Hub case v2)

Print these before the full case. Every coupon except TK7 and TK8 is cut straight from the real case geometry, so a fit that works here will work in the case. If something is off, change the parameter in `build_case_v2.py` (`PRM`), rebuild, and re-run `test_kit.py`.

Settings: Bambu A1, 0.2 mm layers, Plate 1 was PETG; everything after it is PLA (the final case will be PLA, so test what you'll print). Plate 5 re-tests TK1, TK5, TK6 and the screw posts (TK7) in PLA, since PLA is more brittle. 0.2 mm layers, 3 walls, 15 % gyroid. The key is printed in TPU 95A. No supports, except Plate 2: tree supports from the build plate only, for TK2's rounded corner (already set in the 3MF). Sliced plates are in `print/sliced/`. Regenerate with `make_print_files.sh`.

| # | File | Print | About |
|---|---|---|---|
| TK1 | `TK1_Front_slice` | front face down | 7.7 cm3, ~1 h |
| TK2 | `TK2_Camera_end` | front face down | 26 cm3, ~3 h (only after TK1 passes) |
| — | `Camera_Drum` | on its axle end | 16 cm3 (the real part) |
| — | `Servo_Bracket` | flange down | 1.5 cm3 (the real part) |
| — | `Face_Plate` | face down, black | 2.7 cm3 (the real part) |
| TK3 + membrane | `TK3_Key_strip` + `Key_Membrane_F45/65/85` (TPU) | strip front face down; membranes flat back down | 33 + 16 min |
| TK4 | `TK4_Display_tab` | top face down | ~10 min |
| TK5 | `TK5_Dial_hub` | front face down | ~15 min |
| TK6 | `TK6_Keeper_post` | plate face down | ~10 min |
| TK7 + TK8 | `TK7_Screw_and_fit_coupon`, `TK8_Screw_lid` | flat | ~40 min |

## What to check

**TK1 front slice (radar frame, dial, face plate)**
- [ ] The radar board drops into the four corner guides with no force and no rattle. Parameter: `rw, rl` in `make_case` (0.2 mm clearance per side).
- [ ] The radar's front face sits flat on the 1.2 mm skin (`SKIN`). Shine a torch through it: it should be even, with no pinholes.
- [ ] The XIAO and Sense sit on the radar headers without touching the guides.
- [ ] The encoder's M7 bushing goes through the dial hole (`ENC_HOLE` 7.3) and the body sits between the two ribs without turning. The nut tightens with the face plate in place.
- [ ] The face plate's 4 pins press into their holes (pins Ø1.9, holes Ø2.1). If loose, use the Ø2.0 hole on TK7. If tight, use Ø2.2.

**TK2 camera end, with the drum, servo and bracket**
- [ ] The drum goes onto the stub axle (Ø5.0 into a Ø5.4 hole) and turns freely. Parameter: `AXLE_R`.
- [ ] The servo horn screws into the drum's two Ø1.5 pilots at 20 mm. The servo spline presses into the horn, and the bracket screws to the pads.
- [ ] Sweep the drum through its full range by hand (or with the servo). It must not rub the corner. The gap between the drum and its bore is 3.3 mm (`DRUM_BORE_R`).
- [ ] The OV2640 lens block drops into the 8.3 mm seat from above and stops against the 0.8 mm front lip, with the lens centred in the aperture (`CAM_BLOCK`, `CAM_LIP`). Add a drop of glue to keep it there.
- [ ] The joining board sits in its 22.4 × 21.4 × 0.6 mm recess (`BOARD`). With the drum in the case and the back plate off, you can open and close both FPC locks with a fingernail or tweezers.
- [ ] The camera ribbon reaches the board's front connector, and the extension ribbon runs from the back connector up to the Sense with no twist.
- [ ] With the camera facing the user, the lens is centred in the eye window. With the drum turned down, nothing in the case blocks the view.
- [ ] Measure the radar + header + XIAO + Sense stack. It should be about 22 mm from the radar front to the microSD shell. The keeper post (TK6) assumes this.

**TK3 key strip (PETG, Plate 4) + 3 flat TPU membranes (Plate 4b)**
The membrane is flat on the back and presses straight onto the switch plungers (no nubs, no pegs). It snaps in: its back half is wider on both long sides and clips under a lip in the recess. Symbols are raised 0.5 mm.
- [ ] Put the four B3F switches into their pockets from the outside, plunger facing out, pins up through the roof holes. The pockets differ: the plunger sits 0.0 mm (square), 0.1 (circle), 0.2 (cross) or 0.3 mm (triangle) behind the membrane.
- [ ] Snap each membrane in (bend it slightly, push one long edge under the lip, then the other). `F45`, `F65`, `F85` = snap edge 0.45 / 0.65 / 0.85 mm. Pick the one that goes in by hand and stays in when you pull at an end. Set `MEMB_FLANGE`.
- [ ] With a membrane in, press each symbol. Pick the position that clicks cleanly and is not pressed at rest. Set `SW_GAP` (all four keys use it in the case).
- [ ] The symbols are easy to find by touch.

**TK4 display tab**
- [ ] Hold the tab against the display's top-left rear boss with the glass on the rim. The M2.5 x 6 screw should go through the tab's Ø2.7 hole (`CLEAR`) and into the boss, pulling the glass flat onto the rim with no gap.

**TK5 dial hub**
- [ ] Trim the encoder shaft by 5.7 mm. The D-bore should press on firmly (bore 6.15, flat 4.6), and the nut and bushing fit in the rear pocket (13.5 Ø, 2.6 deep). Parameter: `KNOB`.

**TK6 keeper post**
- [ ] Stand the stack in TK1 and hold TK6 at the back-plate position. The post should stop about 0.35 mm behind the microSD shell. If your stack is deeper, shorten the post (`19.6` in `make_back_plate`). If it is shallower, glue a 1 mm foam pad on the post.

**TK7 screw and fit coupon, TK8 lid**
- [ ] M2.5 self-tapping posts at Ø2.0, 2.1 and 2.2: pick the one that bites without cracking, and set `PILOT`.
- [ ] M2 posts at Ø1.5, 1.6 and 1.7 (servo ears): set `PILOT_M2`.
- [ ] M2.5 clearance holes at Ø2.6, 2.7 and 2.8 in the 2.4 mm lid, with countersinks: set `CLEAR`, and check the screw head sits flush.
- [ ] Press a 25 mm Dual Lock strip into the 26 × 20 × 0.6 pocket. It should sit flush or just proud.
- [ ] Face-plate pin holes at Ø2.0, 2.1 and 2.2: pick the press fit.
