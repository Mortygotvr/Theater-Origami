"""Layered drawings read as one tree of named layers, whatever made them:

- PSD (Clip Studio Paint, Krita, Photoshop, Affinity, Procreate, …): its
  layers and folders, hidden ones left out, folders flattened as the program
  shows them (opacity, clipping, layer masks; Normal, Multiply, Screen, Add);
- SVG (Inkscape): its layers and sub-layers (inkscape:label), each drawn by
  Inkscape when it's installed, else by Microsoft Edge (Windows);
- a folder of PNGs, one picture per layer, the canvas' size: back to front
  by the number their names start with (01_hair_back.png); a sub-folder is a
  folder of layers.

Each layer gives its picture as (RGBA uint8 array, left, top) on the canvas.
Nothing here needs Blender (numpy and the standard library only)."""

import os
import re
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib

import numpy as np


class Node:
    """A layer (no children) or a folder of layers, back to front."""

    def __init__(self, name, children=None, picture=None):
        self.name = name
        self.children = children if children is not None else []
        self._picture = picture     # () -> (rgba, x, y) or None
        self._cached = None
        # Hidden in the program: left out, except as a drawn state (a mouth's
        # other shapes are kept hidden while drawing)
        self.hidden = False

    @property
    def is_folder(self):
        return self._picture is None or bool(self.children)

    def picture(self):
        """(rgba uint8 [h, w, 4], left, top) on the canvas; None when empty."""
        if self._cached is None:
            self._cached = (self._picture() if self._picture else None) or False
        return self._cached or None

    def __repr__(self):
        return f"Node({self.name!r}, {len(self.children)} children)"


class Drawing:
    def __init__(self, width, height, layers, notes=None):
        self.width, self.height = width, height
        self.layers = layers        # top-level Nodes, back to front
        self.notes = notes or []    # what was read only roughly


def read(path, inkscape=""):
    """The drawing at `path`: a .psd/.psb, an .svg, or a folder of PNGs."""
    if os.path.isdir(path):
        return read_folder(path)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".psd", ".psb"):
        with open(path, "rb") as f:
            return read_psd(f.read())
    if ext == ".svg":
        return read_svg(path, inkscape)
    raise ValueError(f"{os.path.basename(path)}: not a PSD, an SVG or a folder of PNGs")


# ---------------------------------------------------------------------------
# Pictures put together (straight alpha, float 0-1 while working)

def crop(rgba, x, y):
    """The picture cut to what isn't clear (None when nothing shows)."""
    a = rgba[..., 3]
    rows, cols = np.where(a.any(1))[0], np.where(a.any(0))[0]
    if len(rows) == 0:
        return None
    r0, r1, c0, c1 = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
    return np.ascontiguousarray(rgba[r0:r1, c0:c1]), x + int(c0), y + int(r0)


BLENDS = {"norm", "mul ", "scrn", "lddg", "lite", "dark", "pass"}


def _blend(dst, src, mode):
    """`src` (float RGBA) over `dst` with a PSD blend mode, in place."""
    sa = src[..., 3:4]
    da = dst[..., 3:4]
    s, d = src[..., :3], dst[..., :3]
    if mode == "mul ":
        mixed = s * d
    elif mode == "scrn":
        mixed = 1 - (1 - s) * (1 - d)
    elif mode == "lddg":
        mixed = np.minimum(s + d, 1)
    elif mode == "lite":
        mixed = np.maximum(s, d)
    elif mode == "dark":
        mixed = np.minimum(s, d)
    else:
        mixed = s
    # Where there's nothing under it, it shows as it is
    colour = s * (1 - da) + mixed * da
    out_a = sa + da * (1 - sa)
    rgb = (colour * sa + d * da * (1 - sa)) / np.maximum(out_a, 1e-6)
    dst[..., :3] = np.where(out_a > 0, rgb, d)
    dst[..., 3:4] = out_a


# ---------------------------------------------------------------------------
# PSD

