"""An SVG's shapes as curves: each path, rectangle, circle… with its fill and
its line (colour, width), its points as cubic Béziers, in the drawing's units
(y down), in drawing order. Inkscape's layer and object names are kept: they
say what each shape is.

No Blender here: plain Python, tested on its own."""

import math
import re
import xml.etree.ElementTree as ET

INKSCAPE = "{http://www.inkscape.org/namespaces/inkscape}"
XLINK = "{http://www.w3.org/1999/xlink}"
SKIPPED = {"defs", "metadata", "namedview", "title", "desc", "clipPath", "mask", "symbol", "pattern",
           "marker", "style", "linearGradient", "radialGradient", "filter", "script", "foreignObject"}
# Names programs give by themselves: not names
AUTO_NAME = re.compile(r"^(path|g|rect|circle|ellipse|layer|use|polygon|polyline|line|text|tspan|svg|group|shape|image|object)[-_]?\d*$", re.I)


class Shape:
    def __init__(self, labels, fill, stroke, width, subpaths, order):
        self.labels = labels        # the names from the outermost group in, its own last ('' when none)
        self.fill = fill            # (r, g, b, a) 0..1, or None
        self.stroke = stroke        # (r, g, b, a) 0..1, or None
        self.width = width          # the line's width, drawing units
        self.subpaths = subpaths    # [([(x, y)...] points: p0, c1, c2, p1, c1, c2, p2…, closed)]
        self.order = order

    @property
    def name(self):
        return self.labels[-1] if self.labels else ""

    def points(self):
        return [p for sub, _ in self.subpaths for p in sub]

    def samples(self, steps=8):
        """Points on the drawn line itself (the control points stray off it)."""
        out = []
        for pts, _ in self.subpaths:
            out.append(pts[0])
            for k in range(0, len(pts) - 3, 3):
                p0, c1, c2, p1 = pts[k:k + 4]
                for i in range(1, steps + 1):
                    t = i / steps
                    u = 1 - t
                    out.append((p0[0] * u ** 3 + 3 * c1[0] * u * u * t + 3 * c2[0] * u * t * t + p1[0] * t ** 3,
                                p0[1] * u ** 3 + 3 * c1[1] * u * u * t + 3 * c2[1] * u * t * t + p1[1] * t ** 3))
        return out

    def box(self):
        pts = self.samples()
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)


# ---------------------------------------------------------------------------
# Colours

NAMED = {"black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000", "lime": "#00ff00",
         "blue": "#0000ff", "yellow": "#ffff00", "cyan": "#00ffff", "aqua": "#00ffff", "magenta": "#ff00ff",
         "fuchsia": "#ff00ff", "gray": "#808080", "grey": "#808080", "silver": "#c0c0c0", "maroon": "#800000",
         "olive": "#808000", "navy": "#000080", "purple": "#800080", "teal": "#008080", "orange": "#ffa500",
         "pink": "#ffc0cb", "brown": "#a52a2a", "gold": "#ffd700", "beige": "#f5f5dc", "salmon": "#fa8072",
         "tan": "#d2b48c", "violet": "#ee82ee", "indigo": "#4b0082", "crimson": "#dc143c", "coral": "#ff7f50",
         "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9", "lightgray": "#d3d3d3", "lightgrey": "#d3d3d3",
         "dimgray": "#696969", "dimgrey": "#696969", "khaki": "#f0e68c", "peachpuff": "#ffdab9",
         "currentcolor": "#000000"}


