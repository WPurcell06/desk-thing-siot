# Case CAD assessment and plan (v1 -> v2)

Status: v0.1 written 2026-11-10. The user said "I'll let you cook", so v2 is being built in parallel with this plan. Items marked **ASSUMED** or **ASK** are not verified and need your input before printing.

## Revision 7 (latest): drum, stack and keys fixed

The user pointed out three problems. The radar/XIAO stack had nothing real holding it in. The camera ribbon was 8.5 mm off the drum's centre. And the drum was still the original Cam Circle, which had never had a design pass. They also asked how the keys stay in.

- **New `Camera_Drum`** (replaces the Cam Circle). It is 25 mm long and centred on the stack at y -96.4, so the ribbon drops straight from the Sense FPC connector, wraps over the back of the drum and enters it with no sideways offset. The OV2640 lens block sits on the axis in a square seat in the front flat. The joining board slides into a 22.6 x 4.4 mm bay from the back. The drum turns on a Ø5 stub axle in the end wall and on the servo horn (same two Ø1.5 pilots, 20 mm apart). To fit it, the case is 3.3 mm longer (Y0 -112.5), and the servo and bracket moved 9.9 mm toward the drum. That also leaves the servo lead 11 mm clear of the Pi's USB block, which closes an open check.
- **Stack holder:** the snap fingers are gone. They left about 0.9 mm of play and were 25 mm-long 1.2 mm cantilevers. Now the radar board sits in four rigid L-shaped corner guides (0.2 mm clearance) behind the 1.2 mm skin. A keeper post on the back plate stops 0.35 mm behind the Sense microSD shell, so the stack is trapped once the plate is on.
- **Keys:** the old flange was only 0.3 mm bigger than the hole. The flange is now 14.6 x 10.6 x 1.2 with a stepped lead-in. The TPU key squeezes in from outside after the B3F is placed, and can't pull back out. The pocket is 15.2 x 11.2, and the four pockets share one block.
- **Assembly:** the Cam Circle and the Sense board's stock camera are hidden. Fusion interference shows no pairs. Blender shows only the intended contacts, and the ribbon clears the drum by 0.31 mm.
- **Servo power:** the servo now takes 5 V from the Pi's lower-back USB-A port, through a cut-down USB-A cable. The separate 5 V cord and the 8 x 8 slot in the top are gone, so one cable powers the whole hub. The plug passes the servo with 0.5 mm to spare and ends 1.7 mm before the bracket. The upper-front port doesn't work: its plug would land on the servo.
- **Display clamp bars removed.** The Touch Display 2's rear bosses are threaded M2.5 (at y -49.4 / 54.3, z +-25.5). The case now has moulded tabs with clearance holes, so 4 screws go from the back straight into the display and pull the glass onto the rim. That's two fewer parts.
- **Drum opened up (user: the FPC locks need to be reachable).** Like the Cam Circle, the drum is now open above a slab. The joining board lies in a 0.6 mm recess with both connectors exposed. The lens block drops into its seat from above and stops on a 0.8 mm front lip. The drum prints stood on its axle end, with no supports.
- **Test kit:** `cad/case-v2/test-kit/` holds 8 coupons (STEP + STL) plus the drum, bracket, face plate and a key, with `CHECKLIST.md`.

## Revision 6: closer to Car Thing, R1-style eye

Compared with Car Thing (black glass front about 124 x 64 x 20 mm, screen left, big dial top right, back button under it, 4 presets on the top edge):
- **Matched:** one black front (printed black face plate flush with the display glass, 0.3 mm seam); the dial moved to the TOP RIGHT (30 mm); a charcoal body behind a black face.
- **Camera:** the camera is a dark drum in the corner, with its lens behind a pill-shaped eye window cut through the face, like the R1's Rabbit Eye. This also fixes a real problem: before, the face and front wall hid the top half of the lens when it faced forward.
- **XIAO stack:** spun again (USB-C up with a right-angle plug, which fits under the top wall). The camera FFC connector is now at the bottom, right next to the drum, so the ribbon is short and wraps the drum to its back slot.
- **Not matched, on purpose:** the presets stay on the BOTTOM edge because the top face is the Dual Lock mount. The depth stays 42 mm (Car Thing is about 20) because the Pi 3B sits on the display. There is no separate back button, because the radar fills the space under the dial; one of the four keys can act as Back.

