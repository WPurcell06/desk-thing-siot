"""Builds the Desk Hub v2 scene in Blender from the Fusion exports + harness.json, checks wire clearance, renders.

Run headless:
  /Applications/Blender.app/Contents/MacOS/Blender -b -P build_scene.py -- [--variant orange|white] [--samples 64]
         [--res 1600x1000] [--views hero,bottom,inside,camera_end] [--no-render]
Outputs: desk_hub_v2.blend, renders/<view>_<variant>.png, clearance_report.json (all next to this file).
Scene units: metres (assembly mm x 0.001).
"""
import bpy, bmesh, json, math, os, sys
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
CASE_DIR = os.path.dirname(HERE)
MESH = os.path.join(HERE, 'meshes')
S = 0.001

argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
def arg(name, default):
    return argv[argv.index(name) + 1] if name in argv else default
VARIANT = arg('--variant', 'charcoal')
SAMPLES = int(arg('--samples', '64'))
RES = tuple(int(v) for v in arg('--res', '1600x1000').split('x'))
VIEWS = arg('--views', 'desk,studio,front,bottom,inside,camera_end').split(',')
DO_RENDER = '--no-render' not in argv

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = 'METRIC'
scene.unit_settings.length_unit = 'MILLIMETERS'

# ------------------------------------------------------------------ materials
def principled(name, color, rough=0.5, metal=0.0, coat=0.0, emit=None, emit_strength=0.0, sss=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes.get('Principled BSDF')
    def setin(key, val):
        if key in b.inputs:
            b.inputs[key].default_value = val
    setin('Base Color', (*color, 1.0))
    setin('Roughness', rough)
    setin('Metallic', metal)
    setin('Coat Weight', coat)
    if emit is not None:
        setin('Emission Color', (*emit, 1.0))
        setin('Emission Strength', emit_strength)
    return m

def hexc(h):
    h = h.lstrip('#')
    c = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    return tuple(((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92 for v in c)   # sRGB -> linear

SHELL = {'orange': '#e2561f', 'white': '#e9e6df', 'bone': '#dcd6ca', 'charcoal': '#3a3b3f'}[VARIANT]
DIAL = {'orange': '#1d1e21', 'white': '#c9c5bd', 'bone': '#25262a', 'charcoal': '#1b1c1f'}[VARIANT]
M = dict(
    shell=principled('PETG shell', hexc(SHELL), rough=0.62),
    plate=principled('PETG back plate', hexc(SHELL), rough=0.62),
    key=principled('Key (TPU)', hexc('#1a1b1e'), rough=0.7),
    dial=principled('Dial', hexc(DIAL), rough=0.42),
    face=principled('Face plate (black)', hexc('#0b0b0c'), rough=0.18, coat=0.5),
    eye=principled('Camera eye (dark)', hexc('#141416'), rough=0.3, coat=0.4),
    clamp=principled('PETG clamp', hexc('#6b6f76'), rough=0.6),
    glass=principled('Cover glass', hexc('#030304'), rough=0.12, coat=0.6),
    pcb_green=principled('PCB green', hexc('#1f6b3a'), rough=0.35),
    pcb_blue=principled('PCB blue', hexc('#1b3d8f'), rough=0.35),
    pcb_black=principled('PCB black', hexc('#121212'), rough=0.35),
    pcb_purple=principled('PCB purple', hexc('#4b2a7a'), rough=0.35),
    metal=principled('Metal', hexc('#c9ccd1'), rough=0.25, metal=1.0),
    servo=principled('Servo', hexc('#1c1d20'), rough=0.5),
    black=principled('Black plastic', hexc('#151515'), rough=0.45),
    white=principled('White plastic', hexc('#f2f2f2'), rough=0.4),
    grey=principled('Grey', hexc('#7b7f86'), rough=0.5),
    dual=principled('Dual Lock', hexc('#0e0e0e'), rough=0.9),
    desk=principled('Desk oak', hexc('#8a6a48'), rough=0.6),
    monitor=principled('Monitor', hexc('#101113'), rough=0.45),
    amber=principled('FFC amber', hexc('#c9821c'), rough=0.3, coat=0.5),
    beige=principled('Resistor', hexc('#d8c29a'), rough=0.5),
    lens=principled('Lens', hexc('#0a0a0a'), rough=0.02, coat=1.0),
)
WIRE_COL = {k: principled('Wire ' + k, hexc(v), rough=0.35) for k, v in dict(
    red='#d11a1a', black='#1a1a1a', blue='#1c4fd8', yellow='#e8c51a', green='#1f9e44', white='#ececec', orange='#ff7a1a',
    purple='#7b3fd1', grey='#8a8d92').items()}
# screen
scr = bpy.data.materials.new('Screen')
scr.use_nodes = True
nt = scr.node_tree
nt.nodes.clear()
tex = nt.nodes.new('ShaderNodeTexImage'); tex.image = bpy.data.images.load(os.path.join(HERE, 'screen.png'))
em = nt.nodes.new('ShaderNodeEmission'); em.inputs['Strength'].default_value = 0.9
out = nt.nodes.new('ShaderNodeOutputMaterial')
nt.links.new(tex.outputs['Color'], em.inputs['Color']); nt.links.new(em.outputs['Emission'], out.inputs['Surface'])

# ------------------------------------------------------------------ helpers
def link(obj, coll='Desk Hub'):
    c = bpy.data.collections.get(coll) or bpy.data.collections.new(coll)
    if c.name not in scene.collection.children:
        scene.collection.children.link(c)
    c.objects.link(obj)
    return obj

def set_mat(obj, mat):
    obj.data.materials.clear(); obj.data.materials.append(mat)

def import_stl(path, name, mat, matrix_cm=None, coll='Desk Hub', smooth=True):
    before = set(bpy.data.objects)
    bpy.ops.wm.stl_import(filepath=path, global_scale=S)
    obj = [o for o in bpy.data.objects if o not in before][0]
    obj.name = name
    sc = obj.scale.copy()
    obj.data.transform(Matrix.Diagonal((sc.x, sc.y, sc.z, 1.0)))   # importer puts global_scale on the object; bake it into the mesh
    obj.scale = (1.0, 1.0, 1.0)
    if max(abs(v.co.x) for v in obj.data.vertices[:50]) > 2.0:           # still millimetres -> scale to metres
        obj.data.transform(Matrix.Scale(S, 4))
    for c in obj.users_collection:
        c.objects.unlink(obj)
    link(obj, coll)
    if matrix_cm is not None:
        m = Matrix([matrix_cm[0:4], matrix_cm[4:8], matrix_cm[8:12], matrix_cm[12:16]])
        for i in range(3):
            m[i][3] *= 0.01
        obj.matrix_world = m
    set_mat(obj, mat)
    if smooth:
        try:
            bpy.context.view_layer.objects.active = obj
            obj.select_set(True)
            bpy.ops.object.shade_auto_smooth(angle=math.radians(35))
            obj.select_set(False)
        except Exception:
            pass
    return obj

def mesh_box(name, c, dims, mat, coll='Desk Hub', rot=None):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * dims[0] * S, v.co.y * dims[1] * S, v.co.z * dims[2] * S))
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = Vector(c) * S
    if rot:
        obj.rotation_euler = rot
    set_mat(obj, mat); return link(obj, coll)

def mesh_cyl(name, p0, p1, r, mat, coll='Desk Hub', verts=32):
    p0, p1 = Vector(p0) * S, Vector(p1) * S
    d = p1 - p0
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=verts, radius1=r * S, radius2=r * S, depth=d.length)
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = (p0 + p1) / 2
    obj.rotation_mode = 'QUATERNION'
    obj.rotation_quaternion = Vector((0, 0, 1)).rotation_difference(d.normalized())
    set_mat(obj, mat)
    for poly in me.polygons:
        poly.use_smooth = True
    return link(obj, coll)

