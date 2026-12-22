"""Vector avatars: an SVG's shapes kept as curves (fills and lines), bones from
Auto Rig, and ARKit shapes made by moving the curves' own points. Exported
as meshes with the same shapes: Puppet's tracking drives them by their ARKit
names, no script needed.

The fill and the line of one SVG shape share one curve: a shape moves both.
"""

import json
import math

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import svg_shapes
from .make2d import (Part, Plan, SIDED, _bends, _weights, clean, depth_of, export_glb, make_bones, read_name, skin)

VECTOR = "theater_origami_vector"   # on the collection and the armature
REPORT = "Theater Origami report"

ARKIT = [
    "eyeBlinkLeft", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft", "eyeSquintLeft", "eyeWideLeft",
    "eyeBlinkRight", "eyeLookDownRight", "eyeLookInRight", "eyeLookOutRight", "eyeLookUpRight", "eyeSquintRight", "eyeWideRight",
    "jawForward", "jawLeft", "jawRight", "jawOpen",
    "mouthClose", "mouthFunnel", "mouthPucker", "mouthLeft", "mouthRight",
    "mouthSmileLeft", "mouthSmileRight", "mouthFrownLeft", "mouthFrownRight", "mouthDimpleLeft", "mouthDimpleRight",
    "mouthStretchLeft", "mouthStretchRight", "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
    "mouthPressLeft", "mouthPressRight", "mouthLowerDownLeft", "mouthLowerDownRight", "mouthUpperUpLeft", "mouthUpperUpRight",
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "noseSneerLeft", "noseSneerRight", "tongueOut",
]


# ---------------------------------------------------------------------------
# What a shape is, from its names (the SVG's groups, then its own)

def identify(labels):
    """(base, side, role, kind): the innermost standard name wins; the side
    from the innermost name that has one."""
    side = ""
    for lab in reversed(labels):
        if lab:
            s = read_name(lab)[1]
            if s:
                side = s
                break
    for lab in reversed(labels):
        if not lab:
            continue
        base, _, role, kind, _ = read_name(lab)
        if role or kind:
            return base, side, role, kind
    own = next((clean(l) for l in reversed(labels) if l), "")
    return own or "shape", side, "extra", ""


FEATURES = [("mouth", ("mouth", "lip", "teeth", "tooth", "tongue")),
            ("brow", ("eyebrow", "brow")),
            ("eye", ("eye", "iris", "pupil", "lid", "lash", "sclera", "white")),
            ("nose", ("nose",)),
            ("face", ("face", "chin", "jaw", "cheek", "skin", "head"))]
BALL = ("white", "sclera", "iris", "pupil", "highlight", "shine", "ball", "catchlight")
LOWER = ("lower", "bottom", "under")


def _word(n, words):
    return any(n == w or n.startswith(w) for w in words)


def feature(labels):
    """(feature, part of it): which part of the face a shape is ('mouth',
    'eye', 'brow', 'nose', 'face' or ''), and for an eye: 'ball', 'lower'
    or 'upper'."""
    read = [read_name(l) for l in labels if l]
    names = [r[0] for r in read]
    for i in range(len(names) - 1, -1, -1):
        n = names[i]
        for feat, words in FEATURES:
            if _word(n, words):
                if feat == "eye":
                    inner = names[i:]
                    if any(any(w in m for w in BALL) for m in inner):
                        return feat, "ball"
                    if any(any(w in m for w in LOWER) for m in inner):
                        return feat, "lower"
                    return feat, "upper"
                return feat, ""
        if read[i][2] or read[i][3]:
            return "", ""   # a known part that isn't on the face (hair, body…)
    return "", ""


def labels_of(obj):
    try:
        return json.loads(obj.get("origami_labels", "[]"))
    except (TypeError, ValueError):
        return []


# ---------------------------------------------------------------------------
# Materials and the curves' looks (geometry nodes: a fill, a line)

def flat_material(rgba):
    r, g, b, a = rgba
    name = "Origami #%02x%02x%02x" % tuple(int(round(max(0, min(1, c)) * 255)) for c in (r, g, b))
    if a < .999:
        name += f" {a:.2f}"
    mat = bpy.data.materials.get(name)
    if mat:
        return mat
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    # Its own colour whatever the light (Puppet's 2D look): black lit colour, the colour as emission
    lin = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in (r, g, b)]
    bsdf.inputs["Base Color"].default_value = (0, 0, 0, 1)
    bsdf.inputs["Emission Color"].default_value = (*lin, 1)
    bsdf.inputs["Emission Strength"].default_value = 1.0
    bsdf.inputs["Roughness"].default_value = 1.0
    bsdf.inputs["Alpha"].default_value = a
    mat.diffuse_color = (*lin, a)
    if a < .999:
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED"
        else:
            mat.blend_method = "BLEND"
    mat.use_backface_culling = False
    return mat


