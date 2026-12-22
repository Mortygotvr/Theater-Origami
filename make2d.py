"""Make 2D Avatar: a layered drawing (PSD, Inkscape SVG, or a folder of PNGs)
becomes a 2D avatar for Theater Puppet: each part a flat picture on a mesh,
bones placed from the drawing, the parts weighted to them, hair on spring
chains, the head's bend shapes (headTurnLeft/Right/Up/Down), and the drawn
states (mouth open, eyes shut, marks…) as tiles. It's all left in Blender to
look at and fix, then Export GLB. In Puppet the standard avatar script
(cartoon_2d.rhai) brings it to life.

The names say what each layer is: the standard (STANDARD.md, and Save
Template… gives a PSD with every folder already named and in its place)."""

import json
import math
import os
import re

import bpy
import numpy as np

from . import layered


class tiles:
    """Tiles as Theater Puppet reads them: `theater_tiles` on the armature
    (glTF extras), {name: {"set", "order", "binds": [{"material", "scale",
    "offset"}]}} in glTF's texture coordinates (v down from the top left):
    uv' = uv * scale + offset. (Theater Rig keeps them the same way: it can work on the result.)"""

    PROP = "theater_tiles"

    @staticmethod
    def entry(set_name, order, binds):
        return {"set": set_name, "order": order, "binds": binds}

    @staticmethod
    def stored(arm):
        try:
            data = json.loads(arm.get(tiles.PROP, "{}"))
            return data if isinstance(data, dict) else {}
        except (TypeError, ValueError):
            return {}

    @staticmethod
    def save(arm, data):
        arm[tiles.PROP] = json.dumps(data)

# ---------------------------------------------------------------------------
# The standard: a layer's name -> what it is

SPRINGS = {"hair_tail": "hair", "twintail": "hair", "ponytail": "hair", "hair_lock": "hair", "sidelock": "hair",
           "hair_side": "hair", "braid": "hair", "tail": "tail", "ribbon": "ribbon", "ear_long": "ear"}
ROLES = [
    # (what the name starts with, role)
    ("hair_back", "back"), ("hair_front", "head"), ("bangs", "head"), ("fringe", "head"),
    ("eye_white", "head"), ("white", "head"), ("iris", "iris"), ("pupil", "iris"),
    ("eyes", "head"), ("eye", "head"), ("eyebrow", "head"), ("brow", "head"), ("mouth", "head"), ("nose", "head"),
    ("blush", "head"), ("mark", "head"), ("face", "face"), ("ear", "head"), ("hat", "head"), ("glasses", "head"),
    ("horn", "head"), ("halo", "head"), ("hair", "head"), ("head", "head"),
    ("neck", "neck"),
    ("body", "body"), ("torso", "body"), ("chest", "body"), ("clothes", "body"), ("shirt", "body"), ("jacket", "body"), ("top", "body"),
    ("hips", "hips"), ("skirt", "hips"), ("pants", "hips"), ("shorts", "hips"), ("belt", "hips"), ("waist", "hips"),
    ("arm", "arm"), ("sleeve", "arm"), ("hand", "hand"),
    ("leg", "leg"), ("sock", "leg"), ("stocking", "leg"), ("foot", "foot"), ("shoe", "foot"), ("boot", "foot"),
]
STATEFUL = ("eyes", "eye", "mouth", "mark", "eyebrow", "brow")
SIDED = {"arm", "hand", "leg", "foot", "iris"}
SKIP = ("guide", "guides", "background", "bg", "sketch", "reference", "ref", "draft")
# A state shown when none is asked for
DEFAULT_STATE = {"mouth": "closed", "eye": "open", "eyes": "open", "brow": "normal", "eyebrow": "normal", "mark": "none"}


def clean(name):
    # GIMP keeps layer names unique: a second "closed" is "closed #1"
    name = re.sub(r"\s*#\d+\s*$", "", name)
    n = re.sub(r"[\s\-.]+", "_", name.strip().lower())
    return re.sub(r"_+", "_", n).strip("_")


def read_name(name):
    """(base, side 'L'/'R'/'' , role or '', spring kind or '', skip)."""
    n = clean(name)
    skip = not n or name.strip().startswith(("_", "#")) or n in SKIP or n.startswith(SKIP)
    side = ""
    m = re.match(r"^(left|right)_(.+)$", n)
    if m:
        side, n = m.group(1)[0].upper(), m.group(2)
    m = re.match(r"^(.+?)_(l|r|left|right)$", n)
    if m:
        side, n = m.group(2)[0].upper(), m.group(1)
    if n.endswith("_states"):
        n = n[:-7]
    if n.startswith("spring_"):
        return n, side, "spring", n[7:].split("_")[0] or "misc", skip
    for word, kind in SPRINGS.items():
        if n == word or n.startswith(word + "_") or n.startswith(word):
            return n, side, "spring", kind, skip
    for word, role in ROLES:
        if n == word or n.startswith(word + "_") or n.startswith(word):
            return n, side, role, "", skip
    return n, side, "", "", skip


def stateful(name):
    n = clean(name)
    base = read_name(name)[0]
    return n.endswith("_states") or any(base == w or base.startswith(w + "_") for w in STATEFUL)