class _Reader:
    def __init__(self, data):
        self.d, self.p = data, 0

    def take(self, n):
        out = self.d[self.p:self.p + n]
        if len(out) < n:
            raise ValueError("the PSD ends too soon (damaged?)")
        self.p += n
        return out

    def u8(self):
        return self.take(1)[0]

    def u16(self):
        return struct.unpack(">H", self.take(2))[0]

    def i16(self):
        return struct.unpack(">h", self.take(2))[0]

    def u32(self):
        return struct.unpack(">I", self.take(4))[0]

    def i32(self):
        return struct.unpack(">i", self.take(4))[0]

    def u64(self):
        return struct.unpack(">Q", self.take(8))[0]


def _packbits(data, size):
    out = bytearray()
    i, n = 0, len(data)
    while i < n and len(out) < size:
        c = data[i]
        i += 1
        if c < 128:
            out += data[i:i + c + 1]
            i += c + 1
        elif c > 128:
            out += bytes([data[i]]) * (257 - c)
            i += 1
    return bytes(out[:size]).ljust(size, b"\0")


def _channel(raw, w, h, depth, psb):
    """One channel's samples (uint8 [h, w]) from its data (compression first)."""
    if w <= 0 or h <= 0:
        return np.zeros((max(h, 0), max(w, 0)), np.uint8)
    kind = struct.unpack(">H", raw[:2])[0]
    body = raw[2:]
    per = depth // 8
    size = w * h * per
    if kind == 0:
        data = body[:size]
    elif kind == 1:
        cs = 4 if psb else 2
        counts = np.frombuffer(body[:h * cs], ">u4" if psb else ">u2").astype(np.int64)
        at, rows = h * cs, []
        for c in counts:
            rows.append(_packbits(body[at:at + c], w * per))
            at += c
        data = b"".join(rows)
    elif kind in (2, 3):
        data = zlib.decompress(body)
        if kind == 3:
            arr = np.frombuffer(data, ">u2" if per == 2 else np.uint8)[:w * h].reshape(h, w)
            arr = np.cumsum(arr, axis=1, dtype=np.uint16 if per == 2 else np.uint8)
            data = arr.astype(">u2" if per == 2 else np.uint8).tobytes()
    else:
        raise ValueError(f"a PSD channel compressed in a way not known ({kind})")
    data = data.ljust(size, b"\0")[:size]
    if per == 1:
        return np.frombuffer(data, np.uint8).reshape(h, w)
    if per == 2:
        return (np.frombuffer(data, ">u2").reshape(h, w) >> 8).astype(np.uint8)
    return (np.clip(np.frombuffer(data, ">f4").reshape(h, w), 0, 1) * 255).astype(np.uint8)