def rounded_slab_x(name, x0, x1, y0, y1, z0, z1, r, mat, coll='Desk Hub', seg=8):
    """Rounded rectangle in YZ extruded along X."""
    bm = bmesh.new()
    pts = []
    for (cy, cz, a0) in ((y1 - r, z1 - r, 0), (y0 + r, z1 - r, 90), (y0 + r, z0 + r, 180), (y1 - r, z0 + r, 270)):
        for k in range(seg + 1):
            a = math.radians(a0 + 90.0 * k / seg)
            pts.append((cy + r * math.cos(a), cz + r * math.sin(a)))
    v0 = [bm.verts.new((x0 * S, y * S, z * S)) for y, z in pts]
    v1 = [bm.verts.new((x1 * S, y * S, z * S)) for y, z in pts]
    bm.faces.new(v0[::-1]); bm.faces.new(v1)
    n = len(pts)
    for i in range(n):
        bm.faces.new((v0[i], v0[(i + 1) % n], v1[(i + 1) % n], v1[i]))
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new(name, me); set_mat(obj, mat); return link(obj, coll)

def catmull(pts, n=12):
    P = [Vector(p) for p in pts]
    P = [P[0]] + P + [P[-1]]
    out = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        for k in range(n):
            t = k / n
            out.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    out.append(P[-2])
    return out