def colour(text, gradients=None):
    """(r, g, b, a) 0..1, or None for none. A gradient: its colours' average."""
    if text is None:
        return None
    t = text.strip()
    tl = t.lower()
    if not t or tl in ("none", "transparent"):
        return None
    m = re.match(r"url\(\s*['\"]?#([^)'\"]+)['\"]?\s*\)", t)
    if m:
        g = (gradients or {}).get(m.group(1))
        if g is None:
            rest = t[m.end():].strip()   # "url(#a) #ff0000": the fallback
            return colour(rest, gradients) if rest else (0.0, 0.0, 0.0, 1.0)
        return g
    tl = NAMED.get(tl, tl)
    if tl.startswith("#"):
        h = tl[1:]
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        try:
            v = [int(h[i:i + 2], 16) / 255 for i in range(0, len(h), 2)]
        except ValueError:
            return (0.0, 0.0, 0.0, 1.0)
        return (v[0], v[1], v[2], v[3] if len(v) > 3 else 1.0)
    m = re.match(r"rgba?\(([^)]*)\)", tl)
    if m:
        parts = [p.strip() for p in re.split(r"[,\s/]+", m.group(1)) if p.strip()]
        v = []
        for i, p in enumerate(parts[:4]):
            if p.endswith("%"):
                v.append(float(p[:-1]) / 100)
            else:
                v.append(float(p) / (255 if i < 3 else 1))
        while len(v) < 4:
            v.append(1.0)
        return tuple(v[:4])
    return (0.0, 0.0, 0.0, 1.0)


# ---------------------------------------------------------------------------
# Transforms: (a, b, c, d, e, f) as SVG's matrix()

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(m, n):
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2, a * e2 + c * f2 + e, b * e2 + d * f2 + f)


def apply(m, p):
    a, b, c, d, e, f = m
    return (a * p[0] + c * p[1] + e, b * p[0] + d * p[1] + f)


NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def transform(text):
    m = IDENTITY
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        v = [float(x) for x in NUMBER.findall(args)]
        if name == "matrix" and len(v) == 6:
            t = tuple(v)
        elif name == "translate" and v:
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale" and v:
            t = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate" and v:
            r = math.radians(v[0])
            t = (math.cos(r), math.sin(r), -math.sin(r), math.cos(r), 0, 0)
            if len(v) == 3:
                t = mul(mul((1, 0, 0, 1, v[1], v[2]), t), (1, 0, 0, 1, -v[1], -v[2]))
        elif name == "skewX" and v:
            t = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "skewY" and v:
            t = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        else:
            continue
        m = mul(m, t)
    return m


# ---------------------------------------------------------------------------
# Paths: every piece as cubic Béziers

def _tokens(d):
    for m in re.finditer(r"([MmLlHhVvCcSsQqTtAaZz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)|([01])", d):
        yield m.group(1) or m.group(2)