## Revision 5: Car Thing layout, camera facing out, charcoal

- **Dial:** a 32 mm printed dial on the FRONT of the control block, in the middle. The radar is above it and the camera drum below. The encoder sits behind the front wall, located by two ribs, with its pin rows turned to clear the drum.
- **Camera:** the drum is rotated 180 degrees about its own axis in the assembly, so the camera seat and lens face the user. The horn holes are symmetric, so the servo interface is unchanged, and the ribbon now enters the drum's back, as you described.
- **XIAO stack:** raised 10 mm and turned back to USB-C down. A right-angle USB-C plug goes to the Pi's upper-right port. The camera FFC leaves the top connector and folds down flat behind the stack to the drum.
- **Renders:** charcoal finish (bone alternative), a studio sweep, and an in-context desk scene (27 inch monitor, stand, ScreenBar, keyboard).

## Revision 4 (built and rendered)

- **Camera end:** the drum axis is raised 2.5 mm, so the drum is the rounded front-bottom corner of the camera end block (R18.3, concentric with the drum). The servo and its bracket move up with it, and the XIAO USB cable uses the Pi's upper-right USB port.
- **Stack:** spun 180 degrees, as you suggested. The camera FFC leaves the bottom connector, lies flat and folds once into the drum's back. The USB-C points up with a right-angle plug. The stack depth comes back to your v1 numbers (XIAO at x 10.7, radar on 8.5 mm headers in front).
- **Dial:** a PEC11R-4215F on the camera-end face (crown style), in a 1 mm anti-rotation recess, with a printed knob. The K85M's flat does not match the shaft.
- **Keys:** four TPU keys (square, circle, cross, triangle) on the bottom edge, 2 mm proud. The B3F pins go up through the pocket roof.
- **Cables:** both power cords leave through the top and ride in the Dual Lock gap, so nothing hangs below the device. There is no top groove.
- **Checks and output:** every wire is modelled in Blender with real connector sizes and checked for clearance. The parts are checked for overlap in Blender and for interference in Fusion. See `cad/case-v2/README.md`.
- **Datasheet numbers:** `cad/case-v2/hardware-dimensions.md` (Bourns, Cliff, Omron, JST, Waveshare, Raspberry Pi drawings).

## Revision 3: NO bezel, minimal, controls moved

- **No front bezel**: the display's cover glass is the whole front face. The case sits behind it with a 0.2 mm gap, no ring, no window. The camera end is a separate block at the left with a flat front.
- **Nothing added to the length**: same 183.4 mm as v1, 77.7 cm3 of plastic (v1 118).
- **Dial** on the front of the camera end (below the radar). **Four buttons** face down on the bottom edge (6.2 mm cap through the floor, switch above it).
- Files: `cad/case-v2/` (see its README). Verified by Fusion interference in the assembly document, not on real hardware.

## 0. Revision 2: corrections from the user (supersede anything below that conflicts)