def wire_curve(name, pts, d, mat, coll='Harness'):
    cu = bpy.data.curves.new(name, 'CURVE'); cu.dimensions = '3D'
    cu.bevel_depth = d / 2 * S; cu.bevel_resolution = 3; cu.use_fill_caps = True
    sp = cu.splines.new('POLY')
    path = catmull(pts, 10)
    sp.points.add(len(path) - 1)
    for p, q in zip(sp.points, path):
        p.co = (q.x * S, q.y * S, q.z * S, 1.0)
    obj = bpy.data.objects.new(name, cu); set_mat(obj, mat); link(obj, coll)
    return obj, path

# ------------------------------------------------------------------ geometry
T = json.load(open(os.path.join(MESH, 'transforms_cm.json')))
H = json.load(open(os.path.join(HERE, 'harness.json')))
objs = {}
for part, mat in (('Case_Body', M['shell']), ('Back_Plate', M['plate']),
                  ('Servo_Bracket', M['clamp']), ('Dial_Knob', M['dial']), ('Key_Membrane', M['key']), ('Camera_Drum', M['eye']), ('Camera_Drum_Lid', M['eye'])):
    objs[part] = import_stl(os.path.join(CASE_DIR, part + '.stl'), part, mat, smooth=False)
for part, mat in (('pi3bplus', M['pcb_green']), ('xiao_sense', M['pcb_black']), ('opt4048', M['pcb_black']), ('servo_sc09', M['servo']),
                  ('display_222', M['black']), ('display_333', M['metal']), ('display_444', M['black']), ('display_555', M['black'])):
    objs[part] = import_stl(os.path.join(MESH, part + '.stl'), part, mat, T[part]['m'], coll='Bought parts')

# XIAO: the camera module moves to the drum, so drop its mesh from the stack (everything behind the Sense board, x > 16.54 mm)
# (stack sits 1.89 mm further forward than the Seeed CAD: 20.21 mm from the radar front to the top of the microSD slot)
x = objs['xiao_sense']
bm = bmesh.new(); bm.from_mesh(x.data)
mw = x.matrix_world
bmesh.ops.delete(bm, geom=[v for v in bm.verts if (mw @ v.co).x > 17.61 * S], context='VERTS')
bm.to_mesh(x.data); bm.free()

# cover glass (measured 143.4 x 91.4 x 0.7) + screen image over the active area (ASSUMED 110 x 62, centred y -1)
objs['glass'] = rounded_slab_x('Cover glass', -4.9, -4.2, -69.2, 74.2, -45.7, 45.7, 3.0, M['glass'], coll='Bought parts')
bm = bmesh.new()
quad = [bm.verts.new((-4.905 * S, y * S, z * S)) for y, z in ((-56, -31), (54, -31), (54, 31), (-56, 31))]
f = bm.faces.new(quad[::-1]); uv = bm.loops.layers.uv.new()
for loop, (u, v) in zip(f.loops, ((1, 0), (0, 0), (0, 1), (1, 1))[::-1]):
    loop[uv].uv = (u, v)
