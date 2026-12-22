"""A small PSD writer (the 2D template, and the tests): RGB 8-bit layers (RLE or raw), folders,
clipping, hidden layers. layers: back to front, each
{"name", "rgba" (uint8 [h, w, 4]), "x", "y", "hidden", "clip", "opacity"} or
{"name", "folder": [...]} ."""
import struct
import numpy as np


def _pascal(name):
    b = name.encode("latin-1", "replace")[:255]
    s = bytes([len(b)]) + b
    return s + b"\0" * ((4 - len(s) % 4) % 4)


def _rle_row(row):
    out = bytearray()
    i = 0
    n = len(row)
    while i < n:
        j = i
        while j < n and j - i < 128 and row[j] == row[i]:
            j += 1
        if j - i >= 3:
            out += bytes([257 - (j - i)]) + bytes([row[i]])
            i = j
        else:
            j = i
            while j < n and j - i < 128 and not (j + 2 < n and row[j] == row[j + 1] == row[j + 2]):
                j += 1
            out += bytes([j - i - 1]) + bytes(row[i:j])
            i = j
    return bytes(out)


def _channel(plane, rle):
    h, w = plane.shape
    if w == 0 or h == 0:
        return struct.pack(">H", 0)
    if not rle:
        return struct.pack(">H", 0) + plane.tobytes()
    rows = [_rle_row(plane[y].tobytes()) for y in range(h)]
    return struct.pack(">H", 1) + b"".join(struct.pack(">H", len(r)) for r in rows) + b"".join(rows)


def write(path, width, height, layers, rle=True):
    flat = []

    def walk(items):
        for it in items:
            if "folder" in it:
                flat.append(dict(name="</Layer group>", section=3))
                walk(it["folder"])
                flat.append(dict(name=it["name"], section=1, hidden=it.get("hidden", False), opacity=it.get("opacity", 1.0)))
            else:
                flat.append(it)
    walk(layers)
    records, data = b"", b""
    for it in flat:
        if "rgba" in it:
            rgba = it["rgba"]
            x, y = it.get("x", 0), it.get("y", 0)
            h, w = rgba.shape[:2]
        else:
            rgba = np.zeros((0, 0, 4), np.uint8)
            x = y = h = w = 0
        chans = []
        for cid, k in ((-1, 3), (0, 0), (1, 1), (2, 2)):
            chans.append((cid, _channel(np.ascontiguousarray(rgba[..., k]), rle)))
        rec = struct.pack(">iiii", y, x, y + h, x + w) + struct.pack(">H", 4)
        for cid, c in chans:
            rec += struct.pack(">hI", cid, len(c))
        flags = 2 if it.get("hidden") else 0
        rec += b"8BIM" + b"norm" + bytes([int(round(it.get("opacity", 1.0) * 255)), 1 if it.get("clip") else 0, flags, 0])
        extra = struct.pack(">I", 0) + struct.pack(">I", 0) + _pascal(it["name"])
        uni = it["name"].encode("utf-16-be")
        luni = struct.pack(">I", len(it["name"])) + uni
        luni += b"\0" * (len(luni) % 2)
        extra += b"8BIMluni" + struct.pack(">I", len(luni)) + luni
        if "section" in it:
            extra += b"8BIMlsct" + struct.pack(">I", 4) + struct.pack(">I", it["section"])
        rec += struct.pack(">I", len(extra)) + extra
        records += rec
        data += b"".join(c for _, c in chans)
    info = struct.pack(">h", len(flat)) + records + data
    info += b"\0" * (len(info) % 2)
    lm = struct.pack(">I", len(info)) + info + struct.pack(">I", 0)
    head = b"8BPS" + struct.pack(">H", 1) + b"\0" * 6 + struct.pack(">HIIHH", 3, height, width, 8, 3)
    body = head + struct.pack(">I", 0) + struct.pack(">I", 0) + struct.pack(">I", len(lm)) + lm
    # The flattened picture programs show as a preview: white, compressed
    row = _rle_row(b"\xff" * width)
    composite = struct.pack(">H", 1) + struct.pack(">H", len(row)) * (height * 3) + row * (height * 3)
    with open(path, "wb") as f:
        f.write(body + composite)