def _group(kind):
    name = f"Theater Origami {kind}"
    g = bpy.data.node_groups.get(name)
    if g:
        return g
    g = bpy.data.node_groups.new(name, "GeometryNodeTree")
    g.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    i, o = g.nodes.new("NodeGroupInput"), g.nodes.new("NodeGroupOutput")
    i.location, o.location = (-600, 0), (400, 0)
    if kind == "fill":
        f = g.nodes.new("GeometryNodeFillCurve")
        g.links.new(i.outputs[0], f.inputs["Curve"])
        g.links.new(f.outputs[0], o.inputs[0])
        return g
    g.interface.new_socket("Width", in_out="INPUT", socket_type="NodeSocketFloat").default_value = .005
    normal = g.nodes.new("GeometryNodeSetCurveNormal")
    try:
        normal.inputs["Mode"].default_value = "Z Up"
    except (KeyError, TypeError):
        normal.mode = "Z_UP"
    line = g.nodes.new("GeometryNodeCurvePrimitiveLine")
    plus, minus = g.nodes.new("ShaderNodeCombineXYZ"), g.nodes.new("ShaderNodeCombineXYZ")
    half, neg = g.nodes.new("ShaderNodeMath"), g.nodes.new("ShaderNodeMath")
    half.operation = neg.operation = "MULTIPLY"
    half.inputs[1].default_value, neg.inputs[1].default_value = .5, -.5
    g.links.new(i.outputs["Width"], half.inputs[0])
    g.links.new(i.outputs["Width"], neg.inputs[0])
    g.links.new(neg.outputs[0], minus.inputs[0])
    g.links.new(half.outputs[0], plus.inputs[0])
    g.links.new(minus.outputs[0], line.inputs["Start"])
    g.links.new(plus.outputs[0], line.inputs["End"])
    tube = g.nodes.new("GeometryNodeCurveToMesh")
    g.links.new(i.outputs[0], normal.inputs["Curve"])
    g.links.new(normal.outputs[0], tube.inputs["Curve"])
    g.links.new(line.outputs[0], tube.inputs["Profile Curve"])
    g.links.new(tube.outputs[0], o.inputs[0])
    return g


def _look(obj, kind, width, mat):
    mod = obj.modifiers.new("Theater Origami " + kind, "NODES")
    mod.node_group = _group(kind)
    if kind == "line":
        key = next(s.identifier for s in mod.node_group.interface.items_tree
                   if getattr(s, "in_out", "") == "INPUT" and s.name == "Width")
        mod[key] = float(width)
    if not obj.data.materials:
        obj.data.materials.append(mat)
    slot = obj.material_slots[0]
    slot.link = "OBJECT"
    slot.material = mat


# ---------------------------------------------------------------------------
# Load SVG

def _parts_of_shapes(shapes):
    parts = []
    for s in shapes:
        base, side, role, kind = identify(s.labels)
        pts = np.array(s.samples(), np.float64)
        parts.append(Part(s.name or base, base, side, role, kind, [], s.order, pts=pts))
    return parts


def _sides(parts):
    face = [q for q in parts if q.role == "face"] or parts
    cx = (min(q.box[0] for q in face) + max(q.box[2] for q in face)) / 2
    for p in parts:
        if p.role in SIDED and not p.side:
            p.side = "L" if p.centre[0] > cx else "R"
    return cx


def load(context, path, height=1.5, name=None):
    """The SVG's shapes as curves in a new collection. Returns (collection, notes)."""
    shapes, notes = svg_shapes.read(path)
    keep, skipped = [], []
    for s in shapes:
        if any(lab and read_name(lab)[4] for lab in s.labels):
            skipped.append(next((l for l in s.labels if l and read_name(l)[4]), "?"))
            continue
        keep.append(s)
    if skipped:
        notes.append("guides and backgrounds left out: " + ", ".join(sorted(set(skipped))[:8]))
    if not keep:
        raise ValueError("Nothing drawn in the SVG (every shape hidden, a guide, or text)")
    for i, s in enumerate(keep):
        s.order = i
    parts = _parts_of_shapes(keep)
    _sides(parts)
    plan = Plan(parts, height)
    S = plan.scale
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    import os
    name = name or os.path.splitext(os.path.basename(path))[0] or "Vector avatar"
    coll = bpy.data.collections.new(name)
    context.scene.collection.children.link(coll)
    coll[VECTOR] = True
    order = 0
    turn = Matrix.Rotation(math.pi / 2, 4, "X")
    for s, p in zip(keep, parts):
        label = p.base + (f"_{p.side}" if p.side and not p.base.endswith(("_l", "_r")) else "")
        if s.name and clean(s.name) != p.base and read_name(s.name)[2] == "":
            label = f"{label} {clean(s.name)}"
        cu = bpy.data.curves.new(label, "CURVE")
        cu.dimensions = "2D"
        cu.resolution_u = 12
        for pts, closed in s.subpaths:
            local = [((x - plan.cx) * S, (plan.bottom - y) * S) for x, y in pts]
            n = (len(local) - 1) // 3
            if n < 1:
                continue
            anchors = [local[3 * k] for k in range(n + 1)]
            if closed and math.dist(anchors[-1], anchors[0]) < 1e-6 * max(1.0, S):
                count = n
            else:
                closed = False
                count = n + 1
            sp = cu.splines.new("BEZIER")
            sp.bezier_points.add(count - 1)
            for k, bp in enumerate(sp.bezier_points):
                co = anchors[k]
                right = local[3 * k + 1] if k < n else (2 * co[0] - local[3 * k - 1][0], 2 * co[1] - local[3 * k - 1][1])
                if k > 0:
                    left = local[3 * k - 1]
                elif closed:
                    left = local[3 * n - 1]
                else:
                    left = (2 * co[0] - right[0], 2 * co[1] - right[1])
                bp.handle_left_type = bp.handle_right_type = "FREE"
                bp.co = (*co, 0)
                bp.handle_left = (*left, 0)
                bp.handle_right = (*right, 0)
            sp.use_cyclic_u = closed
        if not cu.splines:
            bpy.data.curves.remove(cu)
            continue
        for kind, rgba in (("fill", s.fill), ("line", s.stroke)):
            if rgba is None:
                continue
            obj = bpy.data.objects.new(f"{order:03d} {label}" + (" line" if kind == "line" else ""), cu)
            coll.objects.link(obj)
            obj.matrix_world = Matrix.Translation((0, -order * .002, 0)) @ turn
            obj["origami_labels"] = json.dumps(s.labels)
            obj["origami_kind"] = kind
            obj["origami_order"] = order
            _look(obj, kind, s.width * S, flat_material(rgba))
            order += 1
    return coll, notes