me = bpy.data.meshes.new('Screen'); bm.to_mesh(me); bm.free()
scr_obj = bpy.data.objects.new('Screen (mock UI)', me); set_mat(scr_obj, scr); link(scr_obj, 'Bought parts')

# camera module on the drum seat (camera facing forward); ASSUMED 8.5 x 8.5 board, 6 mm lens
# OV2640 lens block 8 x 8 x 5.8 in the new drum's seat, on the drum axis, lens face flush with the drum's front flat (x -2.94)
CY = -96.4
CDX = -0.9   # unibody: drum + camera moved 0.9 forward (front flush with the glass)
mesh_box('Camera module', (0.81 + CDX, CY, -27.5), (5.8, 8.0, 8.0), M['pcb_black'], coll='Bought parts')
mesh_cyl('Camera lens barrel', (-2.1 + CDX, CY, -27.5), (-2.8 + CDX, CY, -27.5), 2.9, M['black'], coll='Bought parts')
mesh_cyl('Camera lens', (-2.8 + CDX, CY, -27.5), (-2.88 + CDX, CY, -27.5), 2.4, M['lens'], coll='Bought parts')
mesh_cyl('Camera lens ring', (-2.5 + CDX, CY, -27.5), (-2.86 + CDX, CY, -27.5), 2.95, M['metal'], coll='Bought parts', verts=48)
# joining board (22 x 21 x 1.6) in the drum's open recess, with its two FPC connectors (ASSUMED 2 mm tall)
mesh_box('Joining board', (8.0 + CDX + 10.7, CY, -24.6 + 0.8), (21.0, 22.0, 1.6), M['pcb_black'], coll='Bought parts')
for xc in (9.8 + CDX, 27.6 + CDX):
    mesh_box('Joining board FPC connector', (xc, CY, -23.0 + 1.0), (3.5, 16.0, 2.0), M['white'], coll='Bought parts')

# dial: PEC11R-4215F behind the front wall at the top right (axis -X at y -89.25, z 28.5); nut on the face plate; printed 30 mm dial
EY, EZ = -78.0, 13.0
ES = 6.0   # encoder set back 6 mm on an internal shelf (shoulder at x 3.7); nut on the shelf, reached through a 14 mm front opening; shaft UNCUT
mesh_box('Encoder body', (0.95 + ES, EY, EZ), (6.5, 12.5, 13.4), M['metal'], coll='Bought parts')
mesh_cyl('Encoder bushing M7', (-2.3 + ES, EY, EZ), (-7.3 + ES, EY, EZ), 3.5, M['metal'], coll='Bought parts')
mesh_cyl('Encoder nut', (2.0, EY, EZ), (0.0, EY, EZ), 5.77, M['metal'], coll='Bought parts', verts=6)
mesh_cyl('Encoder shaft', (-7.3 + ES, EY, EZ), (-17.3 + ES, EY, EZ), 3.0, M['metal'], coll='Bought parts')
for dy, dz in ((-2.5, 7.5), (0, 7.5), (2.5, 7.5), (-2.5, -7.0), (2.5, -7.0)):
    mesh_cyl('Encoder pin', (4.2 + ES, EY + dy, EZ + dz), (7.9 + ES, EY + dy, EZ + dz), 0.4, M['metal'], coll='Bought parts', verts=8)

