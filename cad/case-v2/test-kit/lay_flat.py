"""Lay each test-kit STL on its print face (Blender, headless) and write it to test-kit/print/oriented/.
Run: Blender -b -P lay_flat.py
Case frame: X back (front is -X), Y long axis, Z up. Rotations bring the named face to -Z, then the part sits on z = 0.
"""
import bpy, os, math
from mathutils import Matrix

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'print')
OUT = os.path.join(SRC, 'oriented')
os.makedirs(OUT, exist_ok=True)

FRONT = Matrix.Rotation(math.radians(-90), 4, 'Y')     # -X face down
BACK = Matrix.Rotation(math.radians(90), 4, 'Y')       # +X face down
TOP = Matrix.Rotation(math.radians(180), 4, 'X')       # +Z face down
MINUS_Y = Matrix.Rotation(math.radians(90), 4, 'X')    # -Y face down
PLUS_Y = Matrix.Rotation(math.radians(-90), 4, 'X')    # +Y face down
NONE = Matrix.Identity(4)

ROT = {
    'FullAB_PLA_Case_Body': FRONT, 'FullAB_PLA_Back_Plate': BACK, 'FullAB_PLA_Camera_Drum': PLUS_Y, 'FullAB_PLA_Camera_Drum_Lid': MINUS_Y,
    'FullAB_PLA_Servo_Bracket': MINUS_Y, 'FullD_PLA_Dial_Knob': FRONT, 'FullE_PLA_Dial_Knob': FRONT, 'FullE_PLA_Servo_Bracket': MINUS_Y,
    'FullA_PLA_Case_Body': FRONT, 'FullB_PLA_Back_Plate': BACK, 'FullB_PLA_Dial_Knob': FRONT, 'FullB_PLA_Camera_Drum': PLUS_Y,
    'FullB_PLA_Camera_Drum_Lid': MINUS_Y, 'FullB_PLA_Servo_Bracket': MINUS_Y, 'FullC_TPU95A_Key_Membrane': TOP,
    'Plate9_PLA_TK2_Camera_end': FRONT, 'Plate9_PLA_Camera_Drum': PLUS_Y, 'Plate9_PLA_Camera_Drum_Lid': MINUS_Y, 'Plate9_PLA_TK6_Keeper_post': BACK,
    'Plate8_PLA_Camera_Drum': PLUS_Y, 'Plate8_PLA_Camera_Drum_Lid': MINUS_Y,
    'Plate7_PLA_TK2_Camera_end': FRONT, 'Plate7_PLA_TK5_Dial_hub': FRONT, 'Plate7_PLA_Camera_Drum': PLUS_Y, 'Plate7_PLA_Camera_Drum_Lid': MINUS_Y,
    'Plate6_PLA_TK1_Front_slice': FRONT, 'Plate6_PLA_TK5_Dial_hub': FRONT, 'Plate6_PLA_TK6_Keeper_post': BACK, 'Plate6_PLA_TK7_Screw_and_fit_coupon': NONE,
    'Plate6_PLA_TK2_Camera_end': FRONT, 'Plate6_PLA_Camera_Drum': PLUS_Y, 'Plate6_PLA_Servo_Bracket': MINUS_Y, 'Plate6_PLA_TK3_Key_strip': TOP,
    'Plate5_PLA_TK1_Front_slice': FRONT, 'Plate5_PLA_TK5_Dial_hub': FRONT, 'Plate5_PLA_TK6_Keeper_post': BACK, 'Plate5_PLA_TK7_Screw_and_fit_coupon': NONE,
    'Plate1_PETG_TK1_Front_slice': FRONT,
    'Plate4_PLA_TK3_Key_strip': TOP,   # flat slab, outer face (recess) up, prints flat with no overhangs except the 1 mm snap lip
    # was FRONT:           # front face down, as the real case prints: the pocket roof is a 5.8 mm bridge (bottom-down it is an enclosed 11 mm one)
    'Plate1_PETG_TK4_Display_tab': BACK,           # tab back face down (flat), rail and top wall stand up
    'Plate1_PETG_TK5_Dial_hub': FRONT,
    'Plate1_PETG_TK6_Keeper_post': BACK,           # plate outer face down, post up
    'Plate1_PETG_TK7_Screw_and_fit_coupon': NONE,
    'Plate1_PETG_TK8_Screw_lid': NONE,
    'Plate4b_TPU95A_Membrane_F45': TOP,            # flat back down, raised symbols up
    'Plate4b_TPU95A_Membrane_F65': TOP,
    'Plate4b_TPU95A_Membrane_F85': TOP,
    'Plate2_PLA_TK2_Camera_end': FRONT,
    'Plate2_PLA_Camera_Drum': PLUS_Y,            # stood on its axle end: the curved eye surface prints as a vertical wall
    'Plate2_PLA_Servo_Bracket': MINUS_Y,          # plate + flange back face down
    'Plate3_PLA-BLACK_Face_Plate': FRONT,
}

for name, rot in ROT.items():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.stl_import(filepath=os.path.join(SRC, name + '.stl'))
    o = bpy.context.selected_objects[0]
    me = o.data
    me.transform(o.matrix_world)              # bake whatever the importer put on the object
    o.matrix_world = Matrix.Identity(4)
    me.transform(rot)
    xs = [v.co.x for v in me.vertices]; ys = [v.co.y for v in me.vertices]; zs = [v.co.z for v in me.vertices]
    me.transform(Matrix.Translation((-(min(xs) + max(xs)) / 2, -(min(ys) + max(ys)) / 2, -min(zs))))
    me.update()
    bpy.ops.object.select_all(action='DESELECT'); o.select_set(True)
    bpy.ops.wm.stl_export(filepath=os.path.join(OUT, name + '.stl'), export_selected_objects=True, global_scale=1.0, apply_modifiers=True)
    print('%-40s %.1f x %.1f x %.1f' % (name, max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)))