1. **Pi stays on the display** (fixed to its back, cannot be rotated relative to it). The separate Pi tray in section 4 is dropped. The display is held by its own mounting, the case only has to locate it and clamp it from the back.
2. **Mount is 3M Dual Lock reclosable fastener**, not adhesive pads. It is thick when engaged (about 5.5 to 6 mm, check the pack), so the case will sit that far below the monitor. Mount faces are 25 mm wide strip pockets; the gap becomes a cable channel.
3. **Radar + ESP + Sense board stack**: user's own toolless slide-in holder (end-A top, radar facing the user) is kept and refined, not replaced.
4. **Camera**: OV3660 on a ribbon to a **joining board inside the circular drum**; the camera is mounted on the circle, the circle pivots on the SC09 to look down and forward. The drum's two servo-horn holes (1.5 mm, 20 mm apart, shaft at x 14.3, z -30) are the truth. The CAD model of the horn/mount is wrong, so I do not use it.
5. **CC2500 radio can go anywhere.** **Sensors**: I pick positions (OPT4048 is the sensor on that board; radar antenna is the module face).
6. **Dial and buttons** left to me: one large dial with push (the encoder), plus two or three buttons beside it. Final choice once I know the buttons' size.
7. **USB clearance**: a USB cable from a Pi USB port to the XIAO needs a keep-out volume in the case.
8. Screws: user has a selection (sizes to be listed).

### Consequence: Pi power port
With the Pi fixed to the display, its micro-USB power, HDMI and audio point at the **top** (+Z, the Dual Lock face) in the current model, and a straight micro-USB plug is about 25 mm long, so it would hit the monitor. Options, in order of preference:
- **A. Rotate display and Pi together by 180 degrees** (software rotation, which the app already handles). Power ports then point down, USB ports face the other end, so the camera/servo end moves to the +Y end so the USB cable to the XIAO stays short. Costs a software rotation setting and mirrored end layout.
- B. Feed 5 V through GPIO pins 2/4 with thick wire from a bottom entry (bypasses the polyfuse, which also helps the under-voltage). No protection on that path.
- C. Right-angle micro-USB plug and a groove in the top face between the Dual Lock strips.
**ASK**: looking at the screen in landscape, which edge are the Pi's USB sockets, power socket and SD card on in your real build? The model may not match it.

**Decision (user, revision 2b): power comes in from the top or behind to hide the cable. No rotation.** Design: a port slot in the top wall above the Pi's micro-USB (y 29..37, x about 11.5..15.5), a cable groove across the top face between the Dual Lock strips running to the rear (+X) edge, so the cable drops behind the monitor. Geometry limit: inside the case there is about 13.4 mm from the micro-USB socket opening (z 29.3) to the top wall's inner face (z 42.7), plus the 3.0 mm wall, plus the Dual Lock gap of about 5.5 to 6 mm. A plug whose moulded body is about 16 mm or shorter stays inside the case and the cable bends into the groove. A longer straight plug will not fit, so a right-angle or short-body micro-USB plug is needed. **ASK**: measure your power plug's moulded body length (socket face to where the cable leaves), or say if you have a right-angle one.

## 0c. Camera mechanism (confirmed by the user, with a screenshot of the drum)

- The drum is a thin hollow tube, 36.3 mm outside diameter, 28 mm long, axis along Y through x = 14.3, z = -30. A flat shelf across the inside carries the joining board and the two servo-horn holes plus the shaft hole.
- The OV3660 sits in a **square seat cut into the outside of the tube** and looks radially outward. A ribbon runs from the camera to the joining board, then **through the hollow drum and out the end opposite the servo** (the open end at y about -102), then up to the XIAO Sense at the stack.
- The servo turns the drum about the Y axis. Sweep: user says 90 or 180 degrees, undecided. The software already uses 200 to 800 servo counts (about 176 degrees), presets desk 300, user 500, parked 100.
- Case consequences (built in v2):
  - A quadrant notch at the end-A front/bottom corner, plus the 42.9 mm bore as in v1, so the lens has a clear view through 90 degrees (forward to down). The v1 bore alone leaves a corner of wall in the way at 45 degrees.
  - The remaining 90 degrees of a 180 degree sweep rotates the lens up into the case: a **privacy park position** (lens faces the case interior) for free.
  - A free gap between the drum's open end and the case end wall (2.2 mm in v1, kept) for the ribbon to leave and turn up toward the stack. Keep-out: no bosses or posts there.
  - Ribbon needs slack for the twist (about plus or minus 90 degrees over a free length of 30 mm or more).
- **Open**: ribbon length and width, exact camera seat angle relative to the shelf (affects the park position), and SC09 ear hole spacing (the servo document was not readable while Cam Circle was active).