# CC2500 breakout (mcauser/CC2500-Breakout, 0.8 mm board): T shape flat on the back plate, module facing in, 1x8 right-angle header pointing +Y
CCY, CCZ = -30.0 + 26.8 / 2, -24.0                       # header edge
mesh_box('CC2500 board', (38.0, CCY - 9.43 / 2, CCZ), (0.8, 9.43, 20.32), M['pcb_purple'], coll='Bought parts')
mesh_box('CC2500 board', (38.0, CCY - 9.0 - 10.89 / 2, CCZ), (0.8, 10.89, 12.0), M['pcb_purple'], coll='Bought parts')
mesh_box('CC2500 module', (37.0, CCY - 26.8 + 9.0, CCZ), (1.2, 18.0, 12.5), M['pcb_green'], coll='Bought parts')
for i in range(8):
    mesh_cyl('CC2500 pin', (37.2, CCY - 1.0, CCZ + (i - 3.5) * 2.54), (37.2, CCY + 6.0, CCZ + (i - 3.5) * 2.54), 0.32, M['metal'], coll='Bought parts', verts=8)

# Dual Lock (mated, ASSUMED 2 x 2.85 mm): case half in the pockets, monitor half on top
for (y0, y1) in ((-107.5, -45.5), (43.5, 69.5)):
    mesh_box('Dual Lock (case half)', (16.25, (y0 + y1) / 2, 45.2 + 1.35), (25.0, y1 - y0, 2.7), M['dual'], coll='Mounting')       # SJ3550 mated ~5.4 (3M)
    mesh_box('Dual Lock (monitor half)', (16.25, (y0 + y1) / 2, 47.9 + 1.35), (25.0, y1 - y0, 2.7), M['dual'], coll='Mounting')

# ------------------------------------------------------------------ harness
wire_paths = {}
for w in H['wires']:
    obj, path = wire_curve(w['name'], w['pts'], w['d'], WIRE_COL.get(w['color'], M['black']))
    wire_paths[w['name']] = (path, w['d'], w['group'])
AX = {'x': 0, 'y': 1, 'z': 2}
for i, h in enumerate(H['housings']):
    ax = AX[h['axis']]
    dims = [0, 0, 0]
    dims[ax] = h['l']
    waxis = AX.get(h.get('w_axis', {'x': 'y', 'y': 'x', 'z': 'y'}[h['axis']]))
    dims[waxis] = h['w']
    rest = [k for k in range(3) if k not in (ax, waxis)][0]
    dims[rest] = h.get('h', h['w'])
    mesh_box('Housing %02d %s' % (i, h.get('note', '')), h['c'], dims, M['white'] if h['color'] == 'white' else M['black'], coll='Harness')
for p in H['parts']:
    c = Vector(p['c']); ax = Vector((1 if p['axis'] == 'x' else 0, 1 if p['axis'] == 'y' else 0, 1 if p['axis'] == 'z' else 0))
    mesh_cyl(p['kind'], c - ax * p['l'] / 2, c + ax * p['l'] / 2, p['d'] / 2, M['black'] if p['kind'] == 'cap' else M['beige'], coll='Harness')
# camera FFC: flat strip in the XZ plane, 12 mm wide along Y, solidified
ffc = H['ffc']
path = catmull([(x_, ffc['y'], z_) for x_, z_ in ffc['pts']], 10)
bm = bmesh.new()
rows = [(bm.verts.new((p.x * S, (ffc['y'] - ffc['width'] / 2) * S, p.z * S)), bm.verts.new((p.x * S, (ffc['y'] + ffc['width'] / 2) * S, p.z * S))) for p in path]
for a, b in zip(rows[:-1], rows[1:]):
    bm.faces.new((a[0], b[0], b[1], a[1]))
me = bpy.data.meshes.new('Camera FFC'); bm.to_mesh(me); bm.free()
ffc_obj = bpy.data.objects.new('Camera FFC', me); set_mat(ffc_obj, M['amber']); link(ffc_obj, 'Harness')
sol = ffc_obj.modifiers.new('thickness', 'SOLIDIFY'); sol.thickness = ffc['t'] * S
wire_paths['Camera_FFC'] = (path, ffc['t'], 'Camera FFC')

# ------------------------------------------------------------------ clearance check (wires against every solid part)
deps = bpy.context.evaluated_depsgraph_get()
solids = {k: v for k, v in objs.items()}
for o in bpy.data.objects:
    if o.type == 'MESH' and o.name.startswith(('Encoder body', 'CC2500 board', 'Camera module')):
        solids[o.name] = o
