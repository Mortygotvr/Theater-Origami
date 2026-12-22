"""Headless test of Theater Origami's vector avatars: an SVG face laid out as
in Inkscape (layers, groups, transforms, a rounded rectangle, an arc, fills
and lines) through Load SVG, Auto Rig (bones, ARKit shapes guessed from the
names), a shape edited by moving points, a second Auto Rig that keeps it,
and Export GLB: meshes with the ARKit shapes and the head's bends, flat
colours, skinned to the bones.

blender --background --python tests/run_vector.py -- <work folder>
"""

import importlib.util
import json
import os
import struct
import sys

import bpy
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args = sys.argv[sys.argv.index("--") + 1:]
work = args[0]
os.makedirs(work, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
spec = importlib.util.spec_from_file_location("theater_origami", os.path.join(ROOT, "__init__.py"), submodule_search_locations=[ROOT])
addon = importlib.util.module_from_spec(spec)
sys.modules["theater_origami"] = addon
spec.loader.exec_module(addon)
addon.register()
vector = sys.modules["theater_origami.vector"]
svg_shapes = sys.modules["theater_origami.svg_shapes"]

# ---- The SVG reader on its own
shapes, notes = svg_shapes.read('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0,0 a10,10 0 1,0 20,0 z" fill="#f00"/>'
                                '<rect x="0" y="0" width="10" height="4" rx="2" style="fill:none;stroke:#00f;stroke-width:2"/>'
                                '<g transform="translate(100,0) scale(2)"><circle r="5" fill="rgb(0,255,0)"/></g>'
                                '<text>hi</text><path d="M0 0L5 5" stroke="none" fill="#000"/></svg>')
assert len(shapes) == 3, [s.labels for s in shapes]
arc = shapes[0]
x0, y0, x1, y1 = arc.box()
assert abs(x0) < 1e-6 and abs(x1 - 20) < 1e-6 and abs(y1 - 10) < 1e-3, arc.box()   # the half circle below (sweep 0)
assert arc.fill == (1.0, 0.0, 0.0, 1.0) and arc.subpaths[0][1]
assert shapes[1].fill is None and shapes[1].stroke[2] == 1.0 and shapes[1].width == 2
assert abs(shapes[2].box()[0] - 90) < 1e-6 and abs(shapes[2].box()[2] - 110) < 1e-6, shapes[2].box()
assert any("text" in n for n in notes), notes
print("svg reader OK")

# ---- A face, as Inkscape would save it
INK = 'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"'


def eye(side, cx):
    return f'''
  <g inkscape:label="eye_{side}" id="g{cx}">
    <ellipse inkscape:label="white" cx="{cx}" cy="400" rx="60" ry="45" fill="#ffffff"/>
    <circle inkscape:label="iris" cx="{cx}" cy="405" r="28" fill="#3a6fd8"/>
    <path inkscape:label="lash" d="M{cx - 70},395 C{cx - 40},340 {cx + 40},340 {cx + 70},395" style="fill:none;stroke:#222;stroke-width:9"/>
  </g>'''


def brow(side, cx):
    return f'<path inkscape:label="brow_{side}" d="M{cx - 55},310 Q{cx},285 {cx + 55},305" fill="none" stroke="#5a3a20" stroke-width="12"/>'


svg = f'''<svg xmlns="http://www.w3.org/2000/svg" {INK} viewBox="0 0 1000 1000" width="1000" height="1000">
  <g inkscape:groupmode="layer" inkscape:label="background"><rect width="1000" height="1000" fill="#eeeeee"/></g>
  <g inkscape:groupmode="layer" inkscape:label="hair_back"><path d="M200,450 C200,100 800,100 800,450 L820,800 L180,800 Z" fill="#6b3fa0"/></g>
  <g inkscape:groupmode="layer" inkscape:label="head">
    <path inkscape:label="face" d="M250,420 C250,150 750,150 750,420 C750,700 600,800 500,800 C400,800 250,700 250,420 Z"
          style="fill:#ffe0c8;stroke:#3b2a20;stroke-width:6"/>
    {eye("R", 380)}{eye("L", 620)}
    {brow("R", 380)}{brow("L", 620)}
    <path inkscape:label="nose" d="M495,500 l10,30" fill="none" stroke="#c08870" stroke-width="5"/>
    <path inkscape:label="mouth" transform="translate(500,620)" d="M-70,0 C-30,15 30,15 70,0 C30,30 -30,30 -70,0 Z" fill="#8a2030" stroke="#3b2a20" stroke-width="5"/>
  </g>
  <g inkscape:groupmode="layer" inkscape:label="hair_front"><path d="M250,330 C300,150 700,150 750,330 C650,250 350,250 250,330 Z" fill="#7d4cb8"/></g>
  <g inkscape:groupmode="layer" inkscape:label="hidden one" style="display:none"><circle cx="1" cy="1" r="1"/></g>
</svg>'''
path = os.path.join(work, "face.svg")
with open(path, "w", encoding="utf-8") as f:
    f.write(svg)

ctx = bpy.context
coll, notes = vector.load(ctx, path, 0.5)
curves = vector.curves_of(coll)
names = [o.name for o in curves]
print("curves:", names)
print("notes:", notes)
assert not any("background" in n for n in names), names
assert any("background" in n for n in notes) and any("hidden one" in n for n in notes), notes
# face: fill + line (one curve shared), eyes 3 + 3, brows, nose, mouth fill + line, hair x2
assert len(curves) == 2 + 6 + 2 + 1 + 2 + 2, len(curves)
face_fill = next(o for o in curves if o.name.endswith(" face"))
face_line = next(o for o in curves if o.name.endswith(" face line"))
assert face_fill.data is face_line.data, "a fill and its line share one curve"
assert face_line.material_slots[0].material.name.startswith("Origami #3b2a20")
assert face_fill.material_slots[0].material.name.startswith("Origami #ffe0c8")
# 0.5 m from the top of the hair to the chin
zs = np.concatenate([vector._world_points(o)[:, 1] for o in curves])
assert abs((zs.max() - zs.min()) - 0.5) < 0.01, zs.max() - zs.min()
# Evaluated: the line is a flat strip of its width, the fill a flat shape
ctx.view_layer.update()
pts, faces = vector._mesh_of(ctx, face_line, 0)
assert faces and len(pts) > 50
S = 0.5 / (800 - 158)   # roughly: the drawing's 642 units -> 0.5 m
print("line OK:", len(pts), "points")

# ---- Auto Rig
arm, made, notes = vector.auto_rig(ctx, coll)
print("bones:", len(arm.data.bones), "made:", made, "notes:", notes)
for b in ("Hips", "Head", "iris_L", "iris_R"):
    assert b in arm.data.bones, b
for k in ("jawOpen", "mouthSmileLeft", "mouthSmileRight", "eyeBlinkLeft", "eyeBlinkRight", "browInnerUp", "browDownLeft", "cheekPuff"):
    assert k in made, k
mouth = next(o for o in curves if o.name.endswith(" mouth"))
lash_l = next(o for o in curves if "eye_L lash" in o.name)
lash_r = next(o for o in curves if "eye_R lash" in o.name)
assert "eyeBlinkLeft" in lash_l.data.shape_keys.key_blocks and "eyeBlinkLeft" not in lash_r.data.shape_keys.key_blocks
iris_l = next(o for o in curves if "iris" in o.name and "_L" in o.name)
assert iris_l.parent_bone == "iris_L", iris_l.parent_bone
assert face_fill.parent_bone == "Head", face_fill.parent_bone


def key_z(obj, key):
    kb = obj.data.shape_keys.key_blocks[key]
    return np.array([obj.matrix_world @ p.co for p in kb.data])[:, 2]


def drawn_z(obj, key):
    i = list(obj.data.shape_keys.key_blocks.keys()).index(key)
    pts, _ = vector._mesh_of(ctx, obj, i)
    obj.show_only_shape_key = False
    obj.active_shape_key_index = 0
    return pts[:, 1]


base_z, open_z = drawn_z(mouth, "Basis"), drawn_z(mouth, "jawOpen")
print("mouth: drawn from", base_z.min(), base_z.max(), "-> open", open_z.min(), open_z.max())
assert open_z.min() < base_z.min() - 0.01, (open_z.min(), base_z.min())   # the lower lip goes down
assert abs(open_z.max() - base_z.max()) < 0.004, (open_z.max(), base_z.max())   # the upper one barely
lash_base, lash_closed = key_z(lash_l, "Basis"), key_z(lash_l, "eyeBlinkLeft")
assert lash_closed.max() < lash_base.max() - 0.01, "the lid comes down"
# The sliders drive the shapes
vector.slider(arm, "jawOpen").value = 1.0
assert abs(mouth.data.shape_keys.key_blocks["jawOpen"].value - 1.0) < 1e-6
assert abs(next(o for o in curves if o.name.endswith(" mouth line")).data.shape_keys.key_blocks["jawOpen"].value - 1.0) < 1e-6
vector.slider(arm, "jawOpen").value = 0.0
assert not mouth.data.shape_keys.animation_data, "no drivers"
print("auto rig OK")

# ---- A shape edited by hand (as in edit mode: the points moved), kept by a second Auto Rig
kb = mouth.data.shape_keys.key_blocks["mouthSmileLeft"]
kb.data[0].co.y += 0.03
hand = kb.data[0].co.y
arm2, made2, _ = vector.auto_rig(ctx, coll)
assert arm2 is arm and not made2, made2
assert abs(mouth.data.shape_keys.key_blocks["mouthSmileLeft"].data[0].co.y - hand) < 1e-9, "an edited shape is kept"
# The Edit button: every curve in edit mode on that shape (a new one added
# everywhere, the drawing as it is), then Done
ctx.view_layer.objects.active = mouth
assert bpy.ops.theater_origami.edit_shape(name="tongueOut") == {"FINISHED"}
assert ctx.mode == "EDIT_CURVE", ctx.mode
assert all(o.active_shape_key.name == "tongueOut" for o in curves), [o.active_shape_key.name for o in curves]
assert "tongueOut" in vector.shape_names(coll) and "tongueOut" in arm.data.origami_shapes
assert bpy.ops.theater_origami.edit_done() == {"FINISHED"}
assert ctx.mode == "OBJECT" and all(o.active_shape_key_index == 0 and not o.show_only_shape_key for o in curves)
print("second auto rig OK")

# ---- Export
glb = os.path.join(work, "face.glb")
n, notes = vector.export_vector(ctx, arm, glb)
print("exported", n, "parts; notes:", notes)
assert not notes, notes
assert not [o for o in bpy.data.objects if o.type == "MESH"], "the export's meshes are cleaned up"
with open(glb, "rb") as f:
    data = f.read()
length = struct.unpack_from("<I", data, 12)[0]
gltf = json.loads(data[20:20 + length])
meshes = gltf["meshes"]
targets = {}
for m in meshes:
    for nm in m.get("extras", {}).get("targetNames", []):
        targets[nm] = targets.get(nm, 0) + 1
print("targets:", targets)
for k in ("jawOpen", "mouthSmileLeft", "eyeBlinkLeft", "eyeBlinkRight", "browInnerUp", "headTurnLeft", "headTurnUp"):
    assert k in targets, k
assert targets["eyeBlinkLeft"] == 3, "the lash, the white and the iris close"
assert "tongueOut" not in targets, "a shape that moves nothing isn't exported"
assert gltf.get("skins"), "skinned"
bones = {gltf["nodes"][j]["name"] for j in gltf["skins"][0]["joints"]}
assert {"Head", "iris_L", "Hips"} <= bones, bones
mats = gltf["materials"]
assert all(m.get("emissiveFactor") for m in mats), mats
assert all(m["pbrMetallicRoughness"].get("baseColorFactor", [1])[0] == 0 for m in mats), "unlit look: black lit colour"
# The parts in order, back to front (the GLB draws them so)
nodes = [nd["name"] for nd in gltf["nodes"] if "mesh" in nd]
assert nodes == sorted(nodes), nodes
assert len(nodes) == n
# Every shape starts at 0 in the GLB (Puppet and any viewer show the drawing as drawn)
for m in gltf["meshes"]:
    assert not any(m.get("weights", [])), (m["name"], m.get("weights"))
print("export OK")
print("VECTOR TEST PASSED")