def read_psd(data):
    r = _Reader(data)
    if r.take(4) != b"8BPS":
        raise ValueError("not a PSD file")
    version = r.u16()
    psb = version == 2
    r.take(6)
    r.u16()  # channels
    height, width, depth, mode = r.u32(), r.u32(), r.u16(), r.u16()
    if depth not in (8, 16, 32):
        raise ValueError(f"a PSD of {depth} bits a channel: save it in 8 or 16")
    if mode not in (1, 3):
        raise ValueError("the PSD isn't RGB (CMYK, indexed…): save it as RGB")
    r.take(r.u32())   # colour mode data
    r.take(r.u32())   # image resources
    long = r.u64 if psb else r.u32
    lm_len = long()
    lm_end = r.p + lm_len
    notes = []
    if lm_len == 0:
        raise ValueError("the PSD has no layers (saved flattened?)")
    li_len = long()
    li_end = r.p + li_len
    count = abs(r.i16()) if li_len else 0
    records = []
    for _ in range(count):
        top, left, bottom, right = r.i32(), r.i32(), r.i32(), r.i32()
        chans = [(r.i16(), long()) for _ in range(r.u16())]
        r.take(4)
        blend = r.take(4).decode("latin-1")
        opacity, clipping, flags = r.u8(), r.u8(), r.u8()
        r.u8()
        extra_len = r.u32()
        extra_end = r.p + extra_len
        mask = None
        mlen = r.u32()
        if mlen >= 20:
            m = _Reader(r.take(mlen))
            mt, ml, mb, mr = m.i32(), m.i32(), m.i32(), m.i32()
            default, mflags = m.u8(), m.u8()
            if not mflags & 2:   # not turned off
                mask = (mt, ml, mb, mr, default)
        else:
            r.take(mlen)
        r.take(r.u32())   # blending ranges
        n = r.u8()
        name = r.take(n).decode("latin-1", "replace")
        r.take((4 - (n + 1) % 4) % 4)
        section = 0
        while r.p + 12 <= extra_end:
            sig = r.take(4)
            if sig not in (b"8BIM", b"8B64"):
                break
            key = r.take(4).decode("latin-1")
            big = psb and key in ("LMsk", "Lr16", "Lr32", "Layr", "Mt16", "Mt32", "Mtrn", "Alph", "FMsk", "lnk2", "FEid", "FXid", "PxSD")
            ln = r.u64() if big else r.u32()
            block = r.take(ln)
            if key == "luni" and len(block) >= 4:
                k = struct.unpack(">I", block[:4])[0]
                name = block[4:4 + 2 * k].decode("utf-16-be", "replace").rstrip("\0")
            elif key in ("lsct", "lsdk") and len(block) >= 4:
                section = struct.unpack(">I", block[:4])[0]
                if len(block) >= 12 and block[4:8] == b"8BIM":
                    blend = block[8:12].decode("latin-1")
            if ln % 2 and r.p < extra_end and r.d[r.p:r.p + 4] not in (b"8BIM", b"8B64"):
                r.take(1)
        r.p = extra_end
        records.append(dict(name=name, rect=(top, left, bottom, right), chans=chans, blend=blend, opacity=opacity / 255,
                            clipping=clipping == 1, visible=not flags & 2, section=section, mask=mask))
    # The channels' data, layer after layer, in the records' order
    for rec in records:
        top, left, bottom, right = rec["rect"]
        got = {}
        for cid, ln in rec["chans"]:
            raw = r.take(ln)
            if cid == -2 and rec["mask"]:
                mt, ml, mb, mr, _ = rec["mask"]
                got[cid] = _channel(raw, mr - ml, mb - mt, depth, psb)
            elif cid >= -1:
                got[cid] = _channel(raw, right - left, bottom - top, depth, psb)
        rec["data"] = got
    r.p = li_end
    del lm_end

    def picture_of(rec):
        def make():
            top, left, bottom, right = rec["rect"]
            h, w = bottom - top, right - left
            if h <= 0 or w <= 0:
                return None
            ch = rec["data"]
            grey = ch.get(0, np.zeros((h, w), np.uint8))
            rgb = [ch.get(i, grey) for i in (0, 1, 2)] if mode == 3 else [grey] * 3
            alpha = ch.get(-1, np.full((h, w), 255, np.uint8))
            rgba = np.dstack(rgb + [alpha]).astype(np.uint8)
            if rec["mask"] and -2 in ch:
                mt, ml, mb, mr, default = rec["mask"]
                full = np.full((h, w), default, np.float32)
                y0, x0 = max(mt, top), max(ml, left)
                y1, x1 = min(mb, bottom), min(mr, right)
                if y1 > y0 and x1 > x0:
                    full[y0 - top:y1 - top, x0 - left:x1 - left] = ch[-2][y0 - mt:y1 - mt, x0 - ml:x1 - ml]
                rgba[..., 3] = (rgba[..., 3] * (full / 255)).astype(np.uint8)
            if rec["opacity"] < 1:
                rgba[..., 3] = (rgba[..., 3] * rec["opacity"] + 0.5).astype(np.uint8)
            return crop(rgba, left, top)
        return make

    # Bottom to top: a divider (3) opens a folder, its folder record (1, 2) closes it
    stack = [[]]
    meta = {}
    for rec in records:
        if rec["section"] == 3:
            stack.append([])
        elif rec["section"] in (1, 2):
            kids = stack.pop() if len(stack) > 1 else []
            node = Node(rec["name"], kids)
            meta[id(node)] = rec
            stack[-1].append(node)
        else:
            node = Node(rec["name"], picture=picture_of(rec))
            meta[id(node)] = rec
            stack[-1].append(node)
    top_level = stack[0]

    def visible(nodes):
        for n in nodes:
            n.hidden = not meta.get(id(n), {}).get("visible", True)
            visible(n.children)
        return nodes

    def flatten(node):
        """A folder as the program shows it: its layers put together."""
        kids = [k for k in node.children if not k.hidden]
        pics = []
        for k in kids:
            pic = k.picture()
            rec = meta.get(id(k), {})
            pics.append((pic, rec))
        boxes = [(p[1], p[2], p[1] + p[0].shape[1], p[2] + p[0].shape[0]) for p, _ in pics if p is not None]
        if not boxes:
            return None
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        canvas = np.zeros((y1 - y0, x1 - x0, 4), np.float32)
        base_alpha = None
        for (pic, rec) in pics:
            blend = rec.get("blend", "norm")
            if blend not in BLENDS and f"blend {blend}" not in notes:
                notes.append(f"blend {blend}")
            layer = np.zeros_like(canvas)
            if pic is not None:
                rgba, lx, ly = pic
                layer[ly - y0:ly - y0 + rgba.shape[0], lx - x0:lx - x0 + rgba.shape[1]] = rgba / 255.0
            # (its opacity is in its picture)
            if rec.get("clipping") and base_alpha is not None:
                layer[..., 3] *= base_alpha
            else:
                base_alpha = layer[..., 3].copy()
            _blend(canvas, layer, blend)
        out = (np.clip(canvas, 0, 1) * 255 + 0.5).astype(np.uint8)
        return crop(out, x0, y0)

    def give_folders(nodes):
        for n in nodes:
            if n.children or meta.get(id(n), {}).get("section") in (1, 2):
                give_folders(n.children)
                n._picture = (lambda n=n: flatten(n))
                rec = meta.get(id(n), {})
                if rec.get("opacity", 1) < 1:
                    inner = n._picture
                    n._picture = (lambda inner=inner, o=rec["opacity"]: _faded(inner(), o))

    nodes = visible(top_level)
    give_folders(nodes)
    # Clipped layers at the top level (or in folders) go onto their base
    nodes = _clip_onto_bases(nodes, meta)
    return Drawing(width, height, nodes, notes)