# ---------------------------------------------------------------------------
# The vector set: its collection, its curves, its armature

def curves_of(coll):
    objs = [o for o in coll.all_objects if o.type == "CURVE" and "origami_labels" in o]
    return sorted(objs, key=lambda o: o.get("origami_order", 0))


def vector_collection(context):
    obj = context.active_object
    if obj is not None:
        top = obj
        while top.parent is not None:
            top = top.parent
        for o in (obj, top):
            for c in o.users_collection:
                if c.get(VECTOR):
                    return c
    found = [c for c in bpy.data.collections if c.get(VECTOR) and curves_of(c)]
    return found[0] if len(found) == 1 else None


def armature_of(coll):
    return next((o for o in coll.objects if o.type == "ARMATURE" and o.get(VECTOR)), None)


def _world_points(obj):
    """The curve's points (anchors, handles and points on the way), world x, z."""
    mw = obj.matrix_world
    pts = []
    for sp in obj.data.splines:
        bps = list(sp.bezier_points)
        for k, bp in enumerate(bps):
            pts.append(bp.co)
            nxt = bps[(k + 1) % len(bps)] if (k + 1 < len(bps) or sp.use_cyclic_u) else None
            if nxt is not None:
                p0, c1, c2, p1 = bp.co, bp.handle_right, nxt.handle_left, nxt.co
                for t in (.25, .5, .75):
                    u = 1 - t
                    pts.append(p0 * u ** 3 + c1 * 3 * u * u * t + c2 * 3 * u * t * t + p1 * t ** 3)
    w = np.array([tuple(mw @ Vector((p[0], p[1], 0))) for p in pts], np.float64).reshape(-1, 3)
    return w[:, [0, 2]]


class VPlan(Plan):
    """The plan in Blender's own metres: points are (x, -z)."""

    def __init__(self, parts):
        super().__init__(parts, 1.0)
        self.scale = 1.0

    def metres(self, px, py, depth=0.0):
        return (float(px), -float(depth), -float(py))


def _parts(objs):
    parts = []
    for o in objs:
        base, side, role, kind = identify(labels_of(o))
        xz = _world_points(o)
        pts = np.stack([xz[:, 0], -xz[:, 1]], 1)
        p = Part(o.name, base, side, role, kind, [], int(o.get("origami_order", 0)), pts=pts)
        p.obj = o
        parts.append(p)
    _sides(parts)
    return parts


# ---------------------------------------------------------------------------
# Auto Rig: the bones, and a first guess of each ARKit shape

def _box(pts):
    return pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max()


def _smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


class Face:
    """Where the face's features are (world x, z up)."""

    def __init__(self, infos):
        def union(sel):
            pts = [i["pts"] for i in infos if sel(i)]
            return _box(np.concatenate(pts)) if pts else None
        self.face = union(lambda i: i["feat"] == "face") or union(lambda i: i["feat"]) or union(lambda i: True)
        x0, z0, x1, z1 = self.face
        self.fcx, self.fcz, self.F = (x0 + x1) / 2, (z0 + z1) / 2, max(x1 - x0, 1e-6)
        self.mouth = union(lambda i: i["feat"] == "mouth")
        self.mouth_mid = None
        if self.mouth is not None:
            # The line between the lips, across the mouth: the middle of what's drawn at each x
            pts = np.concatenate([i["pts"] for i in infos if i["feat"] == "mouth"])
            edges = np.linspace(self.mouth[0], self.mouth[2], 25)
            centres, mids = [], []
            for a, b in zip(edges, edges[1:]):
                sel = pts[(pts[:, 0] >= a) & (pts[:, 0] <= b)]
                if len(sel):
                    centres.append((a + b) / 2)
                    mids.append((sel[:, 1].min() + sel[:, 1].max()) / 2)
            if centres:
                c, m = np.array(centres), np.array(mids)
                self.mouth_mid = lambda x, c=c, m=m: np.interp(x, c, m)
        self.nose = union(lambda i: i["feat"] == "nose")
        self.eye = {s: union(lambda i, s=s: i["feat"] == "eye" and i["side"] == s) for s in "LR"}
        self.brow = {s: union(lambda i, s=s: i["feat"] == "brow" and i["side"] == s) for s in "LR"}