trees = {}
for k, o in solids.items():
    trees[k] = (BVHTree.FromObject(o, deps), o.matrix_world.inverted())   # tree is in object space; transforms are rigid
report = {}
for name, (path, d, group) in wire_paths.items():
    pts = []
    for a, b in zip(path[:-1], path[1:]):
        n = max(1, int((b - a).length / 0.5))
        pts += [a.lerp(b, t / n) for t in range(n)]
    L = 0.0; acc = [0.0]
    for a, b in zip(pts[:-1], pts[1:]):
        L += (b - a).length; acc.append(L)
    worst = {}
    for p, s in zip(pts, acc):
        if s < 5.0 or s > L - 5.0:          # connector ends sit on/in their parts by design
            continue
        for k, (t, inv) in trees.items():
            loc, nrm, idx, dist = t.find_nearest(inv @ (p * S))
            if loc is None:
                continue
            c = dist / S - d / 2
            if k not in worst or c < worst[k]:
                worst[k] = c
    tight = {k: round(v, 2) for k, v in worst.items() if v < 0.5}
    report[name] = dict(group=group, length_mm=round(L), min_clearance_mm=round(min(worst.values()), 2) if worst else None, tight=tight)
json.dump(report, open(os.path.join(HERE, 'clearance_report.json'), 'w'), indent=1)
print('CLEARANCE')
for k, v in report.items():
    print('  %-30s %-20s len %4s  min %6s  tight %s' % (k, v['group'], v['length_mm'], v['min_clearance_mm'], v['tight']))

# ------------------------------------------------------------------ context: 27" monitor on a stand, ScreenBar on top, desk, keyboard, wall
MON = dict(x0=-14.0, x1=36.0, y0=-17.5 - 307.0, y1=-17.5 + 307.0, z0=50.6, z1=50.6 + 365.0)
M['wall'] = principled('Wall', hexc('#c9c3b8'), rough=0.9)
M['bezel'] = principled('Monitor bezel', hexc('#0c0c0d'), rough=0.35)
M['standmetal'] = principled('Stand', hexc('#9a9ea4'), rough=0.3, metal=1.0)
rounded_slab_x('Monitor body', MON['x0'] + 6, MON['x1'], MON['y0'], MON['y1'], MON['z0'], MON['z1'], 8.0, M['bezel'], coll='Context')
rounded_slab_x('Monitor front bezel', MON['x0'], MON['x0'] + 6, MON['y0'], MON['y1'], MON['z0'], MON['z1'], 8.0, M['bezel'], coll='Context')
mon_img = bpy.data.materials.new('Monitor screen'); mon_img.use_nodes = True; nt2 = mon_img.node_tree; nt2.nodes.clear()
g2 = nt2.nodes.new('ShaderNodeTexGradient'); g2.gradient_type = 'LINEAR'
cr = nt2.nodes.new('ShaderNodeValToRGB'); cr.color_ramp.elements[0].color = (0.02, 0.05, 0.12, 1); cr.color_ramp.elements[1].color = (0.20, 0.08, 0.16, 1)
tc = nt2.nodes.new('ShaderNodeTexCoord'); em2 = nt2.nodes.new('ShaderNodeEmission'); em2.inputs['Strength'].default_value = 1.4
o2 = nt2.nodes.new('ShaderNodeOutputMaterial')
nt2.links.new(tc.outputs['Generated'], g2.inputs['Vector']); nt2.links.new(g2.outputs['Fac'], cr.inputs['Fac'])
nt2.links.new(cr.outputs['Color'], em2.inputs['Color']); nt2.links.new(em2.outputs['Emission'], o2.inputs['Surface'])
rounded_slab_x('Monitor panel', MON['x0'] - 0.3, MON['x0'] + 0.1, MON['y0'] + 7, MON['y1'] - 7, MON['z0'] + 20, MON['z1'] - 7, 2.0, mon_img, coll='Context')
mesh_box('Stand neck', (95.0, -17.5, -30.0), (24.0, 70.0, 300.0), M['standmetal'], coll='Context')
mesh_box('Stand arm', (66.0, -17.5, 200.0), (60.0, 60.0, 40.0), M['standmetal'], coll='Context')
mesh_box('Stand base', (60.0, -17.5, -126.0), (200.0, 240.0, 8.0), M['standmetal'], coll='Context')
DESK_Z = -130.0
mesh_box('Desk', (-200.0, -17.5, DESK_Z - 12.0), (900.0, 1500.0, 24.0), M['desk'], coll='Context')
mesh_box('Wall', (420.0, -17.5, 300.0), (20.0, 2200.0, 1400.0), M['wall'], coll='Context')
mesh_box('Keyboard', (-260.0, -60.0, DESK_Z + 10.0), (120.0, 330.0, 20.0), M['bezel'], coll='Context')
mesh_box('Mouse', (-250.0, 210.0, DESK_Z + 15.0), (110.0, 60.0, 30.0), M['bezel'], coll='Context')
mesh_cyl('ScreenBar', (8.0, MON['y0'] + 60, MON['z1'] + 14), (8.0, MON['y1'] - 60, MON['z1'] + 14), 11.0, M['standmetal'], coll='Context')
mesh_box('ScreenBar clamp', (20.0, -17.5, MON['z1'] + 4), (40.0, 40.0, 14.0), M['bezel'], coll='Context')

