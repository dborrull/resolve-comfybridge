# ComfyBridge for DaVinci Resolve - by David Borrull
# GPL-3.0-or-later - Copyright (c) 2026 David Borrull. See LICENSE.
"""Colour round-trip for the Fusion page (numpy only, exactly invertible).

What the Fuse receives depends on the project (measured in Resolve 20.3):
  - not colour managed: the timeline space as is, e.g. Rec.709 gamma 2.4, display-referred.
    Image metadata: GammaSpace.Gamma = 2.4, ColorSpace = Rec.709 chromaticities.
  - DaVinci YRGB Color Managed / ACES: scene-linear in the timeline gamut.
    Metadata: GammaSpace.Gamma = 1, ColorSpace = timeline primaries.

Out:  plate -> linear (undo the project gamma) -> x 2^exposure -> gamut to Rec.709
      -> display encode (the "send as" curve) -> clamp 0-1 -> 8-bit PNG.
Back: the exact inverse on a colour result; data results (depth, mattes) untouched.
Highlights above display white are clipped on the way out, as in Nuke.
"""

import numpy as np

# Chromaticities (x, y) of R, G, B and white
PRIMARIES = {
    "rec709": ((0.64, 0.33), (0.30, 0.60), (0.15, 0.06), (0.3127, 0.3290)),
    "rec2020": ((0.708, 0.292), (0.170, 0.797), (0.131, 0.046), (0.3127, 0.3290)),
    "p3d65": ((0.680, 0.320), (0.265, 0.690), (0.150, 0.060), (0.3127, 0.3290)),
    "davinci_wg": ((0.8000, 0.3130), (0.1682, 0.9877), (0.0790, -0.1155), (0.3127, 0.3290)),
    "acescg": ((0.713, 0.293), (0.165, 0.830), (0.128, 0.044), (0.32168, 0.33767)),
    "aces2065": ((0.7347, 0.2653), (0.0, 1.0), (0.0001, -0.0770), (0.32168, 0.33767)),
}

# "send as": how the linear image is encoded for the model (what it "sees")
SEND_CURVES = ("auto", "rec709_g24", "srgb", "g22", "bt709_scene")


def rgb_to_xyz(prim):
    (xr, yr), (xg, yg), (xb, yb), (xw, yw) = prim
    m = np.array([[xr / yr, xg / yg, xb / yb],
                  [1.0, 1.0, 1.0],
                  [(1 - xr - yr) / yr, (1 - xg - yg) / yg, (1 - xb - yb) / yb]])
    white = np.array([xw / yw, 1.0, (1 - xw - yw) / yw])
    s = np.linalg.solve(m, white)
    return m * s


_BRADFORD = np.array([[0.8951, 0.2664, -0.1614],
                      [-0.7502, 1.7135, 0.0367],
                      [0.0389, -0.0685, 1.0296]])


def _white_xyz(prim):
    xw, yw = prim[3]
    return np.array([xw / yw, 1.0, (1 - xw - yw) / yw])


def gamut_matrix(src, dst):
    """3x3 matrix from src primaries to dst primaries (Bradford white adaptation)."""
    m = rgb_to_xyz(src)
    if not np.allclose(src[3], dst[3], atol=1e-4):
        ws, wd = _BRADFORD @ _white_xyz(src), _BRADFORD @ _white_xyz(dst)
        m = np.linalg.inv(_BRADFORD) @ np.diag(wd / ws) @ _BRADFORD @ m
    return np.linalg.inv(rgb_to_xyz(dst)) @ m


def match_primaries(meta_cs, tol=0.002):
    """Name of the known primaries matching the Fusion metadata ColorSpace table, or None."""
    if not meta_cs:
        return None
    try:
        got = ((meta_cs["RedChromaX"], meta_cs["RedChromaY"]),
               (meta_cs["GreenChromaX"], meta_cs["GreenChromaY"]),
               (meta_cs["BlueChromaX"], meta_cs["BlueChromaY"]),
               (meta_cs["WhitePointX"], meta_cs["WhitePointY"]))
    except (KeyError, TypeError):
        return None
    for name, prim in PRIMARIES.items():
        if all(abs(a - b) < tol for p, q in zip(got, prim) for a, b in zip(p, q)):
            return name
    return None