def _arc(p0, rx, ry, phi, large, sweep, p1):
    """SVG's arc as cubic pieces: [(c1, c2, end)]."""
    if rx == 0 or ry == 0 or p0 == p1:
        return [(p0, p1, p1)]
    rx, ry = abs(rx), abs(ry)
    cp, sp = math.cos(math.radians(phi)), math.sin(math.radians(phi))
    dx, dy = (p0[0] - p1[0]) / 2, (p0[1] - p1[1]) / 2
    x1, y1 = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = (x1 / rx) ** 2 + (y1 / ry) ** 2
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    k = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        k = -k
    cx1, cy1 = k * rx * y1 / ry, -k * ry * x1 / rx
    cx = cp * cx1 - sp * cy1 + (p0[0] + p1[0]) / 2
    cy = sp * cx1 + cp * cy1 + (p0[1] + p1[1]) / 2

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a
    t1 = ang(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
    dt = ang((x1 - cx1) / rx, (y1 - cy1) / ry, (-x1 - cx1) / rx, (-y1 - cy1) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    n = max(1, int(math.ceil(abs(dt) / (math.pi / 2) - 1e-9)))
    step = dt / n
    alpha = 4 / 3 * math.tan(step / 4)
    out = []

    def at(t):
        x, y = rx * math.cos(t), ry * math.sin(t)
        return (cp * x - sp * y + cx, sp * x + cp * y + cy)

    def tangent(t):
        x, y = -rx * math.sin(t), ry * math.cos(t)
        return (cp * x - sp * y, sp * x + cp * y)
    t = t1
    for i in range(n):
        a, b = at(t), at(t + step)
        ta, tb = tangent(t), tangent(t + step)
        c1 = (a[0] + alpha * ta[0], a[1] + alpha * ta[1])
        c2 = (b[0] - alpha * tb[0], b[1] - alpha * tb[1])
        out.append((c1, c2, b if i < n - 1 else p1))
        t += step
    return out


def path(d):
    """[(points, closed)]: points are p0, then (c1, c2, p) for each piece."""
    toks = list(_tokens(d or ""))
    subs = []
    cur, start = (0.0, 0.0), (0.0, 0.0)
    pts = None
    cmd = None
    last_c = None   # the last control point, for S / T
    last_q = None
    i = 0

    def num():
        nonlocal i
        v = float(toks[i])
        i += 1
        return v

    def flag():
        nonlocal i
        t = toks[i]
        # flags can run together: "a1 1 0 011 1" -> 0, 1, 1
        if len(t) > 1 and t[0] in "01" and not t.startswith(("0.", "1.")):
            toks[i] = t[1:]
            return int(t[0])
        i += 1
        return int(float(t))

    def finish(closed):
        nonlocal pts
        if pts and len(pts) > 1:
            subs.append((pts, closed))
        pts = None

    def line_to(p):
        nonlocal cur
        pts.extend([(cur[0] + (p[0] - cur[0]) / 3, cur[1] + (p[1] - cur[1]) / 3),
                    (cur[0] + 2 * (p[0] - cur[0]) / 3, cur[1] + 2 * (p[1] - cur[1]) / 3), p])
        cur = p
    while i < len(toks):
        t = toks[i]
        if re.match(r"[A-Za-z]", t):
            cmd = t
            i += 1
            if cmd in "Zz":
                if pts:
                    if math.dist(cur, start) > 1e-9:
                        line_to(start)
                    finish(True)
                cur = start
                last_c = last_q = None
                continue
        elif cmd is None:
            i += 1
            continue
        rel = cmd.islower()
        c = cmd.upper()
        ox, oy = (cur if rel else (0.0, 0.0))
        try:
            if c == "M":
                finish(False)
                p = (num() + ox, num() + oy)
                cur = start = p
                pts = [p]
                cmd = "l" if rel else "L"   # numbers after an M are lines
                last_c = last_q = None
            elif c == "L":
                if pts is None:
                    pts = [cur]
                    start = cur
                line_to((num() + ox, num() + oy))
                last_c = last_q = None
            elif c == "H":
                if pts is None:
                    pts = [cur]
                    start = cur
                line_to((num() + ox, cur[1]))
                last_c = last_q = None
            elif c == "V":
                if pts is None:
                    pts = [cur]
                    start = cur
                line_to((cur[0], num() + oy))
                last_c = last_q = None
            elif c in "CS":
                if pts is None:
                    pts = [cur]
                    start = cur
                if c == "C":
                    c1 = (num() + ox, num() + oy)
                else:
                    c1 = (2 * cur[0] - last_c[0], 2 * cur[1] - last_c[1]) if last_c else cur
                c2 = (num() + ox, num() + oy)
                p = (num() + ox, num() + oy)
                pts.extend([c1, c2, p])
                cur, last_c, last_q = p, c2, None
            elif c in "QT":
                if pts is None:
                    pts = [cur]
                    start = cur
                if c == "Q":
                    q = (num() + ox, num() + oy)
                else:
                    q = (2 * cur[0] - last_q[0], 2 * cur[1] - last_q[1]) if last_q else cur
                p = (num() + ox, num() + oy)
                pts.extend([(cur[0] + 2 / 3 * (q[0] - cur[0]), cur[1] + 2 / 3 * (q[1] - cur[1])),
                            (p[0] + 2 / 3 * (q[0] - p[0]), p[1] + 2 / 3 * (q[1] - p[1])), p])
                cur, last_q, last_c = p, q, None
            elif c == "A":
                if pts is None:
                    pts = [cur]
                    start = cur
                rx, ry, phi = num(), num(), num()
                large, sweep = flag(), flag()
                p = (num() + ox, num() + oy)
                for c1, c2, e in _arc(cur, rx, ry, phi, large, sweep, p):
                    pts.extend([c1, c2, e])
                cur = p
                last_c = last_q = None
            else:
                i += 1
        except (IndexError, ValueError):
            break
    finish(False)
    return subs


def ellipse(cx, cy, rx, ry):
    k = 0.5522847498
    return f"M{cx + rx},{cy} C{cx + rx},{cy + k * ry} {cx + k * rx},{cy + ry} {cx},{cy + ry} " \
           f"C{cx - k * rx},{cy + ry} {cx - rx},{cy + k * ry} {cx - rx},{cy} " \
           f"C{cx - rx},{cy - k * ry} {cx - k * rx},{cy - ry} {cx},{cy - ry} " \
           f"C{cx + k * rx},{cy - ry} {cx + rx},{cy - k * ry} {cx + rx},{cy} Z"


def rect(x, y, w, h, rx, ry):
    if rx <= 0 and ry <= 0:
        return f"M{x},{y} H{x + w} V{y + h} H{x} Z"
    rx = ry if rx <= 0 else rx
    ry = rx if ry <= 0 else ry
    rx, ry = min(rx, w / 2), min(ry, h / 2)
    return (f"M{x + rx},{y} H{x + w - rx} A{rx},{ry} 0 0 1 {x + w},{y + ry} V{y + h - ry} "
            f"A{rx},{ry} 0 0 1 {x + w - rx},{y + h} H{x + rx} A{rx},{ry} 0 0 1 {x},{y + h - ry} "
            f"V{y + ry} A{rx},{ry} 0 0 1 {x + rx},{y} Z")


# ---------------------------------------------------------------------------
# Styles

INHERITED = ("fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity", "visibility", "fill-rule")


def _style(text):
    out = {}
    for item in (text or "").split(";"):
        if ":" in item:
            k, v = item.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _css(root):
    """Class rules from <style>: {'.cls-1': {...}} (Illustrator writes these)."""
    rules = {}
    for el in root.iter():
        if el.tag.split("}")[-1] == "style" and el.text:
            text = re.sub(r"/\*.*?\*/", "", el.text, flags=re.S)
            for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", text):
                st = _style(body)
                for s in sel.split(","):
                    rules.setdefault(s.strip(), {}).update(st)
    return rules


def _length(v, default=0.0):
    m = NUMBER.match((v or "").strip())
    return float(m.group(0)) if m else default


def _gradients(root):
    by_id = {el.get("id"): el for el in root.iter() if el.tag.split("}")[-1] in ("linearGradient", "radialGradient") and el.get("id")}
    out = {}
    for gid, el in by_id.items():
        seen = set()
        g = el
        stops = []
        while g is not None and not stops and id(g) not in seen:
            seen.add(id(g))
            stops = [s for s in g if s.tag.split("}")[-1] == "stop"]
            href = (g.get(XLINK + "href") or g.get("href") or "").lstrip("#")
            g = by_id.get(href) if not stops else None
        cols = []
        for s in stops:
            st = _style(s.get("style"))
            c = colour(st.get("stop-color", s.get("stop-color", "#000")))
            a = float(st.get("stop-opacity", s.get("stop-opacity", "1")) or 1)
            if c:
                cols.append((c[0], c[1], c[2], c[3] * a))
        if cols:
            out[gid] = tuple(sum(c[i] for c in cols) / len(cols) for i in range(4))
    return out


# ---------------------------------------------------------------------------
# Reading

def read(path_or_text):
    """(shapes, notes). The shapes back to front, their points in the
    drawing's units (y down)."""
    if path_or_text.lstrip().startswith("<"):
        root = ET.fromstring(path_or_text)
    else:
        root = ET.parse(path_or_text).getroot()
    rules = _css(root)
    gradients = _gradients(root)
    shapes, notes = [], []
    used_gradient = [False]
    seen_text = [0]
    seen_use = [0]
    seen_image = [0]
    seen_hidden = []

    def label(el):
        n = el.get(INKSCAPE + "label")
        if n:
            return n
        n = el.get("id") or ""
        return "" if AUTO_NAME.match(n) else n

    def walk(el, m, style, opacity, labels):
        tag = el.tag.split("}")[-1]
        if tag in SKIPPED:
            return
        own = {}
        for k in ("fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity", "opacity", "display", "visibility", "fill-rule"):
            if el.get(k) is not None:
                own[k] = el.get(k)
        for cls in (el.get("class") or "").split():
            own.update(rules.get("." + cls, {}))
        if el.get("id") and ("#" + el.get("id")) in rules:
            own.update(rules["#" + el.get("id")])
        own.update(_style(el.get("style")))
        st = {k: v for k, v in style.items() if k in INHERITED}
        st.update(own)
        name = label(el)
        if own.get("display", "").strip() == "none" or st.get("visibility", "").strip() in ("hidden", "collapse"):
            if name and tag != "svg":
                seen_hidden.append(name)
            return
        m = mul(m, transform(el.get("transform")))
        op = opacity * float(own.get("opacity", "1") or 1)
        if tag in ("svg", "g", "a", "switch"):
            here = labels + [name] if (name and tag != "svg") else labels
            for child in el:
                walk(child, m, st, op, here)
            return
        if tag == "text":
            seen_text[0] += 1
            return
        if tag == "use":
            seen_use[0] += 1
            return
        if tag == "image":
            seen_image[0] += 1
            return
        d = None
        if tag == "path":
            d = el.get("d")
        elif tag == "rect":
            w, h = _length(el.get("width")), _length(el.get("height"))
            if w > 0 and h > 0:
                d = rect(_length(el.get("x")), _length(el.get("y")), w, h, _length(el.get("rx"), -1), _length(el.get("ry"), -1))
        elif tag == "circle":
            r = _length(el.get("r"))
            if r > 0:
                d = ellipse(_length(el.get("cx")), _length(el.get("cy")), r, r)
        elif tag == "ellipse":
            rx, ry = _length(el.get("rx")), _length(el.get("ry"))
            if rx > 0 and ry > 0:
                d = ellipse(_length(el.get("cx")), _length(el.get("cy")), rx, ry)
        elif tag == "line":
            d = f"M{_length(el.get('x1'))},{_length(el.get('y1'))} L{_length(el.get('x2'))},{_length(el.get('y2'))}"
        elif tag in ("polyline", "polygon"):
            v = [float(x) for x in NUMBER.findall(el.get("points") or "")]
            if len(v) >= 4:
                d = "M" + " L".join(f"{v[i]},{v[i + 1]}" for i in range(0, len(v) - 1, 2)) + (" Z" if tag == "polygon" else "")
        if not d:
            return
        subs = path(d)
        if not subs:
            return
        subs = [([apply(m, p) for p in pts], closed) for pts, closed in subs]
        fill_text = st.get("fill", "black")
        if "url(" in fill_text or "url(" in st.get("stroke", ""):
            used_gradient[0] = True
        fill = colour(fill_text, gradients)
        if fill is not None:
            fill = (fill[0], fill[1], fill[2], fill[3] * float(st.get("fill-opacity", "1") or 1) * op)
            if not any(closed or len(pts) > 4 for pts, closed in subs):
                fill = None   # a single straight line has no inside
        stroke = colour(st.get("stroke"), gradients)
        width = _length(st.get("stroke-width"), 1.0)
        if stroke is not None:
            stroke = (stroke[0], stroke[1], stroke[2], stroke[3] * float(st.get("stroke-opacity", "1") or 1) * op)
            scale = math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
            width *= scale
            if width <= 0:
                stroke = None
        if fill is None and stroke is None:
            return
        shapes.append(Shape(labels + [name], fill, stroke, width, subs, len(shapes)))

    walk(root, IDENTITY, {}, 1.0, [])
    if used_gradient[0]:
        notes.append("gradients are drawn in one colour (their colours' average)")
    if seen_text[0]:
        notes.append(f"{seen_text[0]} text(s) left out: turn text into paths first (Inkscape: Path > Object to Path)")
    if seen_use[0]:
        notes.append(f"{seen_use[0]} clone(s) left out: unlink them first (Inkscape: Edit > Clone > Unlink Clone)")
    if seen_image[0]:
        notes.append(f"{seen_image[0]} picture(s) inside the SVG left out: only drawn shapes are kept")
    if seen_hidden:
        notes.append("hidden, left out: " + ", ".join(sorted(set(seen_hidden))[:12]))
    return shapes, notes
