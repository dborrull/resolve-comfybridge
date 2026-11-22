# ComfyBridge for DaVinci Resolve - by David Borrull
# GPL-3.0-or-later - Copyright (c) 2026 David Borrull. See LICENSE.
"""Image files exchanged with the Fuse and with ComfyUI. numpy only (+ PIL for PNG).

Raw frames (.cbf) are what the Fuse can write and read itself (Clip() cannot write in
Resolve Free): a 16-byte header b"CBF1" + int32 width, height, channels, then float32
pixels, RGBA interleaved, rows BOTTOM to TOP (Fusion's pixel order).
"""

import json
import os
import struct

import numpy as np

MAGIC = b"CBF1"


# ---- raw frames (Fuse <-> helper) --------------------------------------------
def read_cbf(path):
    """-> float32 array (H, W, C), rows top to bottom (numpy / PIL order)."""
    with open(path, "rb") as f:
        head = f.read(16)
        if head[:4] != MAGIC:
            raise ValueError("%s is not a ComfyBridge raw frame" % path)
        w, h, c = struct.unpack("<iii", head[4:16])
        data = np.frombuffer(f.read(w * h * c * 4), dtype="<f4")
    if data.size != w * h * c:
        raise ValueError("%s is truncated" % path)
    return data.reshape(h, w, c)[::-1].copy()


def write_cbf(path, img):
    """img: float array (H, W, C), rows top to bottom. Written atomically (.part + rename)."""
    img = np.asarray(img, dtype=np.float32)
    if img.ndim == 2:
        img = img[:, :, None]
    h, w, c = img.shape
    if c != 4:  # the Fuse always reads RGBA
        out = np.zeros((h, w, 4), np.float32)
        out[..., 3] = 1.0
        out[..., :min(c, 3)] = img[..., :min(c, 3)]
        if c == 1:
            out[..., 1] = out[..., 2] = img[..., 0]
        img, c = out, 4
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(MAGIC + struct.pack("<iii", w, h, c))
        f.write(np.ascontiguousarray(img[::-1], dtype="<f4").tobytes())
    if os.path.exists(path):
        os.remove(path)
    os.rename(tmp, path)


# ---- PNG ----------------------------------------------------------------------
def write_png8(path, img):
    """img: float (H, W, 3|4) in 0-1, display-referred. Rounded, no dither (reproducible)."""
    from PIL import Image
    a = np.clip(np.asarray(img, np.float32), 0.0, 1.0)
    a = (a * 255.0 + 0.5).astype(np.uint8)
    Image.fromarray(a, "RGBA" if a.shape[2] == 4 else "RGB").save(path, compress_level=1)


def read_png(path):
    from PIL import Image
    im = Image.open(path)
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.mode else "RGB")
    a = np.asarray(im)
    scale = 65535.0 if a.dtype == np.uint16 else 255.0
    return a.astype(np.float32) / scale


def resize(img, w, h):
    """Float resize per channel (PIL 'F' mode, bicubic)."""
    from PIL import Image
    img = np.asarray(img, np.float32)
    if img.shape[1] == w and img.shape[0] == h:
        return img
    chans = [np.asarray(Image.fromarray(np.ascontiguousarray(img[..., i]), "F")
                        .resize((w, h), Image.BICUBIC)) for i in range(img.shape[2])]
    return np.stack(chans, axis=2).astype(np.float32)


# ---- EXR (same minimal reader / writer as the ComfyUI-ComfyBridge node) ------
_HALF, _FLOAT = 1, 2
_LINES_PER_BLOCK = {0: 1, 2: 1, 3: 16}          # NONE, ZIPS, ZIP
_PIX_DTYPE = {0: np.dtype("<u4"), 1: np.dtype("<f2"), 2: np.dtype("<f4")}


def _attr(name, type_name, data):
    return (name.encode() + b"\0" + type_name.encode() + b"\0"
            + struct.pack("<i", len(data)) + data)


