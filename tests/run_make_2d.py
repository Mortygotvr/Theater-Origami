"""Headless test of Theater Origami: Save Template (read back: every layer named
by the standard, nothing drawn), then a simple figure drawn here (a PSD with
the standard's layers, hidden states included) through Make 2D Avatar and
Export GLB; the GLB has the body's bones, spring chains, each part's unlit
blended material, the head's bend shapes, the states as tiles, and its parts
back to front.

blender --background --python tests/run_make_2d.py -- <work folder> [<the figure saved by another program.psd>]

(The second: figure.psd from a first run, opened and saved again by GIMP,
Krita…: it must give the same avatar, its names as the program left them.)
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
make2d = sys.modules["theater_origami.make2d"]
layered = sys.modules["theater_origami.layered"]
psd_write = sys.modules["theater_origami.psd_write"]

# ---- The template: its layers, back to front; nothing drawn in it
template = os.path.join(work, "template.psd")
make2d.write_template(template)
d = layered.read(template)
names = [n.name for n in d.layers]
assert names[1] == "hair_back" and names[-1] == "mark", names
mouth = next(n for n in d.layers if n.name == "mouth")
assert [k.name for k in mouth.children][-1] == "closed" and not mouth.children[-1].hidden
assert all(make2d.read_name(n)[2] or make2d.read_name(n)[3] or make2d.read_name(n)[4] for n in names), "every template name is standard"
try:
    make2d.build(bpy.context, d)
    raise AssertionError("an empty template made an avatar")
except ValueError as e:
    assert "Nothing drawn" in str(e)
print("template ok:", len(names), "layers")

# ---- A simple figure, drawn with shapes (1000 x 1400)
W, H = 1000, 1400
yy, xx = np.mgrid[0:H, 0:W]


def shape(mask, colour):
    """(rgba cropped, x, y) of `mask` filled with `colour`, a dark edge round it."""
    ys, xs = np.nonzero(mask)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    m = mask[y0:y1, x0:x1]
    edge = m & ~(np.roll(m, 3, 0) & np.roll(m, -3, 0) & np.roll(m, 3, 1) & np.roll(m, -3, 1))
    im = np.zeros(m.shape + (4,), np.uint8)
    im[m] = colour + (255,)
    im[edge] = (40, 30, 50, 255)
    return im, int(x0), int(y0)


def ellipse(cx, cy, rx, ry):
    return ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1


def box(x0, y0, x1, y1):
    return (xx >= x0) & (xx < x1) & (yy >= y0) & (yy < y1)


def layer(name, mask, colour, **kw):
    im, x, y = shape(mask, colour)
    return dict(name=name, rgba=im, x=x, y=y, **kw)


def states(name, items):
    """A folder of drawn states, the first showing (on top), the others hidden."""
    kids = [layer(n, m, c, hidden=i > 0) for i, (n, m, c) in enumerate(items)]
    return dict(name=name, folder=kids[::-1])


SKIN, HAIR, CLOTH = (255, 226, 205), (90, 160, 110), (70, 90, 170)
eye = lambda cx: ellipse(cx, 420, 38, 46)
figure = [
    layer("hair_back", ellipse(500, 360, 250, 260), HAIR),
    layer("hair_tail_R", box(230, 330, 300, 760), HAIR),
    layer("hair_tail_L", box(700, 330, 770, 760), HAIR),
    layer("leg_R", box(430, 980, 485, 1380), SKIN),
    layer("leg_L", box(515, 980, 570, 1380), SKIN),
    layer("arm_R", box(320, 690, 370, 1010), SKIN),
    layer("arm_L", box(630, 690, 680, 1010), SKIN),
    layer("neck", box(470, 560, 530, 650), SKIN),
    layer("body", box(380, 640, 620, 900), CLOTH),
    layer("skirt", box(370, 880, 630, 1000), (200, 70, 80)),
    layer("eye_white", eye(420) | eye(580), (255, 255, 255)),
    layer("iris_R", ellipse(420, 425, 22, 30), (120, 80, 30)),
    layer("iris_L", ellipse(580, 425, 22, 30), (120, 80, 30)),
    layer("face", ellipse(500, 420, 200, 180) & ~eye(420) & ~eye(580), SKIN),
    states("eye_R", [("open", box(380, 372, 460, 380), (30, 30, 40)), ("closed", eye(420), SKIN)]),
    states("eye_L", [("open", box(540, 372, 620, 380), (30, 30, 40)), ("closed", eye(580), SKIN)]),
    states("mouth", [("closed", box(470, 510, 530, 516), (60, 30, 40)), ("open", ellipse(500, 515, 28, 20), (120, 40, 60)),
                     ("o", ellipse(500, 515, 12, 14), (120, 40, 60))]),
    layer("blush", ellipse(400, 480, 30, 12) | ellipse(600, 480, 30, 12), (255, 150, 160)),
    layer("hair_front", ellipse(500, 290, 210, 90), HAIR),
    dict(name="mark", folder=[dict(name="none", rgba=np.zeros((0, 0, 4), np.uint8))]
         + [layer(n, m, c, hidden=True) for n, m, c in (("heart", ellipse(760, 220, 40, 34), (255, 100, 150)),
                                                        ("angry", box(730, 190, 790, 250), (230, 40, 60)))][::-1]),
    layer("_notes", box(0, 0, 50, 50), (0, 0, 0)),
]
drawn = os.path.join(work, "figure.psd")
psd_write.write(drawn, W, H, figure)

drawing = layered.read(drawn)
arm, notes = make2d.build(bpy.context, drawing, 1.4, "Figure")
print("notes:", notes)
assert not any("isn't a standard name" in n for n in notes), notes
out = os.path.join(work, "figure.glb")
bpy.context.view_layer.objects.active = arm
assert make2d.avatar(bpy.context) is arm
parts = make2d.export_glb(bpy.context, arm, out)

data = open(out, "rb").read()
n = struct.unpack("<I", data[12:16])[0]
doc = json.loads(data[20:20 + n])
nodes = [x["name"] for x in doc["nodes"]]
# Every shape starts at 0 (the drawing as drawn, not bent)
for m in doc["meshes"]:
    assert not any(m.get("weights", [])), (m["name"], m.get("weights"))
for b in ("Hips", "Spine2", "Neck", "Head", "LeftArm", "RightHand", "LeftUpLeg", "RightFoot", "iris_L", "iris_R",
          "spring_hair_1_0", "spring_hair_2_end"):
    assert b in nodes, (b, nodes)
roots = [x for x in doc["nodes"] if x["name"].startswith("spring_") and x["name"].endswith("_0")]
assert len(roots) == 2 and all("spring_stiffness" in x.get("extras", {}) for x in roots), roots
mats = {m["name"]: m for m in doc["materials"]}
for m in ("face", "mouth", "eye_L", "eye_R", "blush", "mark", "hair_front", "body"):
    assert m in mats, (m, list(mats))
    assert mats[m]["alphaMode"] == "BLEND" and mats[m]["pbrMetallicRoughness"]["baseColorFactor"][:3] == [0, 0, 0] and "emissiveTexture" in mats[m], mats[m]
assert "_notes" not in mats
holder = next(x for x in doc["nodes"] if "theater_tiles" in x.get("extras", {}))
tiles = holder["extras"]["theater_tiles"]
tiles = json.loads(tiles) if isinstance(tiles, str) else tiles
for t in ("mouth_closed", "mouth_open", "mouth_o", "eye_L_open", "eye_L_closed", "eye_R_closed", "mark_none", "mark_heart", "mark_angry"):
    assert t in tiles, (t, sorted(tiles))
assert tiles["mouth_open"]["binds"][0]["material"] == "mouth"
assert tiles["mouth_closed"]["binds"][0]["offset"] == [0.0, 0.0], "the drawing at rest is the first"
shapes = set()
for mesh in doc["meshes"]:
    shapes |= set(mesh.get("extras", {}).get("targetNames", []))
assert {"headTurnLeft", "headTurnRight", "headTurnUp", "headTurnDown"} <= shapes, shapes
order = [x["name"] for x in doc["nodes"] if "mesh" in x]
assert order == sorted(order) and len(order) == parts, order
print("ok:", parts, "parts,", len([x for x in nodes if x.startswith("spring_")]), "spring bones,", len(tiles), "tiles")

# Names as other programs leave them
assert make2d.clean("closed #2") == "closed" and make2d.read_name("Eye L #1")[:2] == ("eye", "L")
if len(args) > 1:
    again, notes = make2d.build(bpy.context, layered.read(args[1]), 1.4, "Again")
    assert not any("isn't a standard name" in n for n in notes), notes
    got = make2d.tiles.stored(again)
    assert sorted(got) == sorted(tiles), (sorted(got), sorted(tiles))
    assert len([o for o in again.children if o.type == "MESH"]) == parts
    print("ok:", os.path.basename(args[1]), "gives the same avatar")
