"""Desk Hub case v2: Fusion 360 API script (run inside Fusion; see README.md).

Creates a NEW design document with four printable parts placed in assembly coordinates:
  Case_Body, Back_Plate, Servo_Bracket
and exports STEP + STL for each into OUT_DIR.  It does not touch any other open document.

Frame (same as the v1 model so the existing part models drop straight in), millimetres:
  X: front (display) = -X, back = +X.  Y: long axis, camera end = -Y, dial end = +Y.  Z: top = +Z (3M Dual Lock face).
Geometry is built as temporary B-Rep solids (boxes, cylinders, booleans) and added as base features.

Every number marked ASSUMED is not measured; see docs/case-cad-plan.md.
"""
import adsk.core, adsk.fusion, os, json

app = adsk.core.Application.get()
tbm = adsk.fusion.TemporaryBRepManager.get()
P = adsk.core.Point3D.create
V = adsk.core.Vector3D.create
UNION = adsk.fusion.BooleanTypes.UnionBooleanType
DIFF = adsk.fusion.BooleanTypes.DifferenceBooleanType

OUT_DIR = '/Users/wpurcell/dev/bench/cad/case-v2'

# ---------------------------------------------------------------- parameters (mm)
PRM = dict(
    X_F=-4.0,        # front rim / front plane of the body. Display glass back face is at -4.2 (0.2 mm gap); NO front bezel
    FRONT_T=1.7,     # front wall thickness in the camera/radar end only
    Y_D=-69.3,       # display glass left edge (measured); the front is open to the glass to the right of this
    X_B=38.4,        # back rim of the body
    X_P=40.8,        # outer face of the back plate (2.4 mm plate)
    Y0=-112.5,       # camera end outer face (v1 was -109.2; +3.3 so the drum can sit on the stack centreline)
    ZH=45.8,         # half height = display cover glass half height (measured 45.8)
    R=5.0, RI=2.0,   # outer / inner corner radius (edges parallel to X)
    W=3.0,           # wall
    CAM_DX=-0.9,     # unibody: the front is now flush with the glass (x -4.9), so the drum + corner moved 0.9 forward to stay tangent to it
    DRUM_X=13.4, DRUM_Z=-27.5, DRUM_BORE_R=21.44, DRUM_R=18.14, CORNER_R=18.3,   # drum axis raised 2.5 mm: the drum IS the rounded front-bottom corner of the camera end (R1-style eye)
    DRUM_Y0=-109.5, DRUM_Y1=-82.8,          # bore / corner-notch range (drum part is y -108.9..-83.9, 25 long, centred on the stack at -96.4)
    DRUM_LEN=25.0, DRUM_C=-96.4, AXLE_R=2.5, AXLE_L=3.0,   # camera drum: centred on the XIAO stack; a 5 mm pin on its end turns in a groove in the end wall (drop-in from the back)
    CAM_BLOCK=8.3, CAM_DEPTH=5.9, CAM_LIP=0.8, BOARD=(22.4, 21.4), BOARD_Z=-24.0, BOARD_X0=7.1,   # OV2640 lens block 8 x 8 x 5.8 (+0.3) behind a 0.8 mm front lip; joining board 22 x 21 (+0.4) in an open recess, top face of the slab at z -24.0
    DISPLAY_BOSS_Z=25.5,   # Touch Display 2 rear threaded M2.5 bosses at (RAIL_Y, +-25.5), tops at x RAIL_TOP
    SERVO_DY=-9.9,   # servo + bracket moved toward the camera end with the drum (also clears the Pi USB block by 11 mm)
    HORN_R=17.0, HORN_L=3.5,   # servo horn sweeps past the drum's end face (arm tips r ~16.3): circular groove inside the corner skin + floor
    STACK_DEPTH=20.21, KEEP_GAP=0.35,   # radar front face to the top of the microSD shell, from TK1 + stack + TK6 stacked = 45.52 mm (bare stack read 19.14; assumed 22 at first)
    STACK_Y=-96.4, STACK_Z=4.25,   # +1 from the original 3.25 (was +2): drum clearance ~2.8 mm below; with the top-wall pocket this leaves ~6.5 mm above a 22 mm USB-C plug allowance for the cable bend
    STACK_W=19.0, STACK_L=23.0, STACK_T=23.0,  # radar (front, on 8.5 mm headers) + XIAO + Sense: XIAO at x 10.7 as in the user's v1 holder
    SKIN=1.2,        # radar skin thickness in front of the stack
    DUAL_X0=3.25, DUAL_X1=29.25, DUAL_DEPTH=1.6,     # 25 mm Dual Lock strips, 26 mm pockets (0.6 left the strip proud in TK7)
    DUAL_Y=((-88.0, -45.0), (43.0, 70.0)),   # long strip starts at y -88 (was -108): the top wall over the USB-C plug keeps its full 3 mm so it can take the cable-bend pocket
    PORT=(8.5, 21.5, 27.0, 39.0), GROOVE_Y=(28.0, 38.0), GROOVE_DEPTH=2.0,   # Pi micro-USB slot (top)
    OPT_X=22.0, OPT_Y=50.0,                          # OPT4048 board centre; holes 20.4 x 12.7 (measured)
    ENC_Y=-78.0, ENC_Z=13.0, ENC_HOLE=7.3, ENC_BODY=(12.5, 13.4, 6.5),
    ENC_SETBACK=6.0, ENC_NUT_D=14.0, ENC_TUBE_T=1.7,   # encoder on an internal shelf 6 mm back so the UNCUT shaft ends inside the 7 mm dial; 14 mm opening in the front wall to tighten the nut (face plate covers it)   # Bourns PEC11R-4215F (datasheet). FRONT dial at the TOP RIGHT (Car Thing layout): dial, radar below it, camera eye in the corner
    EYE_WIN=dict(y0=-105.4, y1=-87.4, z_top=-18.5, r=4.5),   # R1-style pill window above the lens so the camera sees straight ahead
    FACE_T=0.9,                                        # black face plate over the control block, flush with the display glass (x -4.9)
    BTN_Y=(-30.0, -13.5, 3.0, 19.5), BTN_X=12.3,      # 16.5 mm pitch (was 15): 5.1 mm gaps between keys      # 4 rectangular keys on the BOTTOM edge (square, circle, cross, triangle), pressed upward onto B3F switches
    BTN_POCKET=(15.2, 11.2),   # sets the key block length only (switch pockets are SW_BODY square now)
    # TPU membrane (sliding keys rubbed and did not spring back): one flat strip in a recess on the bottom face, flush. Under each
    # symbol a nub goes through the wall onto the B3F plunger; the strip flexes up into a relief over each nub. 4 pegs press into blind holes.
    MEMB_T=1.0, MEMB_RECESS=1.15, MEMB_LIP=0.45, MEMB_W=12.6, MEMB_END=10.25, MEMB_RELIEF=(11.0, 0.6), MEMB_FLANGE=0.65, MEMB_GROOVE=0.9, MEMB_SYM=(1.0, 0.5),
    SW_GAP=0.15, SW_BODY=(8.0, 6.4), SW_H=4.3, SW_ROOF=1.2,   # pocket x (legs stick out on the x sides, 6.5 apart) x y   # flat membrane straight on the switches: B3F hangs from a roof, plunger SW_GAP above the
    # membrane's back. Snap lip: the membrane's back half is MEMB_FLANGE wider on both long sides and snaps into a groove under the
    # recess lip. Symbols raised MEMB_SYM (width, height) on the face, printed face up. SW_GAP may be a list of 4 (test coupon).
    RAIL_Y=(-49.4, 54.3), RAIL_TOP=5.5,              # display rear boss positions (measured)
    BOSS_Z=40.0,
    COLS_TOP=(-106.0, -40.0, 20.0, 68.5),
    COLS_BOT=(-42.0, 30.5, 68.5),       # y 30.5: clear of the key pads and of the OPT4048 STEMMA plug
    PILOT=2.1, CLEAR=2.4, PILOT_M2=2.1, DISPLAY_CLEAR=3.0, CSK_R=2.0,   # one screw size: the user's M2 machine screws. TK7 test: M2 holds well in the 2.0-2.2 posts (holes print ~0.2 small), too tight in 1.5-1.7
    SERVO_EARS=((13.4, -7.55), (13.4, -36.05)),     # (x, z)       # servo raised 2.5 mm with the drum      # Waveshare SC09 drawing: one 2.0 hole per ear, 28.5 centres (the CAD model showed 4 holes; the user says it is wrong)
    KNOB=dict(d=58.0, l=7.0, gap=0.5, bore=6.3, flat=4.7, ribs=0, chamfer=1.2, pocket_d=13.5, pocket_depth=0.0, skin=0.7),   # thin Car Thing puck; UNCUT shaft (encoder set back 6 mm, tip at x -11.3); no rear pocket now the nut is recessed in the case   # Car Thing puck: big, smooth, flat   # printed Car Thing style dial (K85M flat is 5.0 vs shaft 4.5)
)
X_F, X_B, X_P = PRM['X_F'], PRM['X_B'], PRM['X_P']
X_R = X_F
Y0 = PRM['Y0']; Y1 = 74.2
ZH, R, RI, W = PRM['ZH'], PRM['R'], PRM['RI'], PRM['W']