def write_exr(path, img, half=False, attrs=()):
    """img: float (H, W, C), C = 1, 3 or 4. Uncompressed scanline EXR."""
    img = np.asarray(img, dtype=np.float32)
    if img.ndim == 2:
        img = img[:, :, None]
    h, w, c = img.shape
    names = {1: ["Y"], 3: ["R", "G", "B"], 4: ["R", "G", "B", "A"]}[c]
    order = sorted(range(c), key=lambda i: names[i])
    ptype = _HALF if half else _FLOAT
    dtype = np.dtype("<f2") if half else np.dtype("<f4")
    chlist = b"".join(names[i].encode() + b"\0" + struct.pack("<iB3xii", ptype, 0, 1, 1)
                      for i in order) + b"\0"
    header = b"\x76\x2f\x31\x01" + struct.pack("<i", 2)
    header += _attr("channels", "chlist", chlist)
    header += _attr("compression", "compression", b"\x00")
    header += _attr("dataWindow", "box2i", struct.pack("<iiii", 0, 0, w - 1, h - 1))
    header += _attr("displayWindow", "box2i", struct.pack("<iiii", 0, 0, w - 1, h - 1))
    header += _attr("lineOrder", "lineOrder", b"\x00")
    header += _attr("pixelAspectRatio", "float", struct.pack("<f", 1.0))
    header += _attr("screenWindowCenter", "v2f", struct.pack("<ff", 0.0, 0.0))
    header += _attr("screenWindowWidth", "float", struct.pack("<f", 1.0))
    for name, text in attrs:
        header += _attr(name, "string", text.encode("utf-8"))
    header += b"\0"
    planes = np.ascontiguousarray(img[:, :, order].transpose(0, 2, 1)).astype(dtype)
    line_bytes = c * w * dtype.itemsize
    start = len(header) + 8 * h
    offsets = np.arange(h, dtype="<u8") * (8 + line_bytes) + start
    with open(path, "wb") as f:
        f.write(header)
        f.write(offsets.tobytes())
        size = struct.pack("<i", line_bytes)
        for y in range(h):
            f.write(struct.pack("<i", y))
            f.write(size)
            f.write(planes[y].tobytes())


def _read_cstr(buf, pos):
    end = buf.index(b"\0", pos)
    return buf[pos:end].decode("latin-1"), end + 1


def _parse_header(buf):
    if buf[:4] != b"\x76\x2f\x31\x01":
        raise ValueError("Not an OpenEXR file.")
    version = struct.unpack_from("<i", buf, 4)[0]
    if version & 0x200:
        raise ValueError("Tiled EXR is not supported.")
    if version & 0x1000:
        raise ValueError("Multi-part EXR is not supported.")
    pos, attrs = 8, {}
    while buf[pos:pos + 1] != b"\0":
        name, pos = _read_cstr(buf, pos)
        typ, pos = _read_cstr(buf, pos)
        size = struct.unpack_from("<i", buf, pos)[0]
        pos += 4
        attrs[name] = (typ, buf[pos:pos + size])
        pos += size
    return attrs, pos + 1


def _parse_chlist(data):
    chans, pos = [], 0
    while data[pos:pos + 1] != b"\0":
        name, pos = _read_cstr(data, pos)
        ptype, _plin, xs, ys = struct.unpack_from("<iB3xii", data, pos)
        pos += 16
        if xs != 1 or ys != 1:
            raise ValueError("Subsampled channels are not supported (%s)." % name)
        chans.append((name, ptype))
    return chans


def _unzip_block(data):
    import zlib
    t = np.frombuffer(zlib.decompress(data), dtype=np.uint8).astype(np.int64)
    if len(t) > 1:
        t[1:] -= 128
        t = np.cumsum(t) & 0xFF
    t = t.astype(np.uint8)
    n = len(t)
    half = (n + 1) // 2
    out = np.empty(n, dtype=np.uint8)
    out[0::2] = t[:half]
    out[1::2] = t[half:]
    return out.tobytes()