SIGN = {"L": 1.0, "R": -1.0}   # her left is the picture's right: +x


def guesses(info, face):
    """{ARKit name: moves [n, 2] (x, z)} for this shape's points."""
    P = info["key_pts"]
    x, z = P[:, 0], P[:, 1]
    feat, sub, side = info["feat"], info["sub"], info["side"]
    out = {}
    zero = np.zeros_like(x)

    def put(name, dx, dz):
        d = np.stack([dx + zero, dz + zero], 1)
        if np.abs(d).max() > 1e-7:
            out[name] = out.get(name, 0) + d
    if face.mouth is not None and feat in ("mouth", "face"):
        x0, z0, x1, z1 = face.mouth
        mx, mz, mw = (x0 + x1) / 2, (z0 + z1) / 2, max((x1 - x0) / 2, 1e-6)
        mh = max((z1 - z0) / 2, .15 * mw)
        u = np.clip((x - mx) / mw, -1.3, 1.3)
        bell = np.clip(1 - u ** 2, 0, 1)
        lower = info["lower"] if info.get("lower") is not None else z <= mz + .2 * mh
        upper = ~lower
        if feat == "mouth":
            put("jawOpen", 0, np.where(lower, -.6 * mw * bell, .08 * mw * bell))
            put("mouthFunnel", -(x - mx) * .3, np.where(lower, -.35 * mw * bell, .12 * mw * bell))
            put("mouthPucker", -(x - mx) * .45, -(z - mz) * .15)
            for s in "LR":
                g = SIGN[s]
                corner = np.clip(g * u, 0, 1.3) ** 2
                half = np.clip(.5 + .75 * g * u, 0, 1)
                put(f"mouthSmile{'Left' if s == 'L' else 'Right'}", g * .12 * mw * corner, .3 * mw * corner)
                put(f"mouthFrown{'Left' if s == 'L' else 'Right'}", -g * .02 * mw * corner, -.25 * mw * corner)
                put(f"mouthStretch{'Left' if s == 'L' else 'Right'}", g * .18 * mw * corner, -.06 * mw * corner)
                put(f"mouthDimple{'Left' if s == 'L' else 'Right'}", -g * .06 * mw * corner, .02 * mw * corner)
                put(f"mouth{'Left' if s == 'L' else 'Right'}", g * .3 * mw * np.clip(1 - (u / 1.6) ** 2, 0, 1), 0)
                put(f"mouthUpperUp{'Left' if s == 'L' else 'Right'}", 0, np.where(upper, .15 * mw * half * bell, 0))
                put(f"mouthLowerDown{'Left' if s == 'L' else 'Right'}", 0, np.where(lower, -.2 * mw * half * bell, 0))
                put(f"jaw{'Left' if s == 'L' else 'Right'}", np.where(lower, g * .25 * mw, 0), 0)
        else:   # the chin follows the jaw
            below = _smooth((mz - z) / (1.5 * mw))
            near = np.clip(1 - np.abs(x - mx) / (2.5 * mw), 0, 1)
            put("jawOpen", 0, -.3 * mw * below * near)
            for s in "LR":
                put(f"jaw{'Left' if s == 'L' else 'Right'}", SIGN[s] * .2 * mw * below * near, 0)
    if feat == "eye" and side in "LR" and side and face.eye[side] is not None:
        x0, z0, x1, z1 = face.eye[side]
        ex, ez, ew = (x0 + x1) / 2, (z0 + z1) / 2, max((x1 - x0) / 2, 1e-6)
        eh = max((z1 - z0) / 2, .2 * ew)
        u = np.clip((x - ex) / ew, -1.2, 1.2)
        bell = np.clip(1 - u ** 2, 0, 1)
        S = "Left" if side == "L" else "Right"
        # Closed: a line a little under the middle, curving down like a smile
        zc = ez - .25 * eh - .15 * eh * bell
        if sub == "ball":
            put(f"eyeBlink{S}", 0, zc - z)
            put(f"eyeSquint{S}", 0, np.where(z < ez, .25 * eh * bell, -.05 * eh * bell))
        elif sub == "lower":
            put(f"eyeBlink{S}", 0, .3 * (zc - z))
            put(f"eyeSquint{S}", 0, .3 * eh * bell)
            put(f"cheekSquint{S}", 0, .15 * eh * bell)
        else:
            put(f"eyeBlink{S}", 0, np.where(z > zc, zc - z, .3 * (zc - z)))
            put(f"eyeWide{S}", 0, np.where(z > ez, .3 * eh * bell, 0))
            put(f"eyeSquint{S}", 0, np.where(z > ez, -.08 * eh * bell, .3 * eh * bell))
            put(f"cheekSquint{S}", 0, np.where(z < ez, .15 * eh * bell, 0))
    if feat == "brow" and side and face.brow.get(side) is not None:
        x0, z0, x1, z1 = face.brow[side]
        inner = x0 if side == "L" else x1
        t = np.clip(1 - np.abs(x - inner) / max(x1 - x0, 1e-6), 0, 1)
        G = .06 * face.F
        S = "Left" if side == "L" else "Right"
        put("browInnerUp", 0, G * t)
        put(f"browDown{S}", -SIGN[side] * .2 * G * t, -G * (.4 + .6 * t) * .8)
        put(f"browOuterUp{S}", 0, G * (1 - t))
    if feat == "face" and face.eye["L"] is not None and face.mouth is not None:
        eyes = [b for b in face.eye.values() if b is not None]
        ez = np.mean([(b[1] + b[3]) / 2 for b in eyes])
        cz = (ez + (face.mouth[1] + face.mouth[3]) / 2) / 2
        dist = np.clip(np.abs(x - face.fcx) / (.5 * face.F), 0, 1)
        put("cheekPuff", np.sign(x - face.fcx) * .035 * face.F * np.exp(-((z - cz) / (.18 * face.F)) ** 2) * dist, 0)
    if feat == "nose" and face.nose is not None:
        x0, z0, x1, z1 = face.nose
        nx, nw = (x0 + x1) / 2, max((x1 - x0) / 2, 1e-6)
        for s in "LR":
            put(f"noseSneer{'Left' if s == 'L' else 'Right'}", 0, .03 * face.F * np.clip(.5 + .5 * SIGN[s] * (x - nx) / nw, 0, 1))
    return out