## 0a. Parts on the Digi-Key invoice (order 19 Oct 2026, from `Downloads/Digi-Key Invoice.pdf`)

| Part | Qty | Used for in the case |
|---|---|---|
| Raspberry Pi SC0022 (3B+, 1.2 GHz, 1 GB) | 1 | on the display |
| Raspberry Pi Touch Display 2, 5" (SC1975) | 1 | front window |
| XIAO ESP32S3 Sense | 1 | stack holder (end A) |
| Seeed 24 GHz mmWave for XIAO | 1 | stack, antenna out |
| Adafruit OPT4048 (6335) + STEMMA QT cable 150 mm | 1 | light sensor, bottom window |
| DFRobot SER0059 2.3 kg serial bus servo | 1 | tilts the circle |
| Bourns PEC11R-4015F-S0024 | 2 | dial(s). Datasheet check pending (user will verify) |
| Bourns PEC11R-4215F-S0024 | 2 | dial(s) |
| CLIFF K85M knob, 6 mm D shaft | 2 | dial caps |
| Tactile switch B3F-1000 (6 x 6 mm) | 10 | buttons |
| 470 uF 16 V caps | 2 | servo supply |
| Breadboard terminal strip, jumper wires | few | wiring |
| 5 A USB-C cord, 2 m | 1 | not for the Pi 3B+ (micro-USB); leave a USB-C route if used for the XIAO |

Not on the invoice: Dual Lock, CC2500, screws, 3D printer material. Shaft length (about 15 mm), bushing thread and body size of the encoders are **unverified** (distributor pages only); the case uses parametric hole sizes (6.2 mm shaft clearance, 7.2 mm bushing, 11.5 mm wide flat pocket) and the user will check the Bourns datasheet.

## 0b. Option tables (decide, or leave to me)

**Controls on the front, right-hand end (adds about 32 mm to the case):**

| Option | What | Parts used | GPIO needed | Verdict |
|---|---|---|---|---|
| C1 | One large dial with push (K85M knob) | 1 encoder, 1 knob | 3 | Clean, Car Thing feel, least wiring |
| **C2 (my pick)** | One large dial plus a row of 4 buttons in the strip under the display | 1 encoder, 1 knob, 4 tact | 7 | Most Car-Thing-like (dial + preset buttons), all parts already owned |
| C3 | Two dials (volume and scroll) plus 2 buttons | 2 encoders, 2 knobs, 2 tact | 8 | Busier, wider end, only worth it if the app needs two axes |
| C4 | Dial only, no extra length (on the end wall) | 1 encoder, 1 knob | 3 | Keeps v1 length, awkward to reach |

**Power cable to hide it (user wants it from the top or behind; plug length unknown, so I leave room):**

| Option | How | Fits plug body | Hidden? | Verdict |
|---|---|---|---|---|
| P1 (default) | Top-wall slot over the Pi micro-USB, groove under the Dual Lock to the rear edge | up to about 16 mm | yes | Built in, with a deeper pocket as spare room |
| P2 | Same slot, right-angle micro-USB plug | any | yes | Best if you own one |
| P3 | 5 V in on GPIO pins 2/4 from a rear slot | n/a | yes | Bypasses the micro-USB fuse (may help under-voltage), no protection |
| P4 | Panel-mount micro-USB extension on the back plate | any | yes | Easiest unplugging, needs the part |

**Mount (3M Dual Lock, engaged about 5.5 to 6 mm, check pack):**

| Option | Layout | Verdict |
|---|---|---|
| M1 (default) | 2 strips 25 mm wide, 60 mm long, at y = -55 and y = +35 on the top face, groove between | Balanced, cable groove fits between |
| M2 | 3 strips | If the unit feels heavy or the monitor underside is uneven |
| M3 | One long strip front to back | Not recommended: flexes, blocks cable groove |

## 1. How this was done (honest scope)