# ------------------------------------------------------------------ render setup
scene.render.engine = 'CYCLES'
try:
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'METAL'
    prefs.get_devices()
    for dv in prefs.devices:
        dv.use = True
    scene.cycles.device = 'GPU'
except Exception as e:
    print('GPU setup failed, CPU render:', e)
scene.cycles.samples = SAMPLES
scene.cycles.use_denoising = True
scene.render.resolution_x, scene.render.resolution_y = RES
try:
    scene.view_settings.view_transform = 'Khronos PBR Neutral'
except Exception:
    try:
        scene.view_settings.view_transform = 'AgX'
    except Exception:
        pass
world = bpy.data.worlds.new('Studio'); scene.world = world; world.use_nodes = True
world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.012, 0.013, 0.015, 1)
world.node_tree.nodes['Background'].inputs['Strength'].default_value = 1.0

def area(name, loc, target, size, energy, color=(1, 1, 1), coll='Lights'):
    ld = bpy.data.lights.new(name, 'AREA'); ld.size = size; ld.energy = energy; ld.color = color
    o = bpy.data.objects.new(name, ld); o.location = loc
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
    link(o, coll); return o

area('Studio key', (-0.30, -0.42, 0.42), (0.015, -0.03, 0.0), 0.8, 26, coll='Lights studio')
area('Studio fill', (-0.40, 0.40, 0.10), (0.015, -0.03, 0.0), 0.9, 6, (0.92, 0.95, 1.0), coll='Lights studio')
area('Studio rim', (0.30, -0.45, 0.30), (0.015, -0.03, 0.0), 0.4, 22, coll='Lights studio')
area('Studio floor bounce', (-0.10, -0.03, -0.40), (0.015, -0.03, -0.03), 0.8, 3, coll='Lights studio')
area('Window', (-0.9, -1.4, 0.7), (0.0, -0.1, -0.05), 1.2, 140, (1.0, 0.97, 0.92), coll='Lights room')
area('ScreenBar light', (-0.06, -0.0175, 0.43), (-0.30, -0.0175, -0.13), 0.45, 22, (1.0, 0.86, 0.68), coll='Lights room')
area('Ceiling', (-0.6, 0.3, 1.4), (-0.2, 0.0, -0.1), 2.0, 45, (0.95, 0.96, 1.0), coll='Lights room')

def camera(name, loc, target, lens=60):
    cd = bpy.data.cameras.new(name); cd.lens = lens; cd.clip_start = 0.005; cd.clip_end = 20
    o = bpy.data.objects.new(name, cd); o.location = loc
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
    link(o, 'Cameras'); return o