def _faded(pic, opacity):
    if pic is None:
        return None
    rgba, x, y = pic
    rgba = rgba.copy()
    rgba[..., 3] = (rgba[..., 3] * opacity).astype(np.uint8)
    return rgba, x, y


def _clip_onto_bases(nodes, meta):
    """A clipped layer (a clipping mask) is part of the layer under it: the
    two become one, as the program shows them."""
    out = []
    for n in nodes:
        rec = meta.get(id(n), {})
        if rec.get("clipping") and out:
            base = out[-1]
            prev = base._picture
            mine = n._picture
            blend = rec.get("blend", "norm")

            def joined(prev=prev, mine=mine, blend=blend):
                b = prev() if prev else None
                c = mine() if mine else None
                if b is None:
                    return None
                rgba, x, y = b
                canvas = rgba / 255.0
                if c is not None:
                    crgba, cx, cy = c
                    layer = np.zeros_like(canvas)
                    ys, xs = slice(max(cy - y, 0), max(min(cy - y + crgba.shape[0], canvas.shape[0]), 0)), slice(max(cx - x, 0), max(min(cx - x + crgba.shape[1], canvas.shape[1]), 0))
                    src = crgba[ys.start - (cy - y):ys.stop - (cy - y), xs.start - (cx - x):xs.stop - (cx - x)] / 255.0
                    layer[ys, xs] = src
                    layer[..., 3] *= canvas[..., 3]
                    keep = canvas[..., 3].copy()
                    _blend(canvas, layer, blend)
                    canvas[..., 3] = keep
                return (np.clip(canvas, 0, 1) * 255 + 0.5).astype(np.uint8), x, y
            base._picture = joined
            base._cached = None
            continue
        if n.children:
            n.children = _clip_onto_bases(n.children, meta)
        out.append(n)
    return out