# ---------------------------------------------------------------- solid helpers (mm in, cm to the API)
def pt(x, y, z):
    return P(x / 10.0, y / 10.0, z / 10.0)


def box(x0, x1, y0, y1, z0, z1):
    obb = adsk.core.OrientedBoundingBox3D.create(
        pt((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2), V(1, 0, 0), V(0, 1, 0),
        (x1 - x0) / 10.0, (y1 - y0) / 10.0, (z1 - z0) / 10.0)
    return tbm.createBox(obb)


def _ends(ax, a, b, s0, s1):
    if ax == 'x':
        return pt(s0, a, b), pt(s1, a, b)      # a = y, b = z
    if ax == 'y':
        return pt(a, s0, b), pt(a, s1, b)      # a = x, b = z
    return pt(a, b, s0), pt(a, b, s1)          # ax == 'z': a = x, b = y


def cyl(ax, a, b, r, s0, s1):
    p0, p1 = _ends(ax, a, b, s0, s1)
    return tbm.createCylinderOrCone(p0, r / 10.0, p1, r / 10.0)


def cone(ax, a, b, r0, r1, s0, s1):
    p0, p1 = _ends(ax, a, b, s0, s1)
    return tbm.createCylinderOrCone(p0, r0 / 10.0, p1, r1 / 10.0)


def U(a, b):
    tbm.booleanOperation(a, b, UNION)
    return a


def D(a, b):
    tbm.booleanOperation(a, b, DIFF)
    return a


def rrect_x(x0, x1, y0, y1, z0, z1, r):
    """Rounded-rectangle prism extruded along X."""
    b = box(x0, x1, y0 + r, y1 - r, z0, z1)
    U(b, box(x0, x1, y0, y1, z0 + r, z1 - r))
    for yy, zz in ((y0 + r, z0 + r), (y0 + r, z1 - r), (y1 - r, z0 + r), (y1 - r, z1 - r)):
        U(b, cyl('x', yy, zz, r, x0, x1))
    return b


def columns():
    out = []
    for y in PRM['COLS_TOP']:
        out.append((y, PRM['BOSS_Z']))
    for y in PRM['COLS_BOT']:
        out.append((y, -PRM['BOSS_Z']))
    return out


def clamp_holes():
    return [(yc, s * PRM['BOSS_Z'] - s * 0.25) for yc in PRM['RAIL_Y'] for s in (1, -1)]


# ---------------------------------------------------------------- parts
def eye_window(x0, x1):
    """Pill-shaped opening above the drum axis (rounded top corners), for the lens when it faces the user."""
    w = PRM['EYE_WIN']
    zb = PRM['DRUM_Z'] - 1.0
    b = box(x0, x1, w['y0'], w['y1'], zb, w['z_top'] - w['r'])
    U(b, box(x0, x1, w['y0'] + w['r'], w['y1'] - w['r'], zb, w['z_top']))
    for yy in (w['y0'] + w['r'], w['y1'] - w['r']):
        U(b, cyl('x', yy, w['z_top'] - w['r'], w['r'], x0, x1))
    return b


def make_case():
    p = PRM
    b = rrect_x(X_F, X_B, Y0, Y1, -ZH, ZH, R)
    # cavity; front wall only in the camera/radar/controls end (y < Y_D). Elsewhere the display glass is the front: NO bezel.
    D(b, rrect_x(X_F + p['FRONT_T'], X_B + 2, Y0 + W, Y1 - W, -(ZH - W), ZH - W, RI))
    D(b, box(X_F - 1, X_F + p['FRONT_T'] + 0.2, p['Y_D'], Y1 - W, -(ZH - W), ZH - W))

    # ---- internal features (unions)
    for (y, z) in columns():                                   # back-plate screw columns, full depth
        U(b, cyl('x', y, z, 2.9, X_F, X_B))
    for yc in p['RAIL_Y']:                                     # display rails (4) + screw tabs straight onto the display's threaded bosses
        for s in (1, -1):
            lo, hi = sorted((s * 36.8, s * (ZH - W + 0.3)))
            U(b, box(X_F, p['RAIL_TOP'], yc - 4, yc + 4, lo, hi))
            lo, hi = sorted((s * (p['DISPLAY_BOSS_Z'] - 4.0), s * (ZH - W + 0.3)))
            U(b, box(p['RAIL_TOP'], p['RAIL_TOP'] + 2.4, yc - 4, yc + 4, lo, hi))
    sy, sz = p['STACK_Y'], p['STACK_Z']                        # stack holder: rigid frame, no flexing parts
    # The radar board (18 x 22, front of the stack) drops into four L-shaped corner guides in the skin recess (0.2 mm all round),
    # which fix it in Y and Z. The XIAO and Sense ride on its headers. The back plate carries a keeper post that stops 0.35 mm
    # behind the Sense microSD shell, so once the plate is screwed on the stack cannot move or fall out.
    for dx in (-6.35, 6.35):                                   # OPT4048 posts (board 20.4 x 12.7 holes)
        for dy in (-10.2, 10.2):
            U(b, cyl('z', p['OPT_X'] + dx, p['OPT_Y'] + dy, 2.5, -ZH + 0.5, -38.2))
    ky0, ky1 = p['BTN_Y'][0] - p['BTN_POCKET'][0] / 2 - 1.0, p['BTN_Y'][-1] + p['BTN_POCKET'][0] / 2 + 1.0
    U(b, box(X_F, 5.8, ky0, ky1, -ZH + W - 0.3, -36.8))        # key block: low part under the display edge + taller part behind it (one piece)
    U(b, box(5.8, p['BTN_X'] + 6.5, ky0, ky1, -ZH + W - 0.3, -35.8))
    bw, bh, bd = p['ENC_BODY']
    es = p['ENC_SETBACK']
    U(b, cyl('x', p['ENC_Y'], p['ENC_Z'], p['ENC_NUT_D'] / 2 + p['ENC_TUBE_T'], X_F, X_F + es + p['FRONT_T']))   # tube from the front wall back to the encoder shelf
    for sgn in (-1, 1):                                        # two ribs on the front wall above/below the encoder body: stop it rotating
        za, zb = sorted((p['ENC_Z'] + sgn * (bh / 2 + 0.3), p['ENC_Z'] + sgn * (bh / 2 + 1.5)))
        U(b, box(X_F + es + p['FRONT_T'] - 0.2, X_F + es + p['FRONT_T'] + bd - 1.0, p['ENC_Y'] - bw / 2, p['ENC_Y'] + bw / 2, za, zb))
    for xx in (12.0 + PRM['CAM_DX'], 20.0 + PRM['CAM_DX']):                                    # servo bracket pads
        U(b, cyl('z', xx, -55.0 + p['SERVO_DY'], 2.4, -ZH + 0.5, -40.2))

    zt = ZH - W                                                # cable clips on the top wall: open U, channel along X (prints with no overhangs)
    for (yc, w, dep) in ((p['STACK_Y'], 4.6, 4.2), (p['ENC_Y'], 5.6, 3.6)):   # USB-C cable (push in), encoder bundle (5 wires)
        for xc in (19.0, 27.0):
            for sgn in (-1, 1):
                U(b, box(xc - 2.5, xc + 2.5, *sorted((yc + sgn * w / 2, yc + sgn * (w / 2 + 1.5))), zt - dep - 1.0, zt + 0.01))   # finger
                U(b, box(xc - 2.5, xc + 2.5, *sorted((yc + sgn * (w / 2 - 0.6), yc + sgn * w / 2)), zt - dep - 1.0, zt - dep))   # snap lip
    for yc in (-34.0, -24.0):                                  # floor loops for the servo signal wires (clear of the full-depth screw post at y -42), hole along Y
        loop = box(28.0, 34.0, yc - 2.5, yc + 2.5, -ZH + W - 0.01, -36.0)
        D(loop, cyl('y', 31.0, -39.6, 2.3, yc - 3, yc + 3))
        D(loop, cyl('y', 31.0, -39.6, 2.3, yc - 3, yc + 3))
        import math as _m
        ch = adsk.core.OrientedBoundingBox3D.create(pt(28.0, yc, -36.0), V(_m.sqrt(0.5), 0, _m.sqrt(0.5)), V(0, 1, 0), 0.6, 0.8, 0.6)
        D(loop, tbm.createBox(ch))                             # 45 deg chamfer on the -X top edge (prints without support)
        U(b, loop)
    U(b, face_layer())                                         # unibody: the black face over the control block is part of the body now
    yg, rg, zg = p['Y_D'] + 0.1, 3.0, 45.7                     # display glass edge (y -69.2), corner radius 3, half height 45.7
    for sgn in (1, -1):                                        # fill the notches around the glass's rounded corners (0.2 mm seam all round)
        ear = box(X_F - p['FACE_T'], X_F, p['Y_D'] - 0.1, yg + rg, *sorted((sgn * (zg - rg), sgn * ZH)))   # (was 'sz': it overwrote the stack height -> guides built at z -1)
        D(ear, cyl('x', yg + rg, sgn * (zg - rg), rg + 0.2, X_F - 2, X_F + 1))
        U(b, ear)
    sp = box(X_F, p['DRUM_X'], p['Y_D'], p['Y_D'] + 1.5, -ZH + W - 0.1, p['DRUM_Z'])   # close the rounded corner's end at the glass (no dark gap)
    D(sp, cyl('y', p['DRUM_X'], p['DRUM_Z'], p['CORNER_R'] - W, p['Y_D'] - 1, p['Y_D'] + 2))   # solid to the skin's inner radius: bonds to the skin's whole end face (was a hairline joint -> printed crack)
    U(b, sp)

    # ---- cuts
    D(b, cyl('y', p['DRUM_X'], p['DRUM_Z'], p['DRUM_BORE_R'], p['DRUM_Y0'], p['DRUM_Y1']))        # drum bore
    D(b, box(X_F - 1, p['DRUM_X'], p['DRUM_Y0'], p['DRUM_Y1'], -ZH - 1, p['DRUM_Z']))            # drum zone: the drum itself is the corner
    corner = box(X_F - 1, p['DRUM_X'], Y0 - 1, p['Y_D'], -ZH - 1, p['DRUM_Z'])                  # whole camera end block: R18.3 corner about the drum axis
    D(corner, cyl('y', p['DRUM_X'], p['DRUM_Z'], p['CORNER_R'], Y0 - 2, p['Y_D'] + 1))
    D(b, corner)
    skin = cyl('y', p['DRUM_X'], p['DRUM_Z'], p['CORNER_R'], p['DRUM_Y1'], p['Y_D'])                       # rounded corner wall between the drum and the display
    D(skin, cyl('y', p['DRUM_X'], p['DRUM_Z'], p['CORNER_R'] - W, p['DRUM_Y1'] - 1, p['Y_D'] + 1))
    D(skin, box(p['DRUM_X'], 60, p['DRUM_Y1'] - 1, p['Y_D'] + 1, -60, 60))
    D(skin, box(-60, 60, p['DRUM_Y1'] - 1, p['Y_D'] + 1, p['DRUM_Z'], 60))
    U(b, skin)
    D(b, cyl('y', p['DRUM_X'], p['DRUM_Z'], p['HORN_R'], p['DRUM_Y1'] - 0.1, p['DRUM_Y1'] + p['HORN_L']))   # horn clearance groove (white horn hit the skin)
    D(b, box(X_F + p['SKIN'], X_F + p['FRONT_T'] + 0.1, sy - 10.5, sy + 10.5, sz - 12.5, sz + 12.5))  # thin radar skin (1.2 mm left)
    D(b, box(X_F + 0.6, X_F + p['SKIN'] + 0.01, sy - 7.4, sy + 7.4, sz - 9.0, sz + 9.0))   # radar window: 1.5 mm total in front of the antenna (0.9 face + 0.6), board still rests on a 1.5 mm ledge
    D(b, box(6.0, 16.5, sy - 3.6, sy + 3.6, ZH - W - 0.01, ZH - 1.2))                  # USB-C cable-bend pocket in the top wall (1.2 mm skin left)
    D(b, eye_window(X_F - 1, X_F + p['FRONT_T'] + 0.5))                                            # R1-style eye window
    rw, rl = 17.8 / 2 + 0.15, 21.0 / 2 + 0.15                 # half sizes of the radar opening: board measured 17.8 x 21.0 (not 18 x 22); +0.15 per side, holes print ~0.1 small per side
    xg0, xg1 = X_F + p['SKIN'], X_F + p['SKIN'] + 2.6          # guides from the skin to 1 mm past the radar PCB back
    for dy in (-1, 1):
        for dz in (-1, 1):
            cy, cz = sy + dy * rw, sz + dz * rl
            U(b, box(xg0, xg1, *sorted((cy, cy + dy * 1.2)), *sorted((cz + dz * 1.2, cz - dz * 2.5))))   # leg along Z
            U(b, box(xg0, xg1, *sorted((cy + dy * 1.2, cy - dy * 2.5)), *sorted((cz, cz + dz * 1.2))))   # leg along Y
    for (y0, y1) in p['DUAL_Y']:                               # Dual Lock pockets (top face)
        D(b, box(p['DUAL_X0'], p['DUAL_X1'], y0, y1, ZH - p['DUAL_DEPTH'], ZH + 1))
    px0, px1, py0, py1 = p['PORT']
    D(b, box(px0, px1, py0, py1, ZH - W - 1, ZH + 1))          # Pi power plug slot
    # no groove: the power cable rides in the 5.4 mm Dual Lock gap between the strips (cleaner top face)
    # no servo supply slot: the servo takes 5 V from the Pi's lower-back USB-A port inside the case
    for xc in (22.0, 26.0, 30.0, 34.0):                        # intake slots under the Pi (clear of the key pockets)
        D(b, box(xc - 1.2, xc + 1.2, -20, 20, -ZH - 1, -ZH + W + 1))
    D(b, cyl('z', p['OPT_X'], p['OPT_Y'], 2.5, -ZH - 1, -ZH + W + 0.5))   # OPT4048 light window (down)
    D(b, cone('z', p['OPT_X'], p['OPT_Y'], 5.0, 2.5, -ZH - 0.01, -ZH + 1.5))
    D(b, cyl('x', p['ENC_Y'], p['ENC_Z'], p['ENC_NUT_D'] / 2, X_F - 1, X_F + p['ENC_SETBACK']))   # nut opening: reach in to tighten the nut on the shelf
    D(b, cyl('x', p['ENC_Y'], p['ENC_Z'], p['ENC_HOLE'] / 2, X_F + p['ENC_SETBACK'] - 0.1, X_F + p['ENC_SETBACK'] + p['FRONT_T'] + 0.2))   # bushing hole through the shelf
    T = p['MEMB_T']
    zf = -ZH + T                                                                 # recess floor = membrane back
    gaps = p['SW_GAP'] if isinstance(p['SW_GAP'], (list, tuple)) else [p['SW_GAP']] * 4
    hx, hy = p['SW_BODY'][0] / 2, p['SW_BODY'][1] / 2
    for yc, g_ in zip(p['BTN_Y'], gaps):
        zr = zf + g_ + p['SW_H']                                                 # roof: B3F body hangs from it, plunger g_ above the membrane
        D(b, cyl('z', p['BTN_X'], yc, p['MEMB_RELIEF'][0] / 2, zf - 0.01, -ZH + p['MEMB_RECESS'] + p['MEMB_RELIEF'][1]))   # relief: membrane flexes up into it
        D(b, box(p['BTN_X'] - hx, p['BTN_X'] + hx, yc - hy, yc + hy, zf - 0.01, zr))                  # switch pocket, open to the membrane; wide enough for the legs
        D(b, box(p['BTN_X'] - 5.0, p['BTN_X'] + 5.0, yc - 5.0, yc + 5.0, zr + p['SW_ROOF'], -35.0))  # open above the roof: pins come out for wiring
        for ddx in (-3.25, 3.25):                                                # B3F pin holes (6.5 x 4.5 grid) through the roof
            for ddy in (-2.25, 2.25):
                D(b, cyl('z', p['BTN_X'] + ddx, yc + ddy, 0.65, zr - 0.1, zr + p['SW_ROOF'] + 0.1))
    mx0, mx1, my0, my1 = memb_outline(0.2)
    zrc = -ZH + p['MEMB_RECESS']                                                 # recess floor: 0.15 deeper than the membrane (TPU prints fat; v1 at 1.0 bowed)
    D(b, box(mx0, mx1, my0, my1, -ZH - 1, zrc))                                  # membrane recess
    D(b, box(mx0 - p['MEMB_GROOVE'], mx1 + p['MEMB_GROOVE'], my0, my1, -ZH + p['MEMB_LIP'], zrc))   # snap groove under the 0.45 lip: 0.7 tall for the 0.5 edge
    import math
    gr, gd = p['AXLE_R'] + 0.25, 1.9                            # drum pin groove in the end wall (blind, 1.1 mm of wall left outside)
    ya, yb = Y0 + W - gd, Y0 + W + 0.1
    D(b, cyl('y', p['DRUM_X'], p['DRUM_Z'], gr, ya, yb))                                     # the seat: the drum's pin turns here
    L = (X_B + 1 - p['DRUM_X']) * math.sqrt(2)                   # runs diagonally up and back (+X +Z) to the open back: the drum unit drops in this way
    c45 = math.sqrt(0.5)
    obb = adsk.core.OrientedBoundingBox3D.create(pt(p['DRUM_X'] + L / 2 * c45, (ya + yb) / 2, p['DRUM_Z'] + L / 2 * c45), V(c45, 0, c45), V(0, 1, 0),
                                                 L / 10.0, (yb - ya) / 10.0, 2 * gr / 10.0)
    D(b, tbm.createBox(obb))
    for (y, z) in columns():                                   # pilot holes for the back-plate screws
        D(b, cyl('x', y, z, p['PILOT'] / 2, X_B - 10, X_B + 1))
    for yc in p['RAIL_Y']:                                     # clearance holes in the display tabs: M2.5 x 6 from the back into the display bosses
        for s in (1, -1):
            D(b, cyl('x', yc, s * p['DISPLAY_BOSS_Z'], p['DISPLAY_CLEAR'] / 2, p['RAIL_TOP'] - 0.1, p['RAIL_TOP'] + 2.5))
    for dx in (-6.35, 6.35):
        for dy in (-10.2, 10.2):
            D(b, cyl('z', p['OPT_X'] + dx, p['OPT_Y'] + dy, p['PILOT'] / 2, -42.2, -38.0))
    for xx in (12.0 + PRM['CAM_DX'], 20.0 + PRM['CAM_DX']):
        D(b, cyl('z', xx, -55.0 + p['SERVO_DY'], p['CLEAR'] / 2, -ZH - 1, -40.0))         # servo bracket screws go in from UNDER the case (the servo covers the foot)
        D(b, cyl('z', xx, -55.0 + p['SERVO_DY'], 2.1, -ZH - 0.1, -ZH + 1.5))               # counterbore: M2 x 8 pan head sits flush with the bottom face
    return b


def make_back_plate():
    p = PRM
    b = rrect_x(X_B, X_P, Y0, Y1, -ZH, ZH, R)
    for (y, z) in columns():
        D(b, cyl('x', y, z, p['CLEAR'] / 2, X_B - 1, X_P + 1))
        D(b, cone('x', y, z, p['CLEAR'] / 2, p['CSK_R'], X_P - (p['CSK_R'] - p['CLEAR'] / 2), X_P + 0.01))   # 90 deg countersink for the M2 head
    for z in (-8.0, -2.0, 4.0, 10.0, 16.0, 22.0, 28.0, 34.0):          # exhaust vents over the SoC and upper half
        D(b, box(X_B - 1, X_P + 1, -28, 28, z - 1.0, z + 1.0))
    # CC2500 breakout (mcauser/CC2500-Breakout): T shape. Base 20.32 wide x 9.43 long with the 1x8 right-angle header on its +Y edge,
    # narrow part 12.0 wide with the CC2500 module (12.5 x 18) whose antenna overhangs 6.45 past the board. 26.8 long overall.
    cy, cz = -30.0, -24.0
    yh = cy + 26.8 / 2                                          # header edge (+Y): pins point +Y out of the open end
    def tee(g):
        t = box(X_B - 3.0, X_B + 0.01, yh - 9.43 - g, yh + 0.01, cz - 10.16 - g, cz + 10.16 + g)                  # base
        U(t, box(X_B - 3.0, X_B + 0.01, yh - 26.8 - g, yh - 9.0, cz - 6.25 - g, cz + 6.25 + g))                   # narrow part + module overhang
        return t
    rim = tee(0.4 + 1.2)
    D(rim, tee(0.4))
    D(rim, box(X_B - 4.0, X_B + 1.0, yh - 0.5, yh + 3.0, cz - 13.0, cz + 13.0))     # open header end
    U(b, rim)
    for dz in (-14.6, 14.6):
        D(b, box(X_B - 1, X_P + 1, cy - 6, cy + 6, cz + dz - 0.8, cz + dz + 0.8))
    # stack keeper: post that stops 0.35 mm behind the Sense microSD shell (x 19.25), so the radar/XIAO stack cannot back out of its frame
    xk = X_F + PRM['SKIN'] + PRM['STACK_DEPTH'] + PRM['KEEP_GAP']    # keeper post tip: radar front on the skin + measured stack depth + gap
    zk = PRM['STACK_Z'] + 6.05                                        # microSD centre height (moves with the stack)
    U(b, box(xk, X_B + 0.01, -99.2, -95.2, zk - 2.0, zk + 2.0))
    U(b, box(19.6 + 4.0, X_B + 0.01, -100.2, -94.2, zk - 3.0, zk + 3.0))   # thicker root
    return b


def bar2(y0, x0, y1, x1, w, z0, z1):
    """Thin stroke between two points in the XY plane (given as y, x), height z0..z1."""
    import math
    dy, dx = y1 - y0, x1 - x0
    L = math.hypot(dy, dx)
    ux, uy = dx / L, dy / L                                   # length direction in (x, y)
    obb = adsk.core.OrientedBoundingBox3D.create(
        pt((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2), V(ux, uy, 0), V(-uy, ux, 0),
        (L + w * 0.9) / 10.0, w / 10.0, (z1 - z0) / 10.0)
    return tbm.createBox(obb)


def tri(b, c, pts, w, z0, z1):
    for (p0, p1) in ((pts[0], pts[1]), (pts[1], pts[2]), (pts[2], pts[0])):
        U(b, bar2(c[0] + p0[0], c[1] + p0[1], c[0] + p1[0], c[1] + p1[1], w, z0, z1))


def memb_outline(grow=0.0):
    p = PRM
    return (p['BTN_X'] - p['MEMB_W'] / 2 - grow, p['BTN_X'] + p['MEMB_W'] / 2 + grow,
            p['BTN_Y'][0] - p['MEMB_END'] - grow, p['BTN_Y'][-1] + p['MEMB_END'] + grow)


def make_button_caps():
    """One flat TPU membrane over the four switches (square, circle, cross, triangle). Back is flat and rests on the switch plungers;
    the back half is MEMB_FLANGE wider on both long sides and snaps under the recess lip. Raised symbols on the face. Printed face up."""
    p = PRM
    x0, T, F = p['BTN_X'], p['MEMB_T'], p['MEMB_FLANGE']
    mx0, mx1, my0, my1 = memb_outline()
    b = box(mx0, mx1, my0, my1, -ZH, -ZH + T / 2)                       # face half: fits the lip opening
    U(b, box(mx0 - F, mx1 + F, my0, my1, -ZH + T / 2, -ZH + T))         # back half: snaps into the groove
    w, sh = p['MEMB_SYM']
    z0, z1 = -ZH - sh, -ZH + 0.01                                       # raised symbols
    r = 2.5
    for name, y0 in zip(('Square', 'Circle', 'Cross', 'Triangle'), p['BTN_Y']):
        c = (y0, x0)
        if name == 'Square':
            pts = [(-r, -r), (-r, r), (r, r), (r, -r)]
            for i in range(4):
                a_, b_ = pts[i], pts[(i + 1) % 4]
                U(b, bar2(c[0] + a_[0], c[1] + a_[1], c[0] + b_[0], c[1] + b_[1], w, z0, z1))
        elif name == 'Circle':
            ring = cyl('z', x0, y0, r + 0.3, z0, z1)
            D(ring, cyl('z', x0, y0, r + 0.3 - w, z0 - 0.1, z1 + 0.1))
            U(b, ring)
        elif name == 'Cross':
            U(b, bar2(c[0] - r, c[1] - r, c[0] + r, c[1] + r, w, z0, z1))
            U(b, bar2(c[0] - r, c[1] + r, c[0] + r, c[1] - r, w, z0, z1))
        else:
            tri(b, c, [(-r - 0.3, -r), (-r - 0.3, r), (r + 0.5, 0.0)], w, z0, z1)
    return [('Key_Membrane', b)]


def make_knob():
    """Printed Car Thing style dial for the PEC11R 6 mm D shaft (flat 4.5): 58 mm smooth puck over the right end, overlapping the screen edge,
    1 mm front chamfer, marker dot. Axis along -X. Encoder shoulder sits on the front wall's inner face; bushing 5.0 -> tip 3.3 mm proud."""
    import math
    p, k = PRM, PRM['KNOB']
    y0, z0 = p['ENC_Y'], p['ENC_Z']
    x_back = (X_F - p['FACE_T']) - k['gap']                         # 0.5 mm off the face plate; rear pocket hides the nut and bushing tip
    x_front = x_back - k['l']
    r = k['d'] / 2
    b = cyl('x', y0, z0, r, x_front + k['chamfer'], x_back)
    U(b, cone('x', y0, z0, r - k['chamfer'], r, x_front, x_front + k['chamfer']))
    for i in range(k['ribs']):                                      # fine knurl on the rim
        a = 2 * math.pi * i / k['ribs']
        c = pt((x_front + k['chamfer'] + x_back) / 2, y0 + r * math.cos(a), z0 + r * math.sin(a))
        obb = adsk.core.OrientedBoundingBox3D.create(c, V(1, 0, 0), V(0, math.cos(a), math.sin(a)), (k['l'] - k['chamfer'] - 0.6) / 10.0, 0.08, 0.07)
        U(b, tbm.createBox(obb))
    D(b, cyl('x', y0, z0, k['pocket_d'] / 2, x_back - k['pocket_depth'], x_back + 0.1))          # nut + bushing pocket
    xb0 = x_front + k['skin']
    bore = cyl('x', y0, z0, k['bore'] / 2, xb0, x_back - k['pocket_depth'] + 0.1)
    D(bore, box(xb0 - 1, x_back + 1, y0 + (k['flat'] - k['bore'] / 2), y0 + 5.0, z0 - 5, z0 + 5))
    D(b, bore)
    return b


FACE_PINS = ((-107.5, 39.0), (-74.0, 39.0), (-109.0, -15.0), (-80.0, -20.0))   # lower pins clear of the eye window


def face_layer():
    """The front face over the control block (was the separate black Face_Plate): 0.9 mm in front of X_F, flush with the display glass,
    0.2 mm seam to the glass edge. Unioned into the case body; the case's own cuts open the eye window, the dial and the drum corner."""
    p = PRM
    x0, x1 = X_F - p['FACE_T'], X_F
    b = rrect_x(x0, x1, Y0, p['Y_D'] - 0.1 + 6.0, -ZH, ZH, R)
    D(b, box(x0 - 1, x1 + 1, p['Y_D'] - 0.1, p['Y_D'] + 10.0, -ZH - 1, ZH + 1))
    return b


def make_face_plate():
    """Black face plate over the control block (Car Thing: one black front). Flush with the display glass, 0.9 mm, 0.3 mm seam to the glass.
    Stops above the camera-eye corner. Dial hole; 4 pins locate it in the front wall (plus thin double-sided tape)."""
    p = PRM
    x0, x1 = X_F - p['FACE_T'], X_F
    b = rrect_x(x0, x1, Y0, p['Y_D'] - 0.3 + 6.0, -ZH, ZH, R)              # rounded outer corners on the end side
    D(b, box(x0 - 1, x1 + 1, p['Y_D'] - 0.3, p['Y_D'] + 10.0, -ZH - 1, ZH + 1))   # trim the inner edge straight at the glass seam
    corner = box(x0 - 1, p['DRUM_X'], Y0 - 1, p['Y_D'] + 1, -ZH - 1, p['DRUM_Z'])
    D(corner, cyl('y', p['DRUM_X'], p['DRUM_Z'], p['CORNER_R'], Y0 - 2, p['Y_D'] + 2))
    D(b, corner)
    D(b, box(x0 - 1, x1 + 1, p['DRUM_Y0'], p['DRUM_Y1'], -ZH - 1, p['DRUM_Z'] + 0.0))   # open over the eye
    D(b, cyl('x', p['ENC_Y'], p['ENC_Z'], p['ENC_HOLE'] / 2 + 0.1, x0 - 1, x1 + 1))
    D(b, eye_window(x0 - 1, x1 + 1))
    for (y, z) in FACE_PINS:
        U(b, cyl('x', y, z, 0.95, x1 - 0.01, x1 + 1.3))
    return b


def make_servo_bracket():
    p = PRM
    dy = p['SERVO_DY']
    dx = p['CAM_DX']
    b = box(5.8 + dx, 22.8 + dx, -61.3 + dy, -57.3 + dy, -ZH + W, -5.0)                    # plate (4 mm), stands on the floor
    U(b, box(9.0 + dx, 22.8 + dx, -61.3 + dy, -51.0 + dy, -40.2, -37.7))                    # flange on the pads
    U(b, box(9.0 + dx, 22.8 + dx, -57.3 + dy, -51.0 + dy, -37.71, -36.2))                   # thicker behind the plate: 4 mm of thread for the screws from below
    D(b, box(8.0 + dx, 20.6 + dx, -62.0 + dy, -56.0 + dy, -33.9, -9.9))                     # servo body cutout (servo raised 2.5)
    D(b, box(20.4 + dx, 23.5 + dx, -62.0 + dy, -56.0 + dy, -7.4, -4.0))                     # clearance for the USB cable above
    for (x, z) in p['SERVO_EARS']:                                                # ear holes (Waveshare drawing, 28.5 centres)
        D(b, cyl('y', x, z, p['PILOT_M2'] / 2, -61.4 + dy, -58.3 + dy))
    for xx in (12.0 + PRM['CAM_DX'], 20.0 + PRM['CAM_DX']):
        D(b, cyl('z', xx, -55.0 + dy, p['PILOT'] / 2, -41.0, -36.0))                   # M2 pilots, through: screws come up from under the case (tip 2.9 below the servo)
        D(b, cyl('z', xx, -55.0 + dy, 2.4 + 0.2, -ZH, -40.2))                      # clear the case pads below the flange
    # the plate's camera-end face reaches into the rounded corner skin (y < Y_D): trim it to the skin's inner radius - 0.3
    cut = box(X_F - 5, p['DRUM_X'], -61.3 + dy - 1, p['Y_D'] + 1.8, -ZH - 5, p['DRUM_Z'])   # past the corner's 1.5 mm end wall at the glass
    D(cut, cyl('y', p['DRUM_X'], p['DRUM_Z'], p['CORNER_R'] - W - 0.3, -61.3 + dy - 2, p['Y_D'] + 1))
    D(b, cut)
    return b


def _drum_full():
    """The whole drum as one solid (outer shape, horn holes, axle hole), before it is split into base + lid."""
    p = PRM
    ax, az, r = p['DRUM_X'], p['DRUM_Z'], p['DRUM_R']
    y0 = p['DRUM_C'] - p['DRUM_LEN'] / 2
    y1 = p['DRUM_C'] + p['DRUM_LEN'] / 2
    ch = 0.6
    b = cyl('y', ax, az, r, y0 + ch, y1 - ch)
    U(b, cone('y', ax, az, r - ch, r, y0, y0 + ch))
    U(b, cone('y', ax, az, r, r - ch, y1 - ch, y1))
    xf = ax - r + 0.9                                                         # front flat (lens face), 11 mm wide
    D(b, box(ax - r - 1, xf, y0 - 1, y1 + 1, az - 20, az + 20))
    c = p['DRUM_C']
    D(b, cone('x', c, az, 3.0, 3.8, xf + p['CAM_LIP'] + 0.01, xf - 0.01))     # lens aperture through the 0.8 mm front lip
    for dx in (-10.0, 10.0):                                                  # servo horn screws
        D(b, cyl('y', ax + dx, az, 0.75, y1 - 6.0, y1 + 0.1))
    D(b, cyl('y', ax, az, 3.2, y1 - 2.0, y1 + 0.1))                            # recess for the horn's centre screw head
    U(b, cyl('y', ax, az, p['AXLE_R'], y0 - 2.2, y0 + 0.01))                    # pin: turns in a groove in the end wall (was a stub axle the drum could not slide onto)
    return b, (ax, az, r, y0, y1, xf, c)


def _lid_screws():
    p = PRM
    return [(p['DRUM_X'] - 13.5, p['DRUM_C'] + s * 8.5) for s in (-1, 1)]     # in the camera seat's side walls; heads at ~138 deg (hidden at rest and in privacy)


def _lid_pins():
    p = PRM
    return [(p['DRUM_X'] + 16.45, p['DRUM_C'] + s * 9.0) for s in (-1, 1)]    # back edge, on the land behind the joining board


def make_drum():
    """Camera drum BASE (replaces the Cam Circle). Centred on the XIAO stack (y -96.4). Forms the rounded bottom-front corner and turns on
    a stub axle in the end wall (-Y) and the servo horn (+Y, two 1.5 mm pilots 20 mm apart). Split at the board plane (BOARD_Z): this
    base holds the OV2640 lens block (drops into a seat on the axis, stops on a 0.8 mm front lip) and the joining board (0.6 mm recess);
    both FPC locks are open to reach until the lid goes on. Privacy mode turns the lens UP into the case."""
    p = PRM
    full, (ax, az, r, y0, y1, xf, c) = _drum_full()
    b = tbm.copy(full)
    D(b, box(ax - r - 2, ax + r + 2, y0 - 4, y1 + 1, p['BOARD_Z'], az + r + 2))  # everything above the board plane is the lid
    h = p['CAM_BLOCK'] / 2
    xs0 = xf + p['CAM_LIP']
    D(b, box(xs0, xs0 + p['CAM_DEPTH'], c - h, c + h, az - h, p['BOARD_Z'] + 0.1))   # lens block seat, open at the split: drop it in
    bx0 = p['BOARD_X0']
    D(b, box(bx0, bx0 + p['BOARD'][1], c - p['BOARD'][0] / 2, c + p['BOARD'][0] / 2, p['BOARD_Z'] - 0.6, p['BOARD_Z'] + 0.1))   # joining board recess
    D(b, box(xs0 + p['CAM_DEPTH'] - 0.1, bx0 + 0.1, c - 6.5, c + 6.5, p['BOARD_Z'] - 1.2, p['BOARD_Z'] + 0.1))   # ribbon dip from the camera to the board connector
    zs = p['BOARD_Z']
    for (x, y) in _lid_screws():
        D(b, cyl('z', x, y, p['PILOT'] / 2, zs - 6.5, zs + 0.1))              # M2 pilots for the lid screws (snap hooks were too weak in PLA)
    for (x, y) in _lid_pins():
        D(b, cyl('z', x, y, 1.3, zs - 2.0, zs + 0.1))                          # lid locating pin holes (2.6)
    return b


def make_drum_lid():
    """Camera drum LID: the drum above the board plane, hollow inside, so the drum is a plain black cylinder from every outside angle
    (the joining board and connectors can never be seen, whichever way it turns). Holds the lens block down. 2 x M2 x 8 at the front
    (counterbored, hidden), 2 locating pins at the back (snap hooks were tried: too weak and too stiff in PLA). One slot at ~50 deg for the extension ribbon (hidden at rest and in privacy)."""
    import math
    p = PRM
    full, (ax, az, r, y0, y1, xf, c) = _drum_full()
    b = tbm.copy(full)
    zs = p['BOARD_Z']
    D(b, box(ax - r - 2, ax + r + 2, y0 - 4, y1 + 1, az - r - 2, zs))         # keep only above the board plane (y0 - 4: includes the drum pin)
    xs0 = xf + p['CAM_LIP']
    xh = xs0 + p['CAM_DEPTH']                                                 # back of the lens seat: solid front block in front of it
    hollow = cyl('y', ax, az, p['DRUM_R'] - 1.55, y0 - 1, y1 + 1)
    tbm.booleanOperation(hollow, box(xh, ax + r + 2, y0 - 1, y1 + 1, zs - 1, az + r + 2), adsk.fusion.BooleanTypes.IntersectionBooleanType)
    D(b, hollow)                                                              # room for the board, connectors and both ribbons
    h = p['CAM_BLOCK'] / 2
    D(b, box(xs0, xh + 0.2, c - h - 0.1, c + h + 0.1, zs - 1, az + h + 0.2))    # pocket over the lens block (holds it down, 0.2 gap)
    for (x, y) in _lid_screws():
        ztop = az + math.sqrt(r * r - (x - ax) ** 2)
        D(b, cyl('z', x, y, 2.2, zs + 3.0, ztop + 1))                          # counterbore: M2 head sits 3 mm above the split
        D(b, cyl('z', x, y, 1.2, zs - 0.1, zs + 3.1))                          # clearance hole
    for (x, y) in _lid_pins():
        boss = box(x - 1.15, x + 2.0, y - 1.8, y + 1.8, zs, zs + 2.5)          # boss behind the board's back edge, rooted into the shell
        tbm.booleanOperation(boss, tbm.copy(full), adsk.fusion.BooleanTypes.IntersectionBooleanType)
        U(b, boss)
        U(b, cyl('z', x, y, 1.2, zs - 1.5, zs + 0.01))                         # locating pin 2.4 into a 2.6 hole
    bw = 9.0 - 1.8                                                             # reaches the pin bosses' inner faces: no 0.2 mm sliver rib (printed as a gap)
    bend = cyl('y', ax, az, r - 0.8, c - bw, c + bw)                         # behind the board's back connector: shell thinned to 0.8 so the
    tbm.booleanOperation(bend, box(p['BOARD_X0'] + p['BOARD'][1] - 0.5, ax + r + 1, c - bw, c + bw, zs - 0.1, zs + 7.5),
                         adsk.fusion.BooleanTypes.IntersectionBooleanType)  # extension ribbon can turn up out of the connector (~1.3 mm room)
    D(b, bend)
    a = math.radians(50.0)                                                    # ribbon slot through the shell at 50 deg, 13 wide
    rc = r - 0.8
    obb = adsk.core.OrientedBoundingBox3D.create(pt(ax + rc * math.cos(a), c, az + rc * math.sin(a)), V(math.cos(a), 0, math.sin(a)),
                                                 V(0, 1, 0), 0.5, 1.3, 0.45)
    D(b, tbm.createBox(obb))
    return b


# ---------------------------------------------------------------- document assembly and export
def add_part(root, name, body):
    occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = occ.component
    comp.name = name
    bf = comp.features.baseFeatures.add()
    bf.startEdit()
    bd = comp.bRepBodies.add(body, bf)
    bd.name = name
    bf.finishEdit()
    return comp


def report(comp):
    b = comp.bRepBodies.item(0)
    bb = b.boundingBox
    try:
        vol = '%.1f cm3' % b.volume
    except Exception:
        vol = 'volume n/a'
    return '%-16s bbox mm [%.1f %.1f %.1f]..[%.1f %.1f %.1f] size %.1f x %.1f x %.1f  %s  faces %d' % (
        (comp.name,) + tuple(v * 10 for v in (bb.minPoint.x, bb.minPoint.y, bb.minPoint.z, bb.maxPoint.x, bb.maxPoint.y, bb.maxPoint.z))
        + ((bb.maxPoint.x - bb.minPoint.x) * 10, (bb.maxPoint.y - bb.minPoint.y) * 10, (bb.maxPoint.z - bb.minPoint.z) * 10)
        + (vol, b.faces.count))


def export(design, comp, directory):
    em = design.exportManager
    stp = em.createSTEPExportOptions(os.path.join(directory, comp.name + '.step'), comp)
    em.execute(stp)
    stl = em.createSTLExportOptions(comp, os.path.join(directory, comp.name + '.stl'))
    stl.meshRefinement = adsk.fusion.MeshRefinementSettings.MeshRefinementMedium
    em.execute(stl)


def build(do_export=True, reuse_active=False):
    if reuse_active:
        doc = app.activeDocument
        design = adsk.fusion.Design.cast(app.activeProduct)
        root = design.rootComponent
        for o in list(root.occurrences):
            o.deleteMe()
    else:
        doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        design = adsk.fusion.Design.cast(app.activeProduct)
        root = design.rootComponent
    comps = []
    comps.append(add_part(root, 'Case_Body', make_case()))
    comps.append(add_part(root, 'Back_Plate', make_back_plate()))
    comps.append(add_part(root, 'Servo_Bracket', make_servo_bracket()))
    comps.append(add_part(root, 'Camera_Drum', make_drum()))
    comps.append(add_part(root, 'Camera_Drum_Lid', make_drum_lid()))
    comps.append(add_part(root, 'Dial_Knob', make_knob()))
    for nm_, bd_ in make_button_caps():
        comps.append(add_part(root, nm_, bd_))
    for c in comps:
        print(report(c))
    if do_export:
        os.makedirs(OUT_DIR, exist_ok=True)
        for c in comps:
            export(design, c, OUT_DIR)
        with open(os.path.join(OUT_DIR, 'parameters.json'), 'w') as f:
            json.dump(PRM, f, indent=1, default=list)
        print('exported to', OUT_DIR)
    return doc