class Part:
    def __init__(self, name, base, side, role, kind, states, order, pts=None):
        self.name, self.base, self.side, self.role, self.kind = name, base, side, role, kind
        self.states = states    # [(state name, (rgba, x, y))], the default first
        self.order = order
        self.pts = pts          # a vector part: its points [n, 2] (no pictures)

    @property
    def box(self):
        if self.pts is not None:
            return (float(self.pts[:, 0].min()), float(self.pts[:, 1].min()), float(self.pts[:, 0].max()), float(self.pts[:, 1].max()))
        xs = [p[1] for _, p in self.states] + [p[1] + p[0].shape[1] for _, p in self.states]
        ys = [p[2] for _, p in self.states] + [p[2] + p[0].shape[0] for _, p in self.states]
        return min(xs), min(ys), max(xs), max(ys)

    @property
    def centre(self):
        x0, y0, x1, y1 = self.box
        return (x0 + x1) / 2, (y0 + y1) / 2


def parts_of(drawing):
    """The drawing's parts, back to front, and what was noticed on the way."""
    parts, notes = [], list(drawing.notes)

    def known(node):
        base, _, role, kind, skip = read_name(node.name)
        return bool(role or kind) and not skip

    def any_known(nodes):
        return any(known(n) or any_known(n.children) for n in nodes)

    def add(node, inherited):
        base, side, role, kind, skip = read_name(node.name)
        if skip or node.hidden:
            return
        if not (role or kind) and inherited:
            role, kind = inherited
            notes.append(f"'{node.name}' isn't a standard name: it follows the folder it's in")
        if node.children and stateful(node.name) and (role or kind):
            states = []
            for child in node.children:
                cname = clean(child.name)
                if cname.startswith(("_", "#")) or child.name.strip().startswith(("_", "#")):
                    continue
                pic = child.picture()
                states.append((cname, pic))
            want = DEFAULT_STATE.get(base.split("_")[0], "")
            states.sort(key=lambda s: 0 if s[0] in ("default", want) else 1)
            drawn = [(n, p) for n, p in states if p is not None]
            if not drawn:
                notes.append(f"'{node.name}' has nothing drawn")
                return
            # An empty state ("none") shows nothing: a clear picture the size of one cell
            full = [(n, p if p is not None else (np.zeros((1, 1, 4), np.uint8), drawn[0][1][1], drawn[0][1][2])) for n, p in states]
            parts.append(Part(node.name, base, side, role, kind, full, len(parts)))
            return
        if node.children and any_known(node.children):
            for child in node.children:
                add(child, (role, kind) if (role or kind) else inherited)
            return
        pic = node.picture()
        if pic is None:
            return
        if not (role or kind):
            notes.append(f"'{node.name}' isn't a standard name: it follows what it's drawn on")
        parts.append(Part(node.name, base, side, role or "extra", kind, [("", pic)], len(parts)))

    for node in drawing.layers:
        add(node, None)
    return parts, notes


# ---------------------------------------------------------------------------
# Geometry helpers (picture pixels; y down)