# ---------------------------------------------------------------------------
# SVG (Inkscape layers)

INK = "{http://www.inkscape.org/namespaces/inkscape}"
SVGNS = "{http://www.w3.org/2000/svg}"


def find_inkscape(given=""):
    for p in [given, shutil.which("inkscape") or "", r"C:\Program Files\Inkscape\bin\inkscape.exe",
              "/Applications/Inkscape.app/Contents/MacOS/inkscape", "/usr/bin/inkscape", "/snap/bin/inkscape"]:
        if p and os.path.isfile(p):
            return p
    return ""


def store_inkscape():
    """Inkscape from the Microsoft Store is there: Windows lets no other
    program run it (it has no command), so it can't draw for us."""
    packages = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages")
    try:
        return any("inkscape" in n.lower() for n in os.listdir(packages))
    except OSError:
        return False


def find_edge():
    for p in [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]:
        if os.path.isfile(p):
            return p
    return ""


def _length(v, default):
    """An SVG length in px (mm, cm, in, pt too)."""
    if not v:
        return default
    m = re.match(r"\s*([\d.eE+-]+)\s*([a-z%]*)", v)
    if not m:
        return default
    n, unit = float(m.group(1)), m.group(2)
    return n * {"mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96, "pt": 96 / 72, "pc": 16, "": 1, "px": 1}.get(unit, 1)


def read_svg(path, inkscape="", longest=2400):
    """Inkscape's layers (groups with inkscape:groupmode="layer"), each drawn
    alone at `longest` pixels along the page's longer side."""
    ET.register_namespace("", SVGNS[1:-1])
    ET.register_namespace("inkscape", INK[1:-1])
    ET.register_namespace("sodipodi", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(path)
    root = tree.getroot()
    vb = [float(v) for v in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if v] if root.get("viewBox") else []
    pw, ph = _length(root.get("width"), vb[2] if vb else 1000), _length(root.get("height"), vb[3] if vb else 1000)
    if not vb:
        vb = [0, 0, pw, ph]
    k = longest / max(pw, ph)
    width, height = round(pw * k), round(ph * k)
    ink = find_inkscape(inkscape)
    edge = "" if ink else find_edge()
    if not ink and not edge:
        raise ValueError("Drawing an SVG needs Inkscape (inkscape.org): install it, or set its path")
    work = tempfile.mkdtemp(prefix="theater_svg_")
    layers = []   # every layer element, for hiding the others
    ids = {}

    def is_layer(e):
        return e.tag == SVGNS + "g" and e.get(INK + "groupmode") == "layer"

    def walk(e):
        out = []
        for c in list(e):
            if not is_layer(c):
                continue
            style = c.get("style", "")
            layers.append(c)
            ids[id(c)] = len(layers) - 1
            kids = walk(c)
            name = c.get(INK + "label") or c.get("id") or "layer"
            node = Node(name, kids, picture=(lambda c=c: draw(c)))
            node.hidden = "display:none" in style.replace(" ", "")
            out.append(node)
        return out

    def draw(element):
        """The page with only `element` (and what it's in) showing."""
        keep = set()
        e = element
        parents = {c: p for p in root.iter() for c in p}
        while e is not None and e is not root:
            keep.add(id(e))
            e = parents.get(e)
        under = {id(x) for x in element.iter()}
        saved = []
        for el in layers:
            if id(el) in keep:
                # It and what it's in show, even when hidden in Inkscape
                saved.append((el, el.get("style")))
                el.set("style", re.sub(r"display\s*:\s*none", "display:inline", el.get("style") or ""))
                continue
            if id(el) in under:
                if "display:none" in (el.get("style") or "").replace(" ", ""):
                    continue
                continue
            saved.append((el, el.get("style")))
            el.set("style", (el.get("style") or "") + ";display:none")
        # Drawing outside layers (on the page itself) belongs to no layer
        loose = [c for c in list(root) if c.tag != SVGNS + "defs" and not is_layer(c) and c.tag.startswith(SVGNS) and c.tag[len(SVGNS):] in ("g", "path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "text", "image", "use")]
        for c in loose:
            saved.append((c, c.get("style")))
            c.set("style", (c.get("style") or "") + ";display:none")
        n = ids[id(element)]
        svg = os.path.join(work, f"l{n}.svg")
        png = os.path.join(work, f"l{n}.png")
        tree.write(svg, encoding="utf-8", xml_declaration=True)
        for el, style in saved:
            if style is None:
                el.attrib.pop("style", None)
            else:
                el.set("style", style)
        if ink:
            subprocess.run([ink, svg, "--export-type=png", f"--export-filename={png}", "--export-area-page",
                            f"--export-width={width}", f"--export-height={height}", "--export-background-opacity=0"],
                           check=True, capture_output=True, timeout=180)
        else:
            html = os.path.join(work, f"l{n}.html")
            with open(svg, encoding="utf-8") as f:
                body = f.read()
            body = re.sub(r"<\?xml[^>]*\?>", "", body)
            body = re.sub(r"<svg\b", f'<svg style="display:block" preserveAspectRatio="none"', body, count=1)
            body = re.sub(r'(<svg\b[^>]*?)\swidth="[^"]*"', r"\1", body, count=1)
            body = re.sub(r'(<svg\b[^>]*?)\sheight="[^"]*"', r"\1", body, count=1)
            body = body.replace("<svg ", f'<svg width="{width}" height="{height}" ', 1)
            if "viewBox" not in body.split(">", 1)[0]:
                body = body.replace("<svg ", f'<svg viewBox="{vb[0]} {vb[1]} {vb[2]} {vb[3]}" ', 1)
            with open(html, "w", encoding="utf-8") as f:
                f.write(f'<html><body style="margin:0;background:transparent">{body}</body></html>')
            subprocess.run([edge, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                            f"--user-data-dir={os.path.join(work, 'edge')}", "--default-background-color=00000000",
                            f"--window-size={width},{height + 200}", f"--screenshot={png}", "file:///" + html.replace("\\", "/")],
                           check=True, capture_output=True, timeout=180)
        rgba = read_png(png)[:height, :width]
        return crop(np.ascontiguousarray(rgba), 0, 0)

    nodes = walk(root)
    if not nodes:
        raise ValueError("the SVG has no layers: make them in Inkscape (Layer > Add Layer), one a part")
    if ink:
        note = "drawn by Inkscape"
    elif store_inkscape():
        note = ("drawn by Edge: Inkscape from the Microsoft Store can't be run by other programs. For Inkscape's own "
                "drawing (filters, some text), install it from inkscape.org too, or set its path")
    else:
        note = "drawn by Edge (Inkscape not found: install it from inkscape.org for Inkscape's own drawing)"
    return Drawing(width, height, nodes, [note])


# ---------------------------------------------------------------------------
# PNG (a small reader: 8-bit RGB/RGBA/grey, as painting programs save them)

def read_png(path):
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{os.path.basename(path)}: not a PNG")
    p, idat, info, palette, trns = 8, [], None, None, None
    while p < len(data):
        n, kind = struct.unpack(">I4s", data[p:p + 8])
        chunk = data[p + 8:p + 8 + n]
        p += 12 + n
        if kind == b"IHDR":
            info = struct.unpack(">IIBBBBB", chunk)
        elif kind == b"PLTE":
            palette = np.frombuffer(chunk, np.uint8).reshape(-1, 3)
        elif kind == b"tRNS":
            trns = np.frombuffer(chunk, np.uint8)
        elif kind == b"IDAT":
            idat.append(chunk)
        elif kind == b"IEND":
            break
    w, h, depth, colour, _, _, interlace = info
    if interlace:
        raise ValueError(f"{os.path.basename(path)}: an interlaced PNG (save it without)")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[colour]
    per = max(1, channels * depth // 8)
    raw = zlib.decompress(b"".join(idat))
    stride = (w * channels * depth + 7) // 8
    out = np.zeros((h, stride), np.uint8)
    prev = np.zeros(stride, np.int32)
    at = 0
    for y in range(h):
        f = raw[at]
        line = np.frombuffer(raw, np.uint8, stride, at + 1).astype(np.int32)
        at += stride + 1
        if f == 0:
            cur = line
        elif f == 2:
            cur = (line + prev) & 255
        else:
            cur = np.zeros(stride, np.int32)
            for i in range(stride):
                a = cur[i - per] if i >= per else 0
                b = prev[i]
                c = prev[i - per] if i >= per else 0
                if f == 1:
                    v = a
                elif f == 3:
                    v = (a + b) >> 1
                else:
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    v = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                cur[i] = (line[i] + v) & 255
        out[y] = cur
        prev = cur
    if depth == 16:
        px = out.reshape(h, w, channels * 2)[..., 0::2]
    elif depth == 8:
        px = out.reshape(h, w, channels)
    else:
        bits = np.unpackbits(out, axis=1)[:, :w * depth].reshape(h, w, depth)
        px = (bits * (1 << np.arange(depth - 1, -1, -1))).sum(2).astype(np.uint8)[..., None]
        if colour == 0:
            px = (px.astype(np.int32) * 255 // ((1 << depth) - 1)).astype(np.uint8)
    if colour == 3:
        idx = px[..., 0]
        rgb = palette[idx]
        alpha = np.full((h, w), 255, np.uint8)
        if trns is not None:
            t = np.full(256, 255, np.uint8)
            t[:len(trns)] = trns
            alpha = t[idx]
        return np.dstack([rgb, alpha])
    if channels == 1:
        return np.dstack([px[..., 0]] * 3 + [np.full((h, w), 255, np.uint8)])
    if channels == 2:
        return np.dstack([px[..., 0]] * 3 + [px[..., 1]])
    if channels == 3:
        return np.dstack([px, np.full((h, w), 255, np.uint8)])
    return np.ascontiguousarray(px)


def _order_key(name):
    m = re.match(r"\s*(\d+)", name)
    return (int(m.group(1)) if m else 10 ** 9, name.lower())


def _stem(name):
    """A file's name without its order number and extension."""
    stem = os.path.splitext(name)[0]
    return re.sub(r"^\s*\d+\s*[-_. ]\s*", "", stem) or stem


def read_folder(path):
    size = [0, 0]

    def walk(folder):
        out = []
        for name in sorted(os.listdir(folder), key=_order_key):
            full = os.path.join(folder, name)
            if os.path.isdir(full):
                out.append(Node(_stem(name), walk(full)))
            elif name.lower().endswith(".png"):
                rgba = read_png(full)
                size[0], size[1] = max(size[0], rgba.shape[1]), max(size[1], rgba.shape[0])
                out.append(Node(_stem(name), picture=(lambda rgba=rgba: crop(rgba, 0, 0))))
        return out
    nodes = walk(path)
    if not nodes:
        raise ValueError("the folder has no PNG layers")

    def flatten_folders(nodes):
        for n in nodes:
            if n.children:
                flatten_folders(n.children)
                n._picture = (lambda n=n: _over([k.picture() for k in n.children if not k.hidden]))
    flatten_folders(nodes)
    return Drawing(size[0], size[1], nodes)


def _over(pics):
    """Pictures one over the other (normal blending)."""
    pics = [p for p in pics if p is not None]
    if not pics:
        return None
    x0, y0 = min(p[1] for p in pics), min(p[2] for p in pics)
    x1, y1 = max(p[1] + p[0].shape[1] for p in pics), max(p[2] + p[0].shape[0] for p in pics)
    canvas = np.zeros((y1 - y0, x1 - x0, 4), np.float32)
    for rgba, x, y in pics:
        layer = np.zeros_like(canvas)
        layer[y - y0:y - y0 + rgba.shape[0], x - x0:x - x0 + rgba.shape[1]] = rgba / 255.0
        _blend(canvas, layer, "norm")
    return crop((np.clip(canvas, 0, 1) * 255 + 0.5).astype(np.uint8), x0, y0)