def _key_points(obj):
    """Every point of the curve's shapes as (anchor, left, right) per Bézier
    point, world x, z: [n * 3, 2]."""
    mw = obj.matrix_world
    pts = []
    for sp in obj.data.splines:
        for bp in sp.bezier_points:
            for v in (bp.co, bp.handle_left, bp.handle_right):
                w = mw @ Vector((v[0], v[1], 0))
                pts.append((w[0], w[2]))
    return np.array(pts, np.float64).reshape(-1, 2)


def _lower_lip(obj, mid, eps):
    """For each of _key_points' points: on the lower lip? A handle goes with
    its piece of curve, the piece by where its middle is."""
    mw = obj.matrix_world

    def world(v):
        w = mw @ Vector((v[0], v[1], 0))
        return w[0], w[2]

    def below(v):
        x, z = world(v)
        return z <= float(mid(x)) + eps
    out = []
    for sp in obj.data.splines:
        bps = list(sp.bezier_points)
        n = len(bps)

        def piece(k):
            if sp.use_cyclic_u:
                k %= n
            elif k < 0 or k >= n - 1:
                return None
            p0, c1, c2, p1 = bps[k].co, bps[k].handle_right, bps[(k + 1) % n].handle_left, bps[(k + 1) % n].co
            return below((p0 + 3 * c1 + 3 * c2 + p1) / 8)
        for k, bp in enumerate(bps):
            own = below(bp.co)
            left, right = piece(k - 1), piece(k)
            out.extend([own, own if left is None else left, own if right is None else right])
    return np.array(out, bool)


def ensure_key(obj, name, arm):
    """The shape on this curve (made from the drawing when new), its slider."""
    cu = obj.data
    if cu.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    kb = cu.shape_keys.key_blocks.get(name)
    if kb is None:
        kb = obj.shape_key_add(name=name, from_mix=False)
    link_slider(arm, cu, name)
    return kb


# The sliders: one per shape on the armature, setting it on every curve
# (no drivers: nothing of it goes in the GLB)

def _set_shape(item, context):
    for o in bpy.data.objects:
        if o.type == "ARMATURE" and o.data == item.id_data and o.get(VECTOR):
            for coll in o.users_collection:
                for c in curves_of(coll):
                    keys = c.data.shape_keys
                    kb = keys.key_blocks.get(item.name) if keys else None
                    if kb is not None:
                        kb.value = item.value


class ORIGAMI_PG_shape(bpy.types.PropertyGroup):
    value: bpy.props.FloatProperty(name="Value", min=0.0, max=1.0, update=_set_shape)


def slider(arm, name):
    items = arm.data.origami_shapes
    item = items.get(name)
    if item is None:
        item = items.add()
        item.name = name
    return item


def link_slider(arm, cu, name):
    item = slider(arm, name)
    kb = cu.shape_keys.key_blocks.get(name) if cu.shape_keys else None
    if kb is not None:
        kb.value = item.value


def _infos(objs):
    infos = []
    for o in objs:
        labels = labels_of(o)
        feat, sub = feature(labels)
        _, side, _, _ = identify(labels)
        infos.append(dict(obj=o, feat=feat, sub=sub, side=side, pts=_world_points(o)))
    if infos:
        f = Face(infos)
        for i in infos:
            if i["feat"] in ("eye", "brow", "nose", "mouth") and not i["side"]:
                cx = (i["pts"][:, 0].min() + i["pts"][:, 0].max()) / 2
                i["side"] = "L" if cx > f.fcx else "R"
    return infos