def bleed(rgba, steps=4):
    """The colour carried past the edges into the clear pixels around (no dark
    fringe when the picture is drawn smaller)."""
    out = rgba.copy()
    known = out[..., 3] > 0
    rgb = out[..., :3].astype(np.float32)
    for _ in range(steps):
        total = np.zeros_like(rgb)
        count = np.zeros(known.shape, np.float32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            k = np.roll(known, (dy, dx), (0, 1))
            total += np.roll(rgb * known[..., None], (dy, dx), (0, 1))
            count += k
        new = (count > 0) & ~known
        rgb[new] = total[new] / count[new][:, None]
        known |= new
    out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    return out


def axis_of(part):
    """The part's long axis: (one end, the other end), through its pixels."""
    pts = [] if part.pts is None else [np.asarray(part.pts, np.float64)]
    for _, (rgba, x, y) in part.states:
        ys, xs = np.nonzero(rgba[..., 3] > 8)
        if len(xs):
            step = max(1, len(xs) // 4000)
            pts.append(np.stack([xs[::step] + x, ys[::step] + y], 1).astype(np.float64))
    if not pts:
        c = np.array(part.centre)
        return c, c
    p = np.concatenate(pts)
    mid = p.mean(0)
    _, _, vt = np.linalg.svd(p - mid, full_matrices=False)
    d = vt[0]
    t = (p - mid) @ d
    return mid + d * t.min(), mid + d * t.max()


def grid(mask, x0, y0, cell):
    """A mesh over the mask's drawn cells: (points [n, 2] in pixels, quads)."""
    h, w = mask.shape
    nx, ny = max(1, math.ceil(w / cell)), max(1, math.ceil(h / cell))
    gx, gy = np.linspace(0, w, nx + 1), np.linspace(0, h, ny + 1)
    ids, pts, quads = {}, [], []

    def v(i, j):
        if (i, j) not in ids:
            ids[i, j] = len(pts)
            pts.append((x0 + gx[i], y0 + gy[j]))
        return ids[i, j]
    for j in range(ny):
        for i in range(nx):
            if mask[int(gy[j]):math.ceil(gy[j + 1]), int(gx[i]):math.ceil(gx[i + 1])].any():
                quads.append((v(i, j), v(i, j + 1), v(i + 1, j + 1), v(i + 1, j)))
    return np.array(pts, np.float64).reshape(-1, 2), quads


# ---------------------------------------------------------------------------
# Building it in Blender

class Plan:
    """Where everything goes: the picture's pixels -> metres, the bones."""

    def __init__(self, parts, height):
        boxes = [p.box for p in parts]
        self.top = min(b[1] for b in boxes)
        self.bottom = max(b[3] for b in boxes)
        self.scale = height / max(1, self.bottom - self.top)
        face = [p for p in parts if p.role == "face"] or [p for p in parts if p.role in ("head", "back")] or parts
        fx0, fy0 = min(p.box[0] for p in face), min(p.box[1] for p in face)
        fx1, fy1 = max(p.box[2] for p in face), max(p.box[3] for p in face)
        self.face = (fx0, fy0, fx1, fy1)
        self.cx = (fx0 + fx1) / 2
        fw, fh = fx1 - fx0, fy1 - fy0
        body = [p for p in parts if p.role in ("body", "hips")]
        if body:
            bx0, by0 = min(p.box[0] for p in body), min(p.box[1] for p in body)
            bx1, by1 = max(p.box[2] for p in body), max(p.box[3] for p in body)
        else:   # a head alone: a body under it, out of sight
            bx0, bx1, by0, by1 = self.cx - fw * .3, self.cx + fw * .3, fy1, fy1 + fh
        self.body = (bx0, by0, bx1, by1)
        neck = [p for p in parts if p.role == "neck"]
        shoulders = by0 + (by1 - by0) * 0.06
        neck_base = max(p.box[3] for p in neck) if neck else shoulders
        neck_base = min(max(neck_base, fy1 - fh * .1), by1)
        chin = min(fy1 - fh * 0.08, neck_base - 1)
        hips_y = by1 - (by1 - by0) * 0.12
        hips = [p for p in parts if p.role == "hips"]
        if hips:
            hips_y = min(p.box[1] for p in hips) + 0.15 * (max(p.box[3] for p in hips) - min(p.box[1] for p in hips))
        hips_y = max(hips_y, neck_base + 4)
        torso = hips_y - neck_base
        B = {}

        def bone(name, parent, head, tail):
            B[name] = (parent, np.array(head, float), np.array(tail, float))
        cx = self.cx
        bone("Hips", None, (cx, hips_y), (cx, hips_y - torso * .25))
        for i, (n, p) in enumerate((("Spine", "Hips"), ("Spine1", "Spine"), ("Spine2", "Spine1"))):
            a, b = hips_y - torso * (.25 * (i + 1)), hips_y - torso * (.25 * (i + 2))
            bone(n, p, (cx, a), (cx, b))
        bone("Neck", "Spine2", (cx, neck_base), (cx, chin))
        bone("Head", "Neck", (cx, chin), (cx, fy0))
        half = (bx1 - bx0) / 2
        for side, k in (("Left", 1), ("Right", -1)):
            S = side[0]
            sh = (cx + k * half * .25, neck_base + torso * .08)
            start = np.array((cx + k * half * .75, neck_base + torso * .12))
            arm = [p for p in parts if p.role == "arm" and p.side == S]
            if arm:
                a, b = axis_of(_merged(arm))
                if np.linalg.norm(a - start) > np.linalg.norm(b - start):
                    a, b = b, a
                start, end = a, b
            else:
                end = start + np.array((k * torso * .15, torso * .8))
            hand = [p for p in parts if p.role == "hand" and p.side == S]
            if hand:
                ha, hb = axis_of(_merged(hand))
                if np.linalg.norm(ha - start) > np.linalg.norm(hb - start):
                    ha, hb = hb, ha
                wrist, tip = ha, hb
                if not arm:
                    end = wrist
            else:
                wrist, tip = start + (end - start) * .82, end
            bone(f"{side}Shoulder", "Spine2", sh, start)
            bone(f"{side}Arm", f"{side}Shoulder", start, start + (wrist - start) * .52)
            bone(f"{side}ForeArm", f"{side}Arm", start + (wrist - start) * .52, wrist)
            bone(f"{side}Hand", f"{side}ForeArm", wrist, tip)
            hip = np.array((cx + k * half * .45, hips_y + torso * .1))
            leg = [p for p in parts if p.role == "leg" and p.side == S]
            if leg:
                a, b = axis_of(_merged(leg))
                if a[1] > b[1]:
                    a, b = b, a
                hip, knee_end = a, b
            else:
                knee_end = hip + np.array((0, torso * 1.1))
            foot = [p for p in parts if p.role == "foot" and p.side == S]
            ankle = knee_end if foot or not leg else hip + (knee_end - hip) * .92
            if foot:
                fb = _merged(foot).box
                ankle = np.array(((fb[0] + fb[2]) / 2, fb[1] + (fb[3] - fb[1]) * .3))
                toe = np.array(((fb[0] + fb[2]) / 2, fb[3]))
            else:
                toe = ankle + np.array((0, torso * .1))
            bone(f"{side}UpLeg", "Hips", hip, hip + (ankle - hip) * .5)
            bone(f"{side}Leg", f"{side}UpLeg", hip + (ankle - hip) * .5, ankle)
            bone(f"{side}Foot", f"{side}Leg", ankle, toe)
            bone(f"{side}ToeBase", f"{side}Foot", toe, toe + np.array((0, torso * .04)))
        # Irises: a bone each, under the head (the script moves them with the gaze)
        for p in parts:
            if p.role == "iris":
                n = "iris_" + (p.side or "C")
                c = np.array(p.centre)
                bone(n, "Head", c, c - np.array((0, fh * .05)))
        self.bones = B
        self.chains = []   # (name, kind, parent, [points])
        made = {}
        for p in parts:
            if p.role != "spring":
                continue
            anchor = {"hair": "Head", "ear": "Head", "tail": "Hips"}.get(p.kind)
            if anchor is None:
                anchor = "Head" if self.in_face(p.centre) else ("Hips" if p.centre[1] > hips_y else "Spine2")
            a, b = axis_of(p)
            at = B[anchor][1]
            if np.linalg.norm(a - at) > np.linalg.norm(b - at):
                a, b = b, a
            if p.kind == "hair":   # hair hangs from its top
                a, b = (a, b) if a[1] <= b[1] else (b, a)
            length = np.linalg.norm(b - a)
            n = int(min(8, max(3, round(length / max(fh * .2, 1)))))
            made[p.kind] = made.get(p.kind, 0) + 1
            name = f"spring_{p.kind}_{made[p.kind]}"
            pts = [a + (b - a) * (i / n) for i in range(n + 1)]
            self.chains.append((name, p.kind, anchor, pts))
            p.chain = name
        self.parts = parts

    def in_face(self, c):
        x0, y0, x1, y1 = self.face
        return x0 <= c[0] <= x1 and y0 <= c[1] <= y1

    def metres(self, px, py, depth=0.0):
        """Blender's space: x her left (the picture's right), z up, -y her front."""
        return ((px - self.cx) * self.scale, -depth, (self.bottom - py) * self.scale)


def _merged(parts):
    pts = [p.pts for p in parts if p.pts is not None]
    return Part("", "", "", "", "", [s for p in parts for s in p.states], 0, np.concatenate(pts) if pts else None)


# Spring settings by kind (Puppet's defaults for hair, a little stiffer for the rest)
SPRING_SETTINGS = {"hair": dict(stiffness=.9, gravity=.12, drag=.35, radius=.01)}
OTHER_SPRING = dict(stiffness=1.2, gravity=.08, drag=.4, radius=.01)


def _weights(plan, part, xy):
    """Each point's bones and weights ({bone: weight})."""
    B = plan.bones
    role = part.role
    out = []

    def along(names, joints, a, b, blend=.06):
        d = b - a
        L2 = max(float(d @ d), 1e-9)
        res = []
        for p in xy:
            t = float(np.clip((p - a) @ d / L2, 0, 1))
            w = {}
            for i, n in enumerate(names):
                lo = joints[i - 1] if i else -1
                hi = joints[i] if i < len(joints) else 2
                k = min(np.clip((t - lo + blend) / (2 * blend), 0, 1), np.clip((hi - t + blend) / (2 * blend), 0, 1))
                if k > 0:
                    w[n] = k
            res.append(w)
        return res

    if role in ("head", "face", "back"):
        return [{"Head": 1.0} for _ in xy]
    if role == "iris":
        n = "iris_" + (part.side or "C")
        return [{n: 1.0} for _ in xy]
    if role == "neck":
        top, base = B["Head"][1][1], B["Neck"][1][1]
        for p in xy:
            f = float(np.clip((p[1] - top) / max((base - top) * .4, 1), 0, 1))
            out.append({"Neck": f, "Head": 1 - f} if f < 1 else {"Neck": 1.0})
        return out
    if role in ("body", "extra") and not (role == "extra" and plan.in_face(part.centre)):
        if role == "extra" and part.centre[1] > B["Hips"][1][1]:
            return [{"Hips": 1.0} for _ in xy]
        heights = [(n, B[n][1][1]) for n in ("Hips", "Spine", "Spine1", "Spine2", "Neck")]
        for p in xy:
            y = p[1]
            w = {}
            if y >= heights[0][1]:
                w = {"Hips": 1.0}
            elif y <= heights[-1][1]:
                w = {"Spine2": 1.0}
            else:
                for (n0, y0), (n1, y1) in zip(heights, heights[1:]):
                    if y1 <= y <= y0:
                        f = (y0 - y) / max(y0 - y1, 1e-6)
                        n1 = "Spine2" if n1 == "Neck" else n1
                        w = {n0: 1 - f, n1: f}
                        break
            out.append(w)
        return out
    if role == "extra":
        return [{"Head": 1.0} for _ in xy]
    if role == "hips":
        return [{"Hips": 1.0} for _ in xy]
    side = "Left" if part.side == "L" else "Right"
    if role in ("arm", "hand"):
        a, b = B[f"{side}Arm"][1], B[f"{side}Hand"][2]
        names = [f"{side}Arm", f"{side}ForeArm", f"{side}Hand"]
        L = np.linalg.norm(b - a) or 1
        j1 = np.linalg.norm(B[f"{side}ForeArm"][1] - a) / L
        j2 = np.linalg.norm(B[f"{side}Hand"][1] - a) / L
        if role == "hand":
            return [{f"{side}Hand": 1.0} for _ in xy]
        return along(names, [j1, j2], a, b)
    if role in ("leg", "foot"):
        if role == "foot":
            return [{f"{side}Foot": 1.0} for _ in xy]
        a, b = B[f"{side}UpLeg"][1], B[f"{side}Foot"][1]
        L = np.linalg.norm(b - a) or 1
        j1 = np.linalg.norm(B[f"{side}Leg"][1] - a) / L
        return along([f"{side}UpLeg", f"{side}Leg"], [j1], a, b) if True else None
    if role == "spring":
        name, _, anchor, pts = next(c for c in plan.chains if c[0] == part.chain)
        n = len(pts) - 1
        names = [anchor] + [f"{name}_{i}" for i in range(n)]
        joints = [0.04] + [(i + 1) / n for i in range(n - 1)]
        return along(names, joints, pts[0], pts[-1], blend=.5 / n)
    return [{"Head": 1.0} for _ in xy]


def _bends(plan, part, xy):
    """The head's bend shapes for this part's points (pixels moved), {} when
    it doesn't go with the head."""
    head_parts = part.role in ("head", "face", "back", "iris") or (part.role == "spring" and next(c for c in plan.chains if c[0] == part.chain)[2] == "Head")
    if not head_parts:
        return {}
    x0, y0, x1, y1 = plan.face
    fcx, fcy, hw, hh = (x0 + x1) / 2, (y0 + y1) / 2, max((x1 - x0) / 2, 1), max((y1 - y0) / 2, 1)
    x, y = xy[:, 0] - fcx, xy[:, 1]
    out = {}
    if part.role == "spring":
        shift = .155 * hw * (1 if part.centre[0] > fcx else -1)
        for k in ("headTurnLeft", "headTurnRight"):
            out[k] = np.stack([np.full_like(x, shift), np.zeros_like(x)], 1)
        return out
    u, v = np.clip(x / (hw * 1.13), -1, 1), np.clip((y - fcy) / (hh * 1.3), -1, 1)
    deep = -.5 if part.role == "back" else 1.0
    mid = (1 - u ** 2) * deep
    for k, o in (("headTurnLeft", 1), ("headTurnRight", -1)):
        out[k] = np.stack([.155 * x + o * mid * hw * (.097 + .046 * np.maximum(v, 0)), -.023 * hw * o * u * mid * v], 1)
    for k, o in (("headTurnUp", -1), ("headTurnDown", 1)):
        round_ = .057 * hw * u ** 2 * (1 - v ** 2)
        out[k] = np.stack([x * .05 * o * -v, o * deep * ((1 - v ** 2) * .074 * hw - round_) + .06 * (y - fcy)], 1)
    return out


def _image(name, atlas):
    img = bpy.data.images.new(name, atlas.shape[1], atlas.shape[0], alpha=True)
    img.pixels.foreach_set((atlas[::-1].astype(np.float32) / 255.0).ravel())
    img.pack()
    return img


def _material(name, img):
    """Its own colours whatever the light (Puppet's 2D look): black lit
    colour, the picture as its emission, its alpha blended."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "EXTEND"
    tex.location = (bsdf.location.x - 600, bsdf.location.y)
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
    mix.inputs["Factor"].default_value = 1.0
    mix.inputs["B"].default_value = (0, 0, 0, 1)
    mix.location = (bsdf.location.x - 250, bsdf.location.y)
    nt.links.new(tex.outputs["Color"], mix.inputs["A"])
    nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 1.0
    bsdf.inputs["Roughness"].default_value = 1.0
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    else:
        mat.blend_method = "BLEND"
    mat.use_backface_culling = False
    return mat


def make_bones(context, arm, plan):
    """The plan's bones in the armature (what it had goes), the springs'
    settings on their first bones."""
    arm_data = arm.data
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for o in context.view_layer.objects:
        o.select_set(False)
    context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    for b in list(eb):
        eb.remove(b)
    for n, (parent, head, tail) in plan.bones.items():
        b = eb.new(n)
        b.head, b.tail = plan.metres(*head), plan.metres(*tail)
        if (b.tail - b.head).length < 1e-4:
            b.tail = b.head + type(b.head)((0, 0, .02))
        if parent:
            b.parent = eb[parent]
    for cname, kind, anchor, pts in plan.chains:
        prev = eb[anchor]
        for i in range(len(pts) - 1):
            b = eb.new(f"{cname}_{i}")
            b.head, b.tail = plan.metres(*pts[i], .0), plan.metres(*pts[i + 1], .0)
            b.parent = prev
            prev = b
        end = eb.new(f"{cname}_end")
        tip = pts[-1] + (pts[-1] - pts[-2]) * .3
        end.head, end.tail = plan.metres(*pts[-1]), plan.metres(*tip)
        end.parent = prev
    bpy.ops.object.mode_set(mode="OBJECT")
    for cname, kind, _, _ in plan.chains:
        bone = arm_data.bones.get(f"{cname}_0")
        for k, v in SPRING_SETTINGS.get(kind, OTHER_SPRING).items():
            bone[f"spring_{k}"] = float(v)


def depth_of(plan, parts):
    """depth(part, points) -> each point's depth (metres, towards the front)."""
    S = plan.scale
    # Depth: back to front, the head's front layers on a gentle dome (they
    # slide over each other as the head turns); what's in front of the face
    # but not on the head stays in front of the dome
    fx0, fy0, fx1, fy1 = plan.face
    fcx, fcy, fw, fh = (fx0 + fx1) / 2, (fy0 + fy1) / 2, fx1 - fx0, fy1 - fy0
    dome_h = .2 * fw * S
    # Every part on the head shares the dome, whatever its place in the order
    # (eye whites behind the face too: a dome on one and not the other and
    # the face's eye holes slide off them as the head turns)
    def on_head(p):
        return p.role in ("head", "face", "iris") or (p.role == "spring" and plan.in_face(p.centre))
    first_dome = min((p.order for p in parts if on_head(p)), default=None)

    def depth(p, xy):
        base = np.full(len(xy), p.order * .002)
        if first_dome is None or p.order < first_dome:
            return base
        if not on_head(p):
            return base + dome_h
        q = 1 - .8 * ((xy[:, 0] - fcx) / (fw * .6)) ** 2 - .5 * ((xy[:, 1] - fcy) / (fh * .75)) ** 2
        return base + dome_h * np.sqrt(np.clip(q, 0, 1))
    return depth


def skin(obj, arm, weights):
    """The weights as vertex groups; the armature moves it."""
    groups = {}
    for i, w in enumerate(weights):
        total = sum(w.values()) or 1
        for bname, v in w.items():
            if v > 1e-4:
                groups.setdefault(bname, {}).setdefault(round(v / total, 4), []).append(i)
    for bname, by in groups.items():
        vg = obj.vertex_groups.get(bname) or obj.vertex_groups.new(name=bname)
        for v, idx in by.items():
            vg.add(idx, v, "REPLACE")
    obj.parent = arm
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm


def build(context, drawing, height=1.5, name="Avatar2D"):
    """The avatar in a new collection. Returns (armature, notes)."""
    parts, notes = parts_of(drawing)
    if not parts:
        raise ValueError("Nothing drawn to make an avatar of (every layer empty, hidden or a guide)")
    if not any(p.role == "face" for p in parts):
        notes.append("no layer called 'face': the head's place is guessed from the head's other layers")
    # Sides: from the name, else from where it is (the picture's right is her left)
    plan0_cx = None
    for p in parts:
        if p.role in SIDED and not p.side:
            if plan0_cx is None:
                face = [q for q in parts if q.role == "face"] or parts
                plan0_cx = (min(q.box[0] for q in face) + max(q.box[2] for q in face)) / 2
            p.side = "L" if p.centre[0] > plan0_cx else "R"
    plan = Plan(parts, height)
    S = plan.scale
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    coll = bpy.data.collections.new(name)
    context.scene.collection.children.link(coll)

    # The armature
    arm_data = bpy.data.armatures.new(name)
    arm = bpy.data.objects.new(name, arm_data)
    coll.objects.link(arm)
    make_bones(context, arm, plan)
    depth = depth_of(plan, parts)
    fh = plan.face[3] - plan.face[1]

    cell = int(max(8, min(48, round(fh / 16))))
    made_tiles = {}
    objects = []
    for p in parts:
        # The states side by side on one picture (a tile shows each)
        x0, y0, x1, y1 = p.box
        bw, bh = x1 - x0, y1 - y0
        pad = 4
        cw, ch = bw + 2 * pad, bh + 2 * pad
        n = len(p.states)
        cols = math.ceil(math.sqrt(n))
        rows = math.ceil(n / cols)
        atlas = np.zeros((rows * ch, cols * cw, 4), np.uint8)
        mask = np.zeros((bh, bw), bool)
        for i, (_, (rgba, x, y)) in enumerate(p.states):
            r, c = divmod(i, cols)
            ox, oy = c * cw + pad + (x - x0), r * ch + pad + (y - y0)
            atlas[oy:oy + rgba.shape[0], ox:ox + rgba.shape[1]] = rgba
            mask[y - y0:y - y0 + rgba.shape[0], x - x0:x - x0 + rgba.shape[1]] |= rgba[..., 3] > 0
        atlas = bleed(atlas)
        xy, quads = grid(mask, x0, y0, cell)
        if not quads:
            continue
        aw, ah = atlas.shape[1], atlas.shape[0]
        # glTF's (u, v down) on the first cell, as Blender's (v up)
        uv = np.stack([(xy[:, 0] - x0 + pad) / aw, 1 - (xy[:, 1] - y0 + pad) / ah], 1)
        z = depth(p, xy)
        verts = [plan.metres(px, py, d) for (px, py), d in zip(xy, z)]
        label = p.base + (f"_{p.side}" if p.side and not p.base.endswith(("_l", "_r")) else "")
        me = bpy.data.meshes.new(label)
        me.from_pydata(verts, [], quads)
        me.update()
        layer = me.uv_layers.new(name="UVMap")
        loops = np.zeros(len(me.loops), np.int64)
        me.loops.foreach_get("vertex_index", loops)
        layer.data.foreach_set("uv", uv[loops].astype(np.float32).ravel())
        # Its name keeps the order (the GLB draws its layers in it, back to front)
        obj = bpy.data.objects.new(f"{p.order:03d} {label}", me)
        coll.objects.link(obj)
        img = _image(label, atlas)
        mat = _material(label, img)
        me.materials.append(mat)
        # Bones
        weights = _weights(plan, p, xy)
        skin(obj, arm, weights)
        # The head's bends
        bends = _bends(plan, p, xy)
        if bends:
            obj.shape_key_add(name="Basis", from_mix=False)
            base = np.array(verts, np.float32)
            for k, d in bends.items():
                key = obj.shape_key_add(name=k, from_mix=False)
                key.value = 0.0     # (Blender 5 starts a new one at 1: the GLB would start bent)
                co = base.copy()
                co[:, 0] += d[:, 0] * S
                co[:, 2] -= d[:, 1] * S
                key.data.foreach_set("co", co.ravel())
        # Its states: tiles (the set is the part's name)
        if n > 1:
            for i, (state, _) in enumerate(p.states):
                r, c = divmod(i, cols)
                made_tiles[f"{label}_{state}"] = tiles.entry(label, i, [{"material": mat.name, "scale": [1.0, 1.0], "offset": [c * cw / aw, r * ch / ah]}])
        objects.append(obj)
    if made_tiles:
        tiles.save(arm, {**tiles.stored(arm), **made_tiles})
    arm["theater_origami"] = True
    context.view_layer.objects.active = arm
    return arm, notes


# ---------------------------------------------------------------------------
# The template: a PSD with every standard folder named, in its place

TEMPLATE = [
    # back to front: (name, [children] or None)
    ("_guide (hidden: a sketch of where things go, delete or keep hidden)", None),
    ("hair_back", None),
    ("hair_tail_R", None), ("hair_tail_L", None),
    ("leg_R", None), ("leg_L", None),
    ("foot_R", None), ("foot_L", None),
    ("arm_R", None), ("arm_L", None),
    ("hips", None),
    ("body", None),
    ("neck", None),
    ("ear_R", None), ("ear_L", None),
    ("eye_white", None),
    ("iris_R", None), ("iris_L", None),
    ("face", None),
    ("eye_R", ["open", "half", "closed", "happy"]),
    ("eye_L", ["open", "half", "closed", "happy"]),
    ("brow_R", None), ("brow_L", None),
    ("nose", None),
    ("mouth", ["closed", "half", "open", "o", "smile", "frown"]),
    ("blush", None),
    ("hair_lock_R", None), ("hair_lock_L", None),
    ("hair_front", None),
    ("hand_R", None), ("hand_L", None),
    ("mark", ["none", "angry", "angry2", "sweat", "heart"]),
]


def guide_sketch(width, height):
    """A faint outline of a figure: where the parts go (a hidden layer)."""
    im = np.zeros((height, width, 4), np.uint8)
    yy, xx = np.mgrid[0:height, 0:width]
    cx = width / 2
    s = height / 2400

    def ring(x, y, rx, ry, t=4):
        d = np.sqrt(((xx - x) / rx) ** 2 + ((yy - y) / ry) ** 2)
        return np.abs(d - 1) * min(rx, ry) < t * s
    lines = ring(cx, 700 * s, 330 * s, 360 * s)                      # head
    lines |= ring(cx - 140 * s, 760 * s, 70 * s, 80 * s) | ring(cx + 140 * s, 760 * s, 70 * s, 80 * s)   # eyes
    lines |= ring(cx, 930 * s, 50 * s, 20 * s)                       # mouth
    lines |= (np.abs(xx - cx) < 230 * s) & (np.abs(yy - 1110 * s) < 3 * s)   # shoulders
    lines |= (np.abs(np.abs(xx - cx) - 200 * s) < 3 * s) & (yy > 1110 * s) & (yy < 1450 * s)  # body
    lines |= (np.abs(np.abs(xx - cx) - 90 * s) < 3 * s) & (yy > 1450 * s) & (yy < 2250 * s)   # legs
    lines |= (np.abs(np.abs(xx - cx) - 330 * s) < 3 * s) & (yy > 1130 * s) & (yy < 1600 * s)  # arms
    im[lines] = (90, 140, 255, 160)
    return im


def write_template(path, width=2000, height=2400):
    from . import psd_write
    layers = []
    for name, states in TEMPLATE:
        if states is None:
            if name.startswith("_guide"):
                layers.append(dict(name=name, rgba=guide_sketch(width, height), x=0, y=0, hidden=True))
            else:
                layers.append(dict(name=name, rgba=np.zeros((0, 0, 4), np.uint8)))
        else:
            # Folders list their layers top first in the program: the default on top
            kids = [dict(name=s, rgba=np.zeros((0, 0, 4), np.uint8), hidden=(i > 0)) for i, s in enumerate(states)]
            layers.append(dict(name=name, folder=kids[::-1]))
    psd_write.write(path, width, height, layers)


# ---------------------------------------------------------------------------
# Operators

from bpy_extras.io_utils import ExportHelper, ImportHelper  # noqa: E402


class ORIGAMI_OT_make(bpy.types.Operator, ImportHelper):
    """A layered drawing becomes a 2D avatar: a PSD (Clip Studio, Krita, Photoshop…), an
    Inkscape SVG, or a folder of PNG layers (pick one of them). Its layers' names say what
    each part is (the standard: Save Template… gives every layer, named and in order)"""

    bl_idname = "theater_origami.make"
    bl_label = "Make 2D Avatar…"
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: bpy.props.StringProperty(default="*.psd;*.psb;*.svg;*.png", options={"HIDDEN"})
    height: bpy.props.FloatProperty(name="Height", description="How tall the drawn figure is, in metres (top of the hair to the feet)",
                                    default=1.5, min=.1, max=20, unit="LENGTH")
    inkscape: bpy.props.StringProperty(name="Inkscape", description="inkscape(.exe), for an SVG: found by itself when installed normally",
                                       default="", subtype="FILE_PATH")

    def execute(self, context):
        path = self.filepath
        if path.lower().endswith(".png"):
            path = os.path.dirname(path)
        try:
            drawing = layered.read(path, self.inkscape)
            name = os.path.splitext(os.path.basename(path.rstrip("\\/")))[0] or "Avatar2D"
            arm, notes = build(context, drawing, self.height, name)
        except (ValueError, OSError) as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        n = len(tiles.stored(arm))
        text = bpy.data.texts.get(REPORT) or bpy.data.texts.new(REPORT)
        text.from_string("\n".join([f"{arm.name}: made from {os.path.basename(path)}"] + [f"- {x}" for x in notes] or ["(nothing to say)"]))
        msg = f"Made {arm.name}: {len(arm.children)} parts, {len(arm.data.bones)} bones, {n} tiles"
        self.report({"WARNING"} if notes else {"INFO"}, msg + (f" ({len(notes)} note(s): Text editor > '{REPORT}')" if notes else ""))
        return {"FINISHED"}


class ORIGAMI_OT_save_template(bpy.types.Operator, ExportHelper):
    """Saves a PSD with every folder of the 2D standard named and in order, back to front
    (and a hidden guide sketch): open it in Clip Studio, Krita, Photoshop…, draw each part in
    its layer, save, then Make 2D Avatar"""

    bl_idname = "theater_origami.save_template"
    bl_label = "Save Template…"

    filename_ext = ".psd"
    filter_glob: bpy.props.StringProperty(default="*.psd", options={"HIDDEN"})

    def invoke(self, context, event):
        self.filepath = os.path.join(os.path.expanduser("~"), "Theater Origami template.psd")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        write_template(self.filepath)
        self.report({"INFO"}, f"Saved {os.path.basename(self.filepath)}")
        return {"FINISHED"}


def avatar(context):
    """The 2D avatar to export: the active object's armature (or the only one)."""
    obj = context.active_object
    while obj is not None and obj.type != "ARMATURE":
        obj = obj.parent
    if obj is None:
        arms = [o for o in context.scene.objects if o.type == "ARMATURE"]
        obj = arms[0] if len(arms) == 1 else None
    return obj


def export_glb(context, arm, filepath):
    """The armature and its parts as a GLB with what Puppet reads: the bones
    and their extras (spring settings), the tiles (extras), the shape keys,
    the skin; no animation."""
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    parts = [o for o in arm.children_recursive if o.type == "MESH"]
    view_layer = context.view_layer
    was = [o for o in view_layer.objects if o.select_get()], view_layer.objects.active
    for o in view_layer.objects:
        o.select_set(o is arm or o in parts)
    view_layer.objects.active = arm
    try:
        bpy.ops.export_scene.gltf(filepath=filepath, export_format="GLB", use_selection=True, export_extras=True,
                                  export_apply=False, export_skins=True, export_morph=True, export_animations=False,
                                  export_yup=True)
    finally:
        for o in view_layer.objects:
            o.select_set(o in was[0])
        view_layer.objects.active = was[1]
    return len(parts)


class ORIGAMI_OT_export(bpy.types.Operator, ExportHelper):
    """Exports the 2D avatar (the selected one's armature and its parts) as a GLB for
    Theater Puppet: bones, springs, bend shapes, drawn states (tiles)"""

    bl_idname = "theater_origami.export"
    bl_label = "Export GLB"

    filename_ext = ".glb"
    filter_glob: bpy.props.StringProperty(default="*.glb", options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return avatar(context) is not None

    def invoke(self, context, event):
        arm = avatar(context)
        folder = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else os.path.expanduser("~")
        self.filepath = os.path.join(folder, arm.name + ".glb")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        arm = avatar(context)
        if arm is None:
            self.report({"ERROR"}, "Select the 2D avatar (its armature or a part)")
            return {"CANCELLED"}
        from . import vector
        if arm.get(vector.VECTOR):
            try:
                n, notes = vector.export_vector(context, arm, self.filepath)
            except ValueError as e:
                self.report({"ERROR"}, str(e))
                return {"CANCELLED"}
            vector._say(self, f"Exported {os.path.basename(self.filepath)}: {n} parts", notes, f"{arm.name}: exported")
            return {"FINISHED"}
        n = export_glb(context, arm, self.filepath)
        self.report({"INFO"}, f"Exported {os.path.basename(self.filepath)}: {n} parts, {len(tiles.stored(arm))} tiles")
        return {"FINISHED"}


class ORIGAMI_PT_panel(bpy.types.Panel):
    bl_label = "Theater Origami"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Theater Origami"

    def draw(self, context):
        lay = self.layout
        lay.label(text="1. Draw in the template's layers:")
        lay.operator(ORIGAMI_OT_save_template.bl_idname, icon="FILE_NEW")
        lay.label(text="2. PSD, Inkscape SVG, or PNG layers:")
        lay.operator(ORIGAMI_OT_make.bl_idname, icon="IMPORT")
        lay.label(text="3. Look it over, then:")
        lay.operator(ORIGAMI_OT_export.bl_idname, icon="EXPORT")
        arm = avatar(context)
        if arm is not None:
            box = lay.box()
            box.label(text=f"{arm.name}: {len([o for o in arm.children if o.type == 'MESH'])} parts, {len(tiles.stored(arm))} tiles", icon="ARMATURE_DATA")
        lay.label(text="In Puppet: the avatar script cartoon_2d.rhai.")
        lay.separator()
        from . import vector
        vector.draw_panel(lay, context)


REPORT = "Theater Origami report"
CLASSES = (ORIGAMI_OT_make, ORIGAMI_OT_save_template, ORIGAMI_OT_export, ORIGAMI_PT_panel)