def primaries_from_meta(meta_cs):
    """Primaries tuple from the metadata (known name or the raw numbers), Rec.709 if absent."""
    name = match_primaries(meta_cs)
    if name:
        return PRIMARIES[name], name
    try:
        prim = ((meta_cs["RedChromaX"], meta_cs["RedChromaY"]),
                (meta_cs["GreenChromaX"], meta_cs["GreenChromaY"]),
                (meta_cs["BlueChromaX"], meta_cs["BlueChromaY"]),
                (meta_cs["WhitePointX"], meta_cs["WhitePointY"]))
        return prim, "custom"
    except (KeyError, TypeError):
        return PRIMARIES["rec709"], "rec709 (no metadata)"


# ---- transfer curves (signed: negatives mirror, so the round-trip is exact) --
def _spow(x, p):
    return np.sign(x) * np.power(np.abs(x), p)


def encode(lin, curve):
    if curve == "linear":
        return lin
    if curve.startswith("g"):        # g24, g22, or "gX.Y" from the project gamma
        g = {"g24": 2.4, "g22": 2.2, "rec709_g24": 2.4}.get(curve) or float(curve[1:])
        return _spow(lin, 1.0 / g)
    if curve == "rec709_g24":
        return _spow(lin, 1.0 / 2.4)
    a = np.abs(lin)
    if curve == "srgb":
        v = np.where(a <= 0.0031308, a * 12.92, 1.055 * np.power(a, 1 / 2.4) - 0.055)
    elif curve == "bt709_scene":
        v = np.where(a < 0.018, a * 4.5, 1.099 * np.power(a, 0.45) - 0.099)
    else:
        raise ValueError("unknown curve %s" % curve)
    return np.sign(lin) * v


def decode(v, curve):
    if curve == "linear":
        return v
    if curve.startswith("g"):
        g = {"g24": 2.4, "g22": 2.2}.get(curve) or float(curve[1:])
        return _spow(v, g)
    if curve == "rec709_g24":
        return _spow(v, 2.4)
    a = np.abs(v)
    if curve == "srgb":
        lin = np.where(a <= 0.04045, a / 12.92, np.power((a + 0.055) / 1.055, 2.4))
    elif curve == "bt709_scene":
        lin = np.where(a < 0.081, a / 4.5, np.power((a + 0.099) / 1.099, 1 / 0.45))
    else:
        raise ValueError("unknown curve %s" % curve)
    return np.sign(v) * lin


class RoundTrip(object):
    """Plate colour state for one run (built from the Fuse's image metadata)."""

    def __init__(self, gamma=None, meta_cs=None, send="auto", exposure=0.0, project="auto"):
        self.prim, self.prim_name = primaries_from_meta(meta_cs)
        g = float(gamma) if gamma else 2.4
        if project == "linear":
            g = 1.0
        elif project == "display":
            g = g if g != 1.0 else 2.4
        self.linear = abs(g - 1.0) < 1e-6
        self.project_curve = "linear" if self.linear else "g%g" % g
        if send == "auto":
            # display project: send as it is (same curve both ways = identity)
            # linear project: like the Managed viewer, Rec.709 gamma 2.4
            send = "rec709_g24" if self.linear else self.project_curve
        self.send = send
        self.exposure = float(exposure or 0.0)
        self.to709 = gamut_matrix(self.prim, PRIMARIES["rec709"])
        self.from709 = np.linalg.inv(self.to709)

    def describe(self):
        return ("project %s (%s primaries), sent as %s, exposure %+g"
                % ("scene-linear" if self.linear else "display " + self.project_curve,
                   self.prim_name, self.send, self.exposure))

    def to_display(self, rgb):
        """Plate RGB (H, W, 3) as received by the Fuse -> display 0-1 for the model."""
        lin = decode(rgb, self.project_curve) * (2.0 ** self.exposure)
        lin = lin @ self.to709.T
        return np.clip(encode(lin, self.send), 0.0, 1.0)

    def to_display_data(self, rgb):
        """Data inputs (depth...): no colour transform, only clamped."""
        return np.clip(rgb, 0.0, 1.0)

    def from_display(self, disp):
        """Colour result (display values from the model) -> the plate's space."""
        lin = decode(disp, self.send) @ self.from709.T
        lin = lin / (2.0 ** self.exposure)
        return encode(lin, self.project_curve)

    def from_named(self, rgb, name):
        """Scene-linear result in a named space (out_colorspace: 'acescg', 'linear_rec709')."""
        src = {"acescg": "acescg", "linear_rec709": "rec709"}.get(str(name).lower())
        if not src:
            raise ValueError("unknown out_colorspace %s" % name)
        lin = rgb @ gamut_matrix(PRIMARIES[src], self.prim).T
        return encode(lin, self.project_curve)
