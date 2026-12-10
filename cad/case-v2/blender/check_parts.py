"""Mesh overlap check in Blender: every printed part against every bought part (and printed parts against each other).
Run: Blender -b desk_hub_v2.blend -P check_parts.py"""
import bpy, json, os
from mathutils.bvhtree import BVHTree
deps = bpy.context.evaluated_depsgraph_get()
PRINTED = ['Case_Body', 'Back_Plate', 'Servo_Bracket', 'Dial_Knob', 'Key_Membrane', 'Camera_Drum', 'Camera_Drum_Lid']
BOUGHT = ['pi3bplus', 'xiao_sense', 'opt4048', 'servo_sc09', 'display_222', 'display_333', 'display_444', 'display_555', 'Cover glass',
          'Encoder body', 'Encoder bushing M7', 'Encoder nut', 'Encoder shaft', 'CC2500 board', 'Camera module', 'Camera lens', 'Joining board']
def tree(name):
    o = bpy.data.objects[name]
    ev = o.evaluated_get(deps)
    me = ev.to_mesh()
    verts = [o.matrix_world @ v.co for v in me.vertices]
    polys = [tuple(p.vertices) for p in me.polygons]
    t = BVHTree.FromPolygons(verts, polys, all_triangles=False)
    ev.to_mesh_clear()
    return t
T = {n: tree(n) for n in PRINTED + BOUGHT if n in bpy.data.objects}
res = {}
names = list(T)
for i, a in enumerate(PRINTED):
    for b in names[i + 1:] if a in names else []:
        if a not in T or b not in T or (a in PRINTED and b in PRINTED and False):
            continue
        n = len(T[a].overlap(T[b]))
        if n:
            res['%s x %s' % (a, b)] = n
print('OVERLAPS (triangle pairs; 0 listed pairs = clean):')
for k, v in sorted(res.items(), key=lambda kv: -kv[1]):
    print('  %-40s %d' % (k, v))
json.dump(res, open(os.path.join(os.path.dirname(bpy.data.filepath), 'overlap_report.json'), 'w'), indent=1)