M['sweep'] = principled('Backdrop', hexc('#9c978f'), rough=0.95)
bm = bmesh.new()
prof = [(0.25, -0.30 + 0.0), (0.25, 0.40)]                       # vertical wall behind, then curve down to a floor
for k in range(9):
    a = math.radians(90 * k / 8); prof.append((0.25 - 0.20 * (1 - math.cos(a)) - 0.0, -0.10 - 0.20 * math.sin(a)))
prof = [(0.25, 0.40), (0.25, -0.10)] + [(0.25 - 0.20 * math.sin(math.radians(90 * k / 8)), -0.10 - 0.20 * (1 - math.cos(math.radians(90 * k / 8)))) for k in range(1, 9)] + [(-0.80, -0.30)]
rows = [[bm.verts.new((x_, y_, z_)) for (x_, z_) in prof] for y_ in (-0.9, 0.9)]
for i in range(len(prof) - 1):
    bm.faces.new((rows[0][i], rows[0][i + 1], rows[1][i + 1], rows[1][i]))
me = bpy.data.meshes.new('Backdrop'); bm.to_mesh(me); bm.free()
sweep = bpy.data.objects.new('Backdrop', me); set_mat(sweep, M['sweep']); link(sweep, 'Studio')
for poly in me.polygons:
    poly.use_smooth = True
CONTEXT = [o.name for o in bpy.data.collections['Context'].objects] + [o.name for o in bpy.data.collections['Mounting'].objects]
STUDIO_HIDE = CONTEXT + ['Pi_power_microUSB']
GREY = (0.80, 0.78, 0.74)
CAMS = dict(
    desk=(camera('Cam desk', (-0.62, -0.30, 0.10), (0.0, -0.03, 0.03), 40), ['Backdrop'], 'Lights room', None),
    studio=(camera('Cam studio', (-0.34, -0.26, -0.08), (0.012, -0.022, -0.004), 70), STUDIO_HIDE, 'Lights studio', GREY),
    front=(camera('Cam front', (-0.55, -0.0175, -0.02), (0.0, -0.0175, 0.0), 85), STUDIO_HIDE, 'Lights studio', GREY),
    bottom=(camera('Cam bottom', (-0.10, -0.15, -0.30), (0.012, -0.03, -0.04), 70), STUDIO_HIDE, 'Lights studio', GREY),
    inside=(camera('Cam inside (back plate hidden)', (0.33, -0.16, 0.10), (0.015, -0.03, -0.005), 55), STUDIO_HIDE + ['Back_Plate', 'Backdrop'], 'Lights studio', GREY),
    drum=(camera('Cam drum (back plate hidden)', (0.10, -0.03, 0.05), (0.016, -0.094, -0.022), 60), STUDIO_HIDE + ['Back_Plate', 'Backdrop'], 'Lights studio', GREY),
    camera_end=(camera('Cam camera end', (-0.22, -0.30, -0.10), (0.0, -0.09, -0.012), 85), STUDIO_HIDE, 'Lights studio', GREY),
)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(HERE, 'desk_hub_v2.blend'))
print('saved blend')
if DO_RENDER:
    os.makedirs(os.path.join(HERE, 'renders'), exist_ok=True)
    bg = world.node_tree.nodes['Background']
    for v in VIEWS:
        cam, hide, lights, backdrop = CAMS[v]
        for o in bpy.data.objects:
            o.hide_render = o.name in hide
        for cn in ('Lights studio', 'Lights room'):
            for o in bpy.data.collections[cn].objects:
                o.hide_render = cn != lights
        bg.inputs['Color'].default_value = (0.02, 0.021, 0.024, 1)
        bg.inputs['Strength'].default_value = 1.0
        scene.camera = cam
        scene.render.filepath = os.path.join(HERE, 'renders', '%s_%s.png' % (v, VARIANT))
        bpy.ops.render.render(write_still=True)
        print('rendered', scene.render.filepath)