def auto_rig(context, coll):
    """Bones for the vector avatar (made again when there are some) and the
    ARKit shapes it doesn't have yet. Shapes already made are kept as they
    are. Returns (armature, shapes made, notes)."""
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    objs = curves_of(coll)
    if not objs:
        raise ValueError("No curves from an SVG here: Load SVG first")
    notes = []
    arm = armature_of(coll)
    # Unparented while the bones are made again (they stay where they are)
    for o in objs:
        if o.parent is not None:
            mw = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = mw
    parts = _parts(objs)
    plan = VPlan(parts)
    if not any(p.role == "face" for p in parts):
        notes.append("no shape called 'face': the head's place is guessed from the head's other shapes")
    if arm is None:
        arm = bpy.data.objects.new(coll.name, bpy.data.armatures.new(coll.name))
        coll.objects.link(arm)
        arm[VECTOR] = True
    make_bones(context, arm, plan)
    context.view_layer.update()
    # Each curve on its bone (to try poses in Blender; the GLB gets real weights)
    for p in parts:
        o = p.obj
        if p.role == "spring":
            bone = next(c[2] for c in plan.chains if c[0] == p.chain)
        else:
            w = _weights(plan, p, np.array([p.centre]))[0] or {"Head": 1}
            bone = max(w, key=w.get)
        mw = o.matrix_world.copy()
        o.parent = arm
        o.parent_type = "BONE"
        o.parent_bone = bone
        context.view_layer.update()
        o.matrix_world = mw
    context.view_layer.update()
    # The shapes
    infos = _infos(objs)
    face = Face(infos)
    made = set()
    done = set()
    for info in infos:
        o = info["obj"]
        if o.data in done:     # a fill and its line share their curve
            continue
        done.add(o.data)
        info["key_pts"] = _key_points(o)
        if info["feat"] == "mouth" and face.mouth_mid is not None:
            info["lower"] = _lower_lip(o, face.mouth_mid, .02 * (face.mouth[2] - face.mouth[0]))
        moves = guesses(info, face)
        if not moves:
            continue
        have = set(o.data.shape_keys.key_blocks.keys()) if o.data.shape_keys else set()
        inv = o.matrix_world.inverted().to_3x3()
        base = []
        for sp in o.data.splines:
            for bp in sp.bezier_points:
                base.extend([bp.co.copy(), bp.handle_left.copy(), bp.handle_right.copy()])
        for name, d in moves.items():
            if name in have:
                continue
            kb = ensure_key(o, name, arm)
            for j, pt in enumerate(kb.data):
                local = [base[3 * j + k] + inv @ Vector((d[3 * j + k, 0], 0, d[3 * j + k, 1])) for k in range(3)]
                pt.co, pt.handle_left, pt.handle_right = ((v[0], v[1], 0) for v in local)
            made.add(name)
        # its other shapes' sliders (a curve made by an earlier Auto Rig)
        if o.data.shape_keys:
            for kb in o.data.shape_keys.key_blocks[1:]:
                link_slider(arm, o.data, kb.name)
    if not face.mouth:
        notes.append("no mouth found (a shape or group called 'mouth'): no mouth shapes")
    if face.eye["L"] is None and face.eye["R"] is None:
        notes.append("no eyes found (groups called 'eye_L' and 'eye_R'): no blink")
    context.view_layer.objects.active = arm
    return arm, sorted(made, key=lambda n: ARKIT.index(n) if n in ARKIT else 99), notes


def shape_names(coll):
    names = set()
    for o in curves_of(coll):
        if o.data.shape_keys:
            names.update(kb.name for kb in o.data.shape_keys.key_blocks[1:])
    return sorted(names, key=lambda n: (ARKIT.index(n) if n in ARKIT else 99, n))


# ---------------------------------------------------------------------------
# Export: the curves as meshes, with their shapes, the bends and the weights