- The Fusion MCP (Autodesk's own connector, `fusion_mcp_execute` runs Fusion Python API scripts) was connected, so the **actual open design** was inspected, not just the `CASE.stl` in Downloads. Everything under "Measured" below was read from the live model with read-only scripts.
- I did not click through the Fusion GUI. v2 is generated by a Fusion API script (`cad/case-v2/build_case_v2.py`) that adds new components to the open document. Existing v1 components are not edited. Nothing is saved to the cloud; close without saving or undo to remove v2.
- What is verified here: bounding boxes, interference against the real part models in the document, wall thickness by construction, exported STEP/STL. What is **not** verified: fit on the physical parts (no printer, no calipers), print success, 3M adhesion, camera/radar/optical performance. See section 9.

## 2. Measured facts about v1 (live Fusion model)

Document: `RP-009152-DD-2-raspberry-pi-touch-display-2-step-5inch`, project SIOT. Units mm. Frame: display faces -X, long axis Y, height Z.

| Item | Measured |
|---|---|
| Case (Component12) | 183.4 (Y) x 91.5 (Z) x 45.7 (X), walls 5.0 mm, outer corner r5, 118 cm3 of plastic (`CASE.stl`) |
| Back (+X) | Fully open. No back plate, no bosses for one |
| Display | 5" Touch Display 2 module. Glass body 124.7 x 73.0 x 9.7, rear mounting bosses at y = -49.4 / 54.3, z = +-25.5 (hole 2.5 mm). Held by four L tabs from the top and bottom walls |
| Pi 3B+ | PCB x 11.0..12.6, y -41.5..43.5, z +-28. **No mounting at all**: no posts, no screws. Holes (2.75 mm) are at y = -18 / 40, z = +-24.5 |
| Pi ports | USB/Ethernet face -Y; **micro-USB power, HDMI and audio face +Z (the top)**; SD slot faces +Y |
| OPT4048 | Board 25.4 x 17.8, 4 holes 20.4 x 12.7 on plate at x = 33.5, **sensor faces +X into the open back** |
| XIAO + Sense | y -81.8..-64, z -15.4..9, **camera module faces +X (the back)**, radar side faces -X. Not inside the camera drum yet |
| Camera drum (Cam Circle) | 36.3 dia x 28 long, axis Y at x = 14.3, z = -30, two horn screw holes at x = 4.3 and 24.3. Pocket 34 x 22 x 11.2. Sticks out 2.5 mm below the case |
| Servo SC09 | 12.1 x 28.7 x 32.5 including ears and horn, shaft axis along Y at the drum centre. Ear screw hole spacing not in the model |
| Not modelled | CC2500 radio, 24 GHz radar board (it stacks on the XIAO, 18 x 22 mm per Seeed), power connectors, every cable |
| Vent | One 66 x 18 mm slot in the top wall over the Pi |

### Findings

| # | Problem | Severity |
|---|---|---|
| 1 | No back plate, no service access design | High (requested) |
| 2 | Pi unsupported; relies on being wedged | High |
| 3 | The top face is the only sensible 3M face (case hangs under the monitor) but it carries the only vent slot, and the power/HDMI cables exit through it into the monitor | High |
| 4 | Camera faces the back plate, radar the front; the XIAO is not in the drum, so the camera cannot be aimed by the servo | High |
| 5 | OPT4048 faces the open back: sees the room behind the monitor, not the desk or lamp light; no window, no baffle | High |
| 6 | 5 mm walls are heavy and shrink the interior; the front lip is 0.7 mm so the display is not retained by anything solid | Medium |
| 7 | No radio, no radar placement, no cable routing, no strain relief, no servo supply entry | Medium |
| 8 | Pi has run hot and under-voltage: no intake, one exhaust slot on the mounting face | Medium |
| 9 | No design for the 3M pads at all | High (requested) |

## 3. Placement options and decision

| Option | Idea | For | Against |
|---|---|---|---|
| **A. Under the bottom bezel (chosen)** | Top face of the case is stuck under the monitor chin; screen faces you, hanging like a soundbar | Simplest, no arm, camera at the bottom looks at you and the desk, the lamp is above the monitor so the radio has clear air | Needs ~94 mm clear gap monitor underside to desk and a flat underside at least ~35 mm deep. The case weighs ~0.5 kg on tape |
| B. On top of the monitor | Case sits or hangs over the top edge | Best camera and radar view | Hides behind the lamp, blocks the ScreenBar, touch screen too high, fights the lamp |
| C. Behind the monitor on an arm | Arm from the stand neck | Clean front | Screen unseen and touch unusable, the point of the demo is a visible screen |

Decision: **A**. The 3M faces are on the top of the case; it is built so all cables leave through the **bottom** and nothing touches the monitor except the pads.

## 4. v2 architecture

Frame unchanged so the existing part models drop straight in: front = -X, top = +Z (3M face), bottom = -Z.

- **Case body**: 3.0 mm walls (v1: 5.0), front ring 1.7 mm with a 112 x 64 mm window (**ASSUMED** active area about 110 x 62), open back at x = 38.4.
- **Back plate**: 2.4 mm, 1.8 mm tongue into the body, screwed on by 7 M2.5 screws into full-depth wall bosses. Carries the main exhaust vents and the CC2500 radio posts.
- **Pi and display tray** (separate flat print): clamps the display by its own four rear bosses (4 x M2.5x6) and carries the Pi on four 3 mm posts. The Pi is rotated **180 degrees in the board plane** so micro-USB, HDMI and audio face the bottom. Check the DSI ribbon reaches (section 9).
- **XIAO stack** in the left end with the radar facing the front through a 1.2 mm skin pocket. Camera module relocation and drum: see Q2.
- **OPT4048** on four posts at the bottom wall, sensor facing **down** through a 5 mm baffled window, away from the screen.
- **Servo cradle** to the SC09 body, two ear screws (M2).

Screw standard: **M2.5 self-tapping** everywhere (Pi kit screws), pilot 2.1 mm in PETG/PLA, clearance 2.7 mm. Servo ears M2.

## 5. 3M mounting faces

Two recessed pad pockets (0.6 mm deep, +1 mm margin) on the top face, flat zone x -0.9..33.4 (34 mm wide), y -104..69. Default **ASSUMED** pad 30 x 60 mm, two pads at y = -55 and y = 35. **ASK Q1**: exact product and size and I resize. Surface flatness: print the top face on the bed side or sand flat; monitor underside geometry decides everything (Q5).

## 6. Print orientation and tolerances

- Case body: front face on the bed, open back up. No supports for walls, columns or the window. Small horizontal holes (cables, vents) bridge fine.
- Back plate: outside face on the bed. Tray: flat on the bed, posts up. Cradle parts flat.
- Material PETG (heat, Pi). PLA acceptable on a cool desk.
- Tolerances: part-to-part clearance 0.3 mm, screw pilot 2.1 (M2.5) / 1.7 (M2), clearance holes 2.7 / 2.2, tongue clearance 0.3, display pocket clearance 0.4.

### 6a. Printer and materials (user: Bambu A1, PETG, PLA, TPU)

- A1 bed is 256 x 256 x 256 mm. Case is 183.4 x 91.5 x ~46 (about 215 long if the dial end is added), so it prints in one piece, front face down.
- **PETG**: case body, back plate, tray (heat from the Pi, some flex for snap and screw bosses). **PLA**: dial cap and cosmetic parts if you want a sharper finish; not for anything hot. **TPU (95A)**: dial grip ring, cable grommets and the foot bumpers if needed. No TPU for structure.
- Design rules for the A1: 0.4 nozzle, wall 3.0 = about 7 perimeters of 0.42 line (use 4 perimeters plus 15% gyroid infill), no overhang steeper than 45 degrees without a printed 45 degree chamfer, bridges under 20 mm, minimum feature 0.8 mm, no unsupported horizontal holes over 6 mm (teardrop or print vertical), screw bosses at least 2 perimeters thick.
- Pi tray and brackets print flat, no supports. Back plate prints outside face down, vents are slots 1.6 mm wide. Case body prints front face down with a 0.2 mm first layer; add a brim in the slicer only if it warps.

## 6b. Dial (rotary encoder, Spotify Car Thing style)

You suggested adding one of the encoders you bought as a dial. The PEC11R-4215F-S0024 (Bourns, 11 mm, push switch) is in your Fusion project. Plan:

- Dial on the **front face at the right-hand end**, mirror of the camera/radar end, by adding a 32 mm dial end to the case (parameter `DIAL_END`, set to 0 to get the v1 length). The encoder mounts in a printed boss behind the front ring with its nut on the inside, shaft through a 7.2 mm hole.
- Dial cap: printed PLA cap with a TPU grip ring and a press fit onto the knurled/flatted shaft. Push to select, turn to scroll, as on a Car Thing.
- Wiring is **not decided in the repo yet**: A, B, switch and ground need three free GPIOs on the Pi header. I will propose pins in the hardware doc, not change code.
- Software (Spotify controls) is out of scope here; this is only the mechanical provision. Tell me if you want the app side planned too.

## 7. Ventilation, radar, camera and light

- Thermal: intake slots in the bottom wall below the Pi, exhaust grille in the back plate at the top and over the SoC, no vents on the 3M face. Pi stays on posts, 12 mm of air behind it.
- Radar: antenna faces the front, behind a 1.2 mm printed skin, no metal within 15 mm in the cone, nothing in front of it. Seeed says it works inside a plastic shell; keep the skin thin and uniform.
- Camera: front window 29 x 14.8 as in v1 (drum sweep). Light sensor window bottom, 5 mm with a 3 mm baffle so monitor glow at grazing angles is cut. Verify with `tests/lamp_light_analysis.py`.

## 8. Assumed dimensions (everything not measured)

Window 112 x 64 (active area); pad size 30 x 60; radar skin 1.2; XIAO+radar stack footprint 21.0 x 18.0 and 14 thick; SC09 ear hole spacing 27.8 (SG90-like, **ASK Q3**); CC2500 breakout 30 x 18 x 5 with unknown holes (clamp, not screws, **ASK Q4**); OPT4048 holes 2.5 mm (measured from the model); screw lengths M2.5x6/x8/x10 on hand (**ASK Q6**).

## 9. Questions for you

1. Which 3M product and size (name on the pack)?
2. The XIAO Sense camera faces one way and the radar the other. Do you want (a) camera module detached on its FPC into the tilt drum, radar fixed at the front (my default), or (b) camera and radar both fixed at the front and the drum dropped?
3. SC09 ear hole spacing and diameter (measure or the drawing on Waveshare's wiki)?
4. CC2500 breakout size and mounting hole positions (measure)?
5. How much clear height is there under your monitor, and how deep and flat is the underside of the bottom bezel? Any slope?
6. Which screws do you own (M2/M2.5/M3, lengths) and do you own heat-set inserts?

## 10. Check against the real hardware before printing

1. Print the tray alone first (30 min): it must drop on the four display bosses and the Pi must seat on the posts with all holes lining up. Measure the display boss thread (M2.5?).
2. DSI ribbon length versus the new Pi position.
3. Window size against the real active area.
4. XIAO stack height with radar and Sense installed and the FPC reach to the drum.
5. SC09 ear holes and horn height; drum clearance to the bottom slot.
6. Pi micro-USB plug through the bottom port (plug body width/height).
7. 3M pad size against the pockets; monitor underside flatness.
8. Light sensor window against a lamp and the screen at full white.
9. Weight on the tape: weigh the finished unit.

## 11. Deliverables

`cad/case-v2/`: `build_case_v2.py` (Fusion API script), `case_body.step/stl`, `back_plate.step/stl`, `pi_display_tray.step/stl`, plus a short README. v1 is untouched.
