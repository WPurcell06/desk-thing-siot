"""Place the oriented test-kit STLs on the A1 bed (256 x 256) with >= 12 mm gaps. Usage: python3 place.py <print dir>"""
import struct, sys, os

P = sys.argv[1]
LAYOUT = {
    'FullAB_PLA_Case_Body': (5, 35), 'FullAB_PLA_Back_Plate': (109, 35), 'FullAB_PLA_Camera_Drum': (213, 35), 'FullAB_PLA_Camera_Drum_Lid': (213, 70),
    'FullAB_PLA_Servo_Bracket': (213, 100), 'FullD_PLA_Dial_Knob': (99, 99), 'FullE_PLA_Dial_Knob': (70, 99), 'FullE_PLA_Servo_Bracket': (150, 99),
    'FullA_PLA_Case_Body': (80, 30),
    'FullB_PLA_Back_Plate': (10, 30), 'FullB_PLA_Dial_Knob': (115, 30), 'FullB_PLA_Camera_Drum': (115, 100), 'FullB_PLA_Camera_Drum_Lid': (115, 135),
    'FullB_PLA_Servo_Bracket': (185, 30), 'FullC_TPU95A_Key_Membrane': (120, 90),
    'Plate9_PLA_TK2_Camera_end': (40, 100), 'Plate9_PLA_Camera_Drum': (160, 100), 'Plate9_PLA_Camera_Drum_Lid': (208, 100), 'Plate9_PLA_TK6_Keeper_post': (160, 136),
    'Plate8_PLA_Camera_Drum': (100, 110), 'Plate8_PLA_Camera_Drum_Lid': (150, 110),
    'Plate7_PLA_TK2_Camera_end': (50, 100), 'Plate7_PLA_TK5_Dial_hub': (160, 150), 'Plate7_PLA_Camera_Drum': (160, 100), 'Plate7_PLA_Camera_Drum_Lid': (208, 100),
    'Plate6_PLA_TK2_Camera_end': (50, 100), 'Plate6_PLA_Camera_Drum': (155, 110), 'Plate6_PLA_Servo_Bracket': (205, 107), 'Plate6_PLA_TK3_Key_strip': (220, 20),
    'Plate6_PLA_TK1_Front_slice': (30, 30), 'Plate6_PLA_TK7_Screw_and_fit_coupon': (112, 30), 'Plate6_PLA_TK5_Dial_hub': (112, 68), 'Plate6_PLA_TK6_Keeper_post': (145, 64),
    'Plate5_PLA_TK1_Front_slice': (60, 112), 'Plate5_PLA_TK7_Screw_and_fit_coupon': (140, 120), 'Plate5_PLA_TK5_Dial_hub': (96, 80), 'Plate5_PLA_TK6_Keeper_post': (165, 80),   # name: (x_min, y_min) on the bed
    'Plate1_PETG_TK1_Front_slice': (60, 112), 'Plate1_PETG_TK7_Screw_and_fit_coupon': (140, 120),
    'Plate1_PETG_TK5_Dial_hub': (96, 80), 'Plate1_PETG_TK4_Display_tab': (128, 80),
    'Plate1_PETG_TK6_Keeper_post': (165, 80), 'Plate1_PETG_TK8_Screw_lid': (192, 85),
    'Plate4_PLA_TK3_Key_strip': (60, 93),
    'Plate4b_TPU95A_Membrane_F45': (90, 93), 'Plate4b_TPU95A_Membrane_F65': (118, 93), 'Plate4b_TPU95A_Membrane_F85': (146, 93),
    'Plate2_PLA_TK2_Camera_end': (50, 100), 'Plate2_PLA_Camera_Drum': (155, 110), 'Plate2_PLA_Servo_Bracket': (205, 107),
    'Plate3_PLA-BLACK_Face_Plate': (92, 107),
}


def load(p):
    d = open(p, 'rb').read()
    n = struct.unpack('<I', d[80:84])[0]
    return [struct.unpack('<12fH', d[84 + i * 50:134 + i * 50]) for i in range(n)]


for name, (x0, y0) in LAYOUT.items():
    t = load(os.path.join(P, 'oriented', name + '.stl'))
    xs = [v for tr in t for v in (tr[3], tr[6], tr[9])]
    ys = [v for tr in t for v in (tr[4], tr[7], tr[10])]
    zs = [v for tr in t for v in (tr[5], tr[8], tr[11])]
    dx, dy, dz = x0 - min(xs), y0 - min(ys), -min(zs)
    with open(os.path.join(P, 'placed', name + '.stl'), 'wb') as f:
        f.write(b'placed'.ljust(80, b' '))
        f.write(struct.pack('<I', len(t)))
        for a in t:
            f.write(struct.pack('<12fH', a[0], a[1], a[2], a[3] + dx, a[4] + dy, a[5] + dz, a[6] + dx, a[7] + dy, a[8] + dz,
                                a[9] + dx, a[10] + dy, a[11] + dz, a[12]))
    print('%-40s x %3.0f..%3.0f  y %3.0f..%3.0f' % (name, x0, x0 + max(xs) - min(xs), y0, y0 + max(ys) - min(ys)))