def _mesh_of(context, obj, index):
    obj.show_only_shape_key = True
    obj.active_shape_key_index = index
    obj.data.update_tag()
    context.view_layer.update()
    dg = context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    n = len(me.vertices)
    co = np.zeros(n * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    faces = [tuple(p.vertices) for p in me.polygons]
    ev.to_mesh_clear()
    mw = np.array(obj.matrix_world, np.float64)
    w = co @ mw[:3, :3].T + mw[:3, 3]
    return w[:, [0, 2]], faces


def _outline_of(context, obj, index):
    """The curve's own points for a shape (no fill): a fill's points are
    these, in this order; a shape that squashes it flat keeps them all."""
    mods = [m for m in obj.modifiers if m.type == "NODES"]
    was = [m.show_viewport for m in mods]
    fill = obj.data.fill_mode
    try:
        for m in mods:
            m.show_viewport = False
        obj.data.fill_mode = "NONE"
        pts, _ = _mesh_of(context, obj, index)
    finally:
        for m, w in zip(mods, was):
            m.show_viewport = w
        obj.data.fill_mode = fill
    return pts


def export_vector(context, arm, filepath):
    """The vector avatar as a GLB. Returns (parts, notes)."""
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    coll = next((c for c in arm.users_collection if c.get(VECTOR)), None)
    objs = curves_of(coll) if coll else []
    if not objs:
        raise ValueError("No curves to export (Load SVG, then Auto Rig)")
    notes = []
    was_pose = arm.data.pose_position
    arm.data.pose_position = "REST"
    context.view_layer.update()
    made = []
    keep = {o: (o.show_only_shape_key, o.active_shape_key_index) for o in objs}
    try:
        parts = _parts(objs)
        plan = VPlan(parts)
        missing = set(plan.bones) - set(arm.data.bones.keys())
        if missing:
            raise ValueError("The bones don't match the drawing any more: Auto Rig again (" + ", ".join(sorted(missing)[:4]) + ")")
        depth = depth_of(plan, parts)
        for p in parts:
            o = p.obj
            names = [kb.name for kb in o.data.shape_keys.key_blocks] if o.data.shape_keys else ["Basis"]
            base, faces = _mesh_of(context, o, 0)
            if not faces:
                continue
            xy = np.stack([base[:, 0], -base[:, 1]], 1)
            d = depth(p, xy)
            verts = np.array([plan.metres(px, py, dd) for (px, py), dd in zip(xy, d)], np.float32)
            me = bpy.data.meshes.new(o.name)
            me.from_pydata(verts.tolist(), [], faces)
            me.update()
            mat = o.material_slots[0].material if o.material_slots else None
            if mat:
                me.materials.append(mat)
            m = bpy.data.objects.new(o.name, me)
            coll.objects.link(m)
            made.append(m)
            skin(m, arm, _weights(plan, p, xy))
            shapes = {}
            outline = False
            if o.get("origami_kind") == "fill" and len(names) > 1:
                first = _outline_of(context, o, 0)
                outline = len(first) == len(base) and np.abs(first - base).max() < 1e-5
            for i, name in enumerate(names[1:], 1):
                pos = _outline_of(context, o, i) if outline else _mesh_of(context, o, i)[0]
                if len(pos) != len(base):
                    notes.append(f"'{o.name}' {name}: its line crosses itself there, left out (move the points so it doesn't)")
                    continue
                if np.abs(pos - base).max() < 1e-7:
                    continue
                co = verts.copy()
                co[:, 0], co[:, 2] = pos[:, 0], pos[:, 1]
                shapes[name] = co
            for k, dd in _bends(plan, p, xy).items():
                co = verts.copy()
                co[:, 0] += dd[:, 0]
                co[:, 2] -= dd[:, 1]
                shapes[k] = co
            if shapes:
                m.shape_key_add(name="Basis", from_mix=False)
                for k, co in shapes.items():
                    kb = m.shape_key_add(name=k, from_mix=False)
                    kb.data.foreach_set("co", co.ravel())
                    kb.value = 0.0     # (Blender 5 starts a new one at 1: the GLB would start in it)
        arm["theater_origami"] = True
        export_glb(context, arm, filepath)
    finally:
        for o, (only, idx) in keep.items():
            o.show_only_shape_key, o.active_shape_key_index = only, idx
        for m in made:
            me = m.data
            bpy.data.objects.remove(m)
            bpy.data.meshes.remove(me)
        arm.data.pose_position = was_pose
    return len(made), notes


# ---------------------------------------------------------------------------
# Operators

from bpy_extras.io_utils import ImportHelper  # noqa: E402


def _say(op, msg, notes, title):
    if notes:
        text = bpy.data.texts.get(REPORT) or bpy.data.texts.new(REPORT)
        text.from_string("\n".join([title] + [f"- {n}" for n in notes]))
        op.report({"WARNING"}, msg + f" ({len(notes)} note(s): Text editor > '{REPORT}')")
    else:
        op.report({"INFO"}, msg)


class ORIGAMI_OT_load_svg(bpy.types.Operator, ImportHelper):
    """An SVG kept as vectors: each shape a curve (its fill and its line), named after
    its groups and itself (eye_L, mouth, brow_R…). Then Auto Rig"""

    bl_idname = "theater_origami.load_svg"
    bl_label = "Load SVG…"
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: bpy.props.StringProperty(default="*.svg", options={"HIDDEN"})
    height: bpy.props.FloatProperty(name="Height", description="How tall the drawing is, in metres", default=1.5, min=.05, max=20, unit="LENGTH")

    def execute(self, context):
        try:
            coll, notes = load(context, self.filepath, self.height)
        except (ValueError, OSError, SyntaxError) as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        objs = curves_of(coll)
        for o in context.view_layer.objects:
            o.select_set(o in objs)
        if objs:
            context.view_layer.objects.active = objs[-1]
        _say(self, f"Loaded {coll.name}: {len(objs)} curves. Next: Auto Rig", notes, f"{coll.name}: loaded")
        return {"FINISHED"}


class ORIGAMI_OT_auto_rig(bpy.types.Operator):
    """Bones for the vector avatar, and a first guess of each ARKit shape from the names
    (mouth, eye_L, brow_R…). Shapes made before are kept: only missing ones are added"""

    bl_idname = "theater_origami.auto_rig"
    bl_label = "Auto Rig"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return vector_collection(context) is not None

    def execute(self, context):
        coll = vector_collection(context)
        try:
            arm, made, notes = auto_rig(context, coll)
        except ValueError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        _say(self, f"Rigged {coll.name}: {len(arm.data.bones)} bones, {len(made)} new shape(s)", notes, f"{coll.name}: Auto Rig")
        return {"FINISHED"}


def _editing(context):
    return context.mode == "EDIT_CURVE"


class ORIGAMI_OT_edit_shape(bpy.types.Operator):
    """Move the curves' points for this shape (every curve of the avatar, in edit mode).
    Done when it looks right"""

    bl_idname = "theater_origami.edit_shape"
    bl_label = "Edit Shape"
    bl_options = {"REGISTER", "UNDO"}

    name: bpy.props.StringProperty()

    def execute(self, context):
        coll = vector_collection(context)
        arm = armature_of(coll) if coll else None
        if arm is None:
            self.report({"ERROR"}, "Auto Rig first")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        objs = curves_of(coll)
        for o in objs:
            ensure_key(o, self.name, arm)
        for o in context.view_layer.objects:
            o.select_set(False)
        for o in objs:
            o.select_set(True)
            o.active_shape_key_index = list(o.data.shape_keys.key_blocks.keys()).index(self.name)
            o.show_only_shape_key = True
        context.view_layer.objects.active = objs[0]
        bpy.ops.object.mode_set(mode="EDIT")
        context.window_manager["origami_editing"] = self.name
        return {"FINISHED"}


class ORIGAMI_OT_edit_done(bpy.types.Operator):
    """Back to the sliders"""

    bl_idname = "theater_origami.edit_done"
    bl_label = "Done"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        coll = vector_collection(context)
        for o in curves_of(coll) if coll else []:
            o.show_only_shape_key = False
            o.active_shape_key_index = 0
        context.window_manager.pop("origami_editing", None)
        return {"FINISHED"}


def _missing(self, context):
    coll = vector_collection(context)
    have = set(shape_names(coll)) if coll else set()
    return [(n, n, "") for n in ARKIT if n not in have] or [("", "(every ARKit shape is there)", "")]


class ORIGAMI_OT_add_shape(bpy.types.Operator):
    """An ARKit shape that isn't there yet, to make by moving the points"""

    bl_idname = "theater_origami.add_shape"
    bl_label = "Add Shape"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "name"

    name: bpy.props.EnumProperty(items=_missing)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.name:
            return {"CANCELLED"}
        return bpy.ops.theater_origami.edit_shape(name=self.name)


class ORIGAMI_OT_reset_sliders(bpy.types.Operator):
    """Every slider back to 0"""

    bl_idname = "theater_origami.reset_sliders"
    bl_label = "Reset"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        coll = vector_collection(context)
        arm = armature_of(coll) if coll else None
        if arm:
            for item in arm.data.origami_shapes:
                item.value = 0.0
        return {"FINISHED"}


def draw_panel(lay, context):
    """The vector part of the Theater Origami panel."""
    lay.label(text="Vector (SVG, kept as curves):")
    lay.operator(ORIGAMI_OT_load_svg.bl_idname, icon="CURVE_BEZCURVE")
    coll = vector_collection(context)
    if coll is None:
        return
    lay.operator(ORIGAMI_OT_auto_rig.bl_idname, icon="ARMATURE_DATA")
    arm = armature_of(coll)
    if arm is None:
        return
    editing = context.window_manager.get("origami_editing")
    if editing and _editing(context):
        box = lay.box()
        box.label(text=f"Editing {editing}: move the points", icon="EDITMODE_HLT")
        box.operator(ORIGAMI_OT_edit_done.bl_idname, icon="CHECKMARK")
        return
    box = lay.box()
    row = box.row()
    row.label(text="Shapes", icon="SHAPEKEY_DATA")
    row.operator(ORIGAMI_OT_reset_sliders.bl_idname, text="", icon="LOOP_BACK")
    col = box.column(align=True)
    for n in shape_names(coll):
        row = col.row(align=True)
        row.prop(slider(arm, n) if n in arm.data.origami_shapes else arm.data, "value" if n in arm.data.origami_shapes else "name", text=n, slider=True)
        row.operator(ORIGAMI_OT_edit_shape.bl_idname, text="", icon="GREASEPENCIL").name = n
    box.operator(ORIGAMI_OT_add_shape.bl_idname, icon="ADD")
    lay.operator("theater_origami.export", icon="EXPORT")


def register_props():
    bpy.types.Armature.origami_shapes = bpy.props.CollectionProperty(type=ORIGAMI_PG_shape)


def unregister_props():
    del bpy.types.Armature.origami_shapes


CLASSES = (ORIGAMI_PG_shape, ORIGAMI_OT_load_svg, ORIGAMI_OT_auto_rig, ORIGAMI_OT_edit_shape, ORIGAMI_OT_edit_done,
           ORIGAMI_OT_add_shape, ORIGAMI_OT_reset_sliders)
