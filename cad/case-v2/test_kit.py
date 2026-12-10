"""Desk Hub case v2 test-print kit (Fusion API; run after build_case_v2.py is exec'd into the same globals).

Cuts small coupons out of the real case geometry (so they test exactly what will be printed) and adds a few
stand-alone tolerance coupons. Creates a NEW design document and exports STEP + STL to cad/case-v2/test-kit/.
Coupons stay in assembly coordinates; the checklist says which face goes on the bed.
"""
import os
import adsk.core, adsk.fusion

KIT_DIR = '/Users/wpurcell/dev/bench/cad/case-v2/test-kit'
INTER = adsk.fusion.BooleanTypes.IntersectionBooleanType


def clip(body, x0, x1, y0, y1, z0, z1):
    b = tbm.copy(body)
    tbm.booleanOperation(b, box(x0, x1, y0, y1, z0, z1), INTER)
    return b


def screw_coupon():
    """Base 76 x 26 x 3 mm. Row A: M2.5 pilot posts 2.0 / 2.1 / 2.2. Row B: M2 pilot posts 1.5 / 1.6 / 1.7.
    Plus a Dual Lock pocket (26 x 20, 0.6 deep) and face-plate pin holes 2.0 / 2.1 / 2.2 (1.5 deep)."""
    ox, oy = 0.0, 200.0                       # off to the side of the case coupons
    b = box(ox, ox + 76, oy, oy + 26, 0, 3)
    for i, d in enumerate((2.0, 2.1, 2.2)):   # M2.5 self-tap posts, 8 mm tall like the back-plate columns' pilots
        cx = ox + 8 + i * 10
        U(b, cyl('z', cx, oy + 7, 2.9, 3, 11))
        D(b, cyl('z', cx, oy + 7, d / 2, 3.5, 11.1))
    for i, d in enumerate((1.5, 1.6, 1.7)):   # M2 (servo ears)
        cx = ox + 8 + i * 10
        U(b, cyl('z', cx, oy + 19, 2.4, 3, 8))
        D(b, cyl('z', cx, oy + 19, d / 2, 3.5, 8.1))
    D(b, box(ox + 38, ox + 64, oy + 3, oy + 23, 3 - 0.6, 3.1))          # Dual Lock pocket (top face)
    for i, d in enumerate((2.0, 2.1, 2.2)):   # face-plate pin holes
        D(b, cyl('z', ox + 68 + 0 * i, oy + 6 + i * 7, d / 2, 3 - 1.5, 3.1))
    return b


def screw_lid():
    """Strip 34 x 10 x 2.4 (back-plate thickness) with M2.5 clearance holes 2.6 / 2.7 / 2.8, countersunk like the back plate."""
    ox, oy = 0.0, 232.0
    b = box(ox, ox + 34, oy, oy + 10, 0, 2.4)
    for i, d in enumerate((2.6, 2.7, 2.8)):
        cx = ox + 7 + i * 10
        D(b, cyl('z', cx, oy + 5, d / 2, -0.1, 2.5))
        D(b, cone('z', cx, oy + 5, d / 2, 2.8, 2.4 - 1.4, 2.41))
    return b


def build_kit():
    p = PRM
    case = make_case()
    knob = make_knob()
    parts = []
    # 1  Quick front slice (about 1 h): radar corner frame + 1.2 mm skin, dial hole + encoder ribs, eye window top, face-plate pin holes
    parts.append(('TK1_Front_slice', clip(case, X_F - 1, 7.0, Y0 - 1, p['Y_D'], -22.0, ZH + 1)))
    # 2  Whole camera end, full depth, up to just past the servo bracket pads: stub axle + drum bore + rounded corner,
    #    servo pads, end-wall column. Print with the real Camera_Drum and Servo_Bracket and fit the servo.
    parts.append(('TK2_Camera_end', clip(case, X_F - 1, X_B + 1, Y0 - 1, -60.0, -ZH - 1, ZH + 1)))
    # 3  Whole key strip: membrane recess + snap groove, reliefs, the 4 switch pockets. Each pocket has a different plunger gap
    #    (square 0.0, circle 0.1, cross 0.2, triangle 0.3 mm) so one print picks SW_GAP. Print Key_Membrane_F45/65/85 in TPU with it.
    keep = p['SW_GAP']
    p['SW_GAP'] = [0.0, 0.1, 0.2, 0.3]
    case3 = make_case()
    p['SW_GAP'] = keep
    mx0, mx1, my0, my1 = memb_outline(0.2)
    xs1 = 20.5                                                   # 0.8 mm past the snap groove (19.7), short of the vent slots (20.8)
    tk3 = clip(case3, X_F, xs1, my0 - 0.4, my1 + 0.4, -ZH - 1, -39.3)   # flat slab: the wall + switch roofs only, no wiring hollows
    for ya, yb in ((my0 - 0.4, p['BTN_Y'][0] - 5.0), (p['BTN_Y'][-1] + 5.0, my1 + 0.4)):    # fill the ends (past the key block) so the slab is one even block
        U(tk3, box(X_F, xs1, ya, yb, -ZH + W - 0.1, -39.3))
    U(tk3, box(p['BTN_X'] + 6.4, xs1, my0 - 0.4, my1 + 0.4, -ZH + W - 0.1, -39.3))      # fill the side ledge past the key block
    parts.append(('TK3_Key_strip', tk3))
    # 4  Display tab near the camera end: M2.5 clearance hole lines up with the display's threaded rear boss, glass flush at the front
    yc = p['RAIL_Y'][0]
    parts.append(('TK4_Display_tab', clip(case, X_F - 1, p['RAIL_TOP'] + 2.4, yc - 6.0, yc + 6.0, p['DISPLAY_BOSS_Z'] - 5.0, ZH + 1)))   # cut flush with the tab's back face so it prints lying on it
    # 5  Dial hub only: D-bore and nut pocket on the trimmed encoder shaft (the full dial is 18 cm3)
    parts.append(('TK5_Dial_hub', clip(knob, -40, 0, p['ENC_Y'] - 10, p['ENC_Y'] + 10, p['ENC_Z'] - 10, p['ENC_Z'] + 10)))
    # 6  Stack keeper post (back plate) so the 0.35 mm gap can be checked against the real stack
    parts.append(('TK6_Keeper_post', clip(make_back_plate(), 15.0, X_P + 1, -104.0, -90.0, p['STACK_Z'] + 2.0 - 3.25, p['STACK_Z'] + 16.0 - 3.25)))
    # 6  Tolerance coupons
    parts.append(('TK7_Screw_and_fit_coupon', screw_coupon()))
    parts.append(('TK8_Screw_lid', screw_lid()))

    app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    design = adsk.fusion.Design.cast(app.activeProduct)
    root = design.rootComponent
    comps = [add_part(root, n, b) for n, b in parts]
    os.makedirs(KIT_DIR, exist_ok=True)
    for c in comps:
        print(report(c))
        export(design, c, KIT_DIR)
    print('exported to', KIT_DIR)
    return design