def _read_exr_builtin(path):
    with open(path, "rb") as f:
        buf = f.read()
    attrs, pos = _parse_header(buf)
    chans = _parse_chlist(attrs["channels"][1])
    comp = attrs["compression"][1][0]
    if comp not in _LINES_PER_BLOCK:
        raise ValueError("EXR compression %d is not supported without the OpenEXR module "
                         "(pip install OpenEXR)." % comp)
    dx0, dy0, dx1, dy1 = struct.unpack("<iiii", attrs["dataWindow"][1])
    vx0, vy0, vx1, vy1 = struct.unpack("<iiii", attrs["displayWindow"][1])
    dw, dh = dx1 - dx0 + 1, dy1 - dy0 + 1
    lpb = _LINES_PER_BLOCK[comp]
    nblocks = (dh + lpb - 1) // lpb
    offsets = np.frombuffer(buf, dtype="<u8", count=nblocks, offset=pos)
    sizes = [_PIX_DTYPE[p].itemsize for _, p in chans]
    data = {name: np.zeros((dh, dw), np.float32) for name, _ in chans}
    for off in offsets:
        off = int(off)
        y, size = struct.unpack_from("<ii", buf, off)
        raw = buf[off + 8: off + 8 + size]
        lines = min(lpb, dy1 - y + 1)
        if comp != 0 and size < lines * dw * sum(sizes):
            raw = _unzip_block(raw)
        p = 0
        for ly in range(lines):
            row = y - dy0 + ly
            for (name, ptype), sz in zip(chans, sizes):
                data[name][row] = np.frombuffer(raw, _PIX_DTYPE[ptype], dw, p).astype(np.float32)
                p += dw * sz
    W, H = vx1 - vx0 + 1, vy1 - vy0 + 1
    out = {}
    x0, y0, x1, y1 = max(dx0, vx0), max(dy0, vy0), min(dx1, vx1), min(dy1, vy1)
    for name, arr in data.items():
        full = np.zeros((H, W), np.float32)
        if x1 >= x0 and y1 >= y0:
            full[y0 - vy0:y1 - vy0 + 1, x0 - vx0:x1 - vx0 + 1] = \
                arr[y0 - dy0:y1 - dy0 + 1, x0 - dx0:x1 - dx0 + 1]
        out[name] = full
    text = {k: v[1].decode("utf-8", "replace") for k, v in attrs.items() if v[0] == "string"}
    return out, text


def _read_exr_openexr(path):
    import OpenEXR  # optional: handles every compression (PIZ, DWA... from Comfy Cloud)
    with OpenEXR.File(path) as f:
        part = f.parts[0]
        chans = {}
        for name, ch in part.channels.items():
            px = np.asarray(ch.pixels, np.float32)
            if px.ndim == 3:   # OpenEXR 3 groups RGB(A) into one channel
                for i, s in enumerate(name.split(",") if "," in name else "RGBA"[:px.shape[2]]):
                    chans[s] = px[..., i]
            else:
                chans[name] = px
        text = {k: v for k, v in part.header.items() if isinstance(v, str)}
    return chans, text


def read_exr(path):
    """-> (float32 (H, W, 4) RGBA, {string attributes}). Missing alpha = 1,
    a single channel goes to RGB."""
    try:
        chans, text = _read_exr_builtin(path)
    except ValueError:
        chans, text = _read_exr_openexr(path)
    low = {k.split(".")[-1].lower(): k for k in chans}
    first = chans[sorted(chans)[0]]
    h, w = first.shape

    def get(*names):
        for n in names:
            if n in low:
                return chans[low[n]]
        return None
    r, g, b = get("r", "red"), get("g", "green"), get("b", "blue")
    a = get("a", "alpha")
    if r is None or g is None or b is None:
        y = get("y") if get("y") is not None else first
        r = g = b = y
    out = np.empty((h, w, 4), np.float32)
    out[..., 0], out[..., 1], out[..., 2] = r, g, b
    out[..., 3] = a if a is not None else 1.0
    return out, text


def read_image(path):
    """EXR (float) or PNG / other (0-1) -> (H, W, 4) float32, {attrs}."""
    if path.lower().endswith(".exr"):
        return read_exr(path)
    img = read_png(path)
    if img.shape[2] == 3:
        img = np.concatenate([img, np.ones(img.shape[:2] + (1,), np.float32)], axis=2)
    return img, {}


def write_json(path, data):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    if os.path.exists(path):
        os.remove(path)
    os.rename(tmp, path)
