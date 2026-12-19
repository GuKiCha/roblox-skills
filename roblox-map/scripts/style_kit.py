#!/usr/bin/env python3
"""Blocky reference-style prop kit, emitted as plain parts into an .rbxmx.

WHY THIS EXISTS (2026-10-11, Chop for Eggs). The user directed that the world be
built in their own blocky reference style (design/reference/blocky-style:
ReferenceStyleKit.luau + ShopHouseBuilder.luau from Fish a Brainrot). That kit
is Luau that runs INSIDE Studio and unions its props there. Neither works for a
Rojo project built from disk:
  * unions (UnionOperation) cannot be authored on disk - their geometry is a
    binary blob only Studio's CSG can produce;
  * Rojo builds the place from the files, and Rojo deletes runtime-made children
    of a Rojo-managed subtree on reconnect (SKILL.md, "Static scenery lives in
    the place").
So the kit is ported to Python and emits PLAIN PARTS straight into rbxmx XML,
keeping the kit's RULES: chunky cuboids; Material Plastic + a stud
MaterialVariant on every visible environment part; Top/BottomSurface Smooth;
deterministic per-block colour jitter (+-6% value, +-1.4 deg hue, keyed by a
hash of the part, so a rebuild is byte-identical); decoration is CanCollide /
CanQuery / CanTouch false, walls and ground collide.

Props: hill (stepped earth tiers + overhanging grass cap + short drips), plank
house (siding rows, window, counter, lanterns, gable roof, name board), awning
(striped, toothed valance), lamp post, grass tuft, flower, wooden board with a
dark frame and pixel-font text, fence, voxel log (training stump), small voxel
tree, framed board posts.

Every collidable part is also recorded in `Emitter.boxes` (world centre, size,
yaw, tag) so a caller can write a prover spec from the SAME geometry it emitted.

Library use:   from style_kit import Emitter, CF; e = Emitter(); ...; e.write(path)
CLI self-test: python style_kit.py --demo out.rbxmx   (one of every prop)
"""

from __future__ import annotations

import argparse
import base64
import colorsys
import copy
import hashlib
import math
import random
import struct
import xml.etree.ElementTree as ET

# Roblox serialises Material as an enum int (measured; blockout.py uses the same).
MATERIAL = {"Plastic": 256, "SmoothPlastic": 272, "Neon": 288, "Wood": 512, "Grass": 1280}
VARIANT = "ChopStuds"
BASEPART_CLASSES = {"Part", "WedgePart", "CornerWedgePart", "SpawnLocation", "MeshPart",
                    "TrussPart", "UnionOperation", "Seat"}

# Palette from the reference SKILL.md section 2 / ReferenceStyleKit.luau.
C = {
    "earth": (158, 85, 32), "grass": (128, 190, 12),
    "wood": (150, 70, 24), "woodDark": (104, 50, 18), "frame": (60, 30, 12),
    "board": (116, 64, 30), "boardText": (228, 190, 124),
    "glow": (236, 150, 48), "white": (240, 236, 220), "stone": (176, 160, 140),
    "stem": (96, 168, 16), "centre": (255, 214, 40),
    "blade": (150, 204, 14), "bladeDark": (104, 168, 12),
    "trunk": (165, 86, 24), "trunkDark": (132, 66, 18),
    "leaf": (110, 176, 28), "leafDark": (78, 140, 22),
    "iron": (60, 56, 52),
}
FLOWERS = [(60, 120, 255), (255, 92, 196), (166, 92, 255), (255, 255, 255)]


# --------------------------------------------------------------------------
# vectors and CFrames (rotation matrix row-major, like Roblox R00..R22)
# --------------------------------------------------------------------------

def vadd(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def vsub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def vmul(a, s): return (a[0] * s, a[1] * s, a[2] * s)
def vlen(a): return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])
def vunit(a):
    n = vlen(a)
    return (a[0] / n, a[1] / n, a[2] / n)
def vcross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _mm(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


IDENT = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


class CF:
    """Position + rotation. Semantics match Roblox CFrame for *, Angles, PointToWorldSpace."""
    __slots__ = ("p", "r")

    def __init__(self, x=0.0, y=0.0, z=0.0, r=None):
        self.p = (float(x), float(y), float(z))
        self.r = r if r is not None else IDENT

    @staticmethod
    def angles(rx=0.0, ry=0.0, rz=0.0, x=0.0, y=0.0, z=0.0):
        """CFrame.Angles(rx, ry, rz) = Rx * Ry * Rz (Roblox's fromEulerAnglesXYZ)."""
        cx, sx = math.cos(rx), math.sin(rx)
        cy, sy = math.cos(ry), math.sin(ry)
        cz, sz = math.cos(rz), math.sin(rz)
        mx = ((1, 0, 0), (0, cx, -sx), (0, sx, cx))
        my = ((cy, 0, sy), (0, 1, 0), (-sy, 0, cy))
        mz = ((cz, -sz, 0), (sz, cz, 0), (0, 0, 1))
        return CF(x, y, z, _mm(_mm(mx, my), mz))

    @staticmethod
    def yaw(a, x=0.0, y=0.0, z=0.0):
        """Rotation about +Y by `a` radians. FRONT (local -Z) points (-sin a, 0, -cos a)."""
        return CF.angles(0.0, a, 0.0, x, y, z)

    @staticmethod
    def facing(dx, dz, x=0.0, y=0.0, z=0.0):
        """Yaw that points the FRONT face (where a SurfaceGui Face=Front goes) along (dx, dz)."""
        return CF.yaw(math.atan2(-dx, -dz), x, y, z)

    @staticmethod
    def from_matrix(pos, xv, yv, zv):
        r = ((xv[0], yv[0], zv[0]), (xv[1], yv[1], zv[1]), (xv[2], yv[2], zv[2]))
        return CF(pos[0], pos[1], pos[2], r)

    def __mul__(self, o):
        return CF(*self.point(o.p), r=_mm(self.r, o.r))

    def point(self, v):
        r, p = self.r, self.p
        return (p[0] + r[0][0] * v[0] + r[0][1] * v[1] + r[0][2] * v[2],
                p[1] + r[1][0] * v[0] + r[1][1] * v[1] + r[1][2] * v[2],
                p[2] + r[2][0] * v[0] + r[2][1] * v[1] + r[2][2] * v[2])

    def vector(self, v):
        r = self.r
        return (r[0][0] * v[0] + r[0][1] * v[1] + r[0][2] * v[2],
                r[1][0] * v[0] + r[1][1] * v[1] + r[1][2] * v[2],
                r[2][0] * v[0] + r[2][1] * v[1] + r[2][2] * v[2])

    def off(self, x=0.0, y=0.0, z=0.0):
        return self * CF(x, y, z)

    def right(self):
        return (self.r[0][0], self.r[1][0], self.r[2][0])

    def yaw_deg(self):
        return math.degrees(math.atan2(self.r[0][2], self.r[0][0])) % 360.0


def cf_from_xml(el):
    """CF from an rbxmx <CoordinateFrame> element."""
    g = {c.tag: float(c.text) for c in el}
    r = ((g["R00"], g["R01"], g["R02"]), (g["R10"], g["R11"], g["R12"]), (g["R20"], g["R21"], g["R22"]))
    return CF(g["X"], g["Y"], g["Z"], r)


def world_aabb(cf, size):
    """World axis-aligned bounds of a rotated box, from its 8 corners."""
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for sx in (-0.5, 0.5):
        for sy in (-0.5, 0.5):
            for sz in (-0.5, 0.5):
                w = cf.point((size[0] * sx, size[1] * sy, size[2] * sz))
                for i in range(3):
                    lo[i] = min(lo[i], w[i])
                    hi[i] = max(hi[i], w[i])
    return tuple(lo), tuple(hi)


# --------------------------------------------------------------------------
# deterministic colour jitter
# --------------------------------------------------------------------------

def _unit_pair(key: str):
    h = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
    a, b = struct.unpack("<II", h)
    return a / 0xFFFFFFFF * 2.0 - 1.0, b / 0xFFFFFFFF * 2.0 - 1.0


def jitter(rgb, key, val=0.06, hue_deg=1.4):
    """+-6% value, +-1.4 deg hue, from a hash of `key` (stable across runs and machines;
    Python's own hash() of a str is salted per process, so it is never used)."""
    u1, u2 = _unit_pair(key)
    h, s, v = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    h = (h + u2 * hue_deg / 360.0) % 1.0
    v = min(1.0, max(0.0, v * (1.0 + u1 * val)))
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def rng_for(key: str) -> random.Random:
    return random.Random(int.from_bytes(hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest(), "little"))


# --------------------------------------------------------------------------
# rbxmx property writers (ElementTree, never string templates: nested <Item>)
# --------------------------------------------------------------------------

def _sub(props, tag, name):
    return ET.SubElement(props, tag, {"name": name})


def p_string(props, name, value):
    _sub(props, "string", name).text = str(value)


def p_bool(props, name, value):
    if not isinstance(value, bool):
        raise TypeError(f"{name}: an rbxmx <bool> takes True/False only, got {value!r}")
    _sub(props, "bool", name).text = "true" if value else "false"


def p_float(props, name, value):
    _sub(props, "float", name).text = repr(float(value))


def p_token(props, name, value):
    _sub(props, "token", name).text = str(int(value))


def p_vector3(props, name, v):
    e = _sub(props, "Vector3", name)
    for axis, x in zip("XYZ", v):
        ET.SubElement(e, axis).text = repr(float(x))


def p_cframe(props, name, cf: CF):
    e = _sub(props, "CoordinateFrame", name)
    for axis, x in zip("XYZ", cf.p):
        ET.SubElement(e, axis).text = repr(round(float(x), 5))
    for i in range(3):
        for j in range(3):
            ET.SubElement(e, f"R{i}{j}").text = repr(round(float(cf.r[i][j]), 9))


def p_color3uint8(props, name, rgb):
    """BasePart.Color is ONE packed uint32 (0xFFRRGGBB), not three floats."""
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    _sub(props, "Color3uint8", name).text = str(0xFF000000 | (r << 16) | (g << 8) | b)


def p_color3(props, name, rgb):
    e = _sub(props, "Color3", name)
    for tag, c in zip("RGB", rgb):
        ET.SubElement(e, tag).text = repr(c / 255.0)


def p_udim2(props, name, xs, xo, ys, yo):
    """Scales are float, offsets INT32 (Rojo rejects '400.0' for an offset)."""
    e = _sub(props, "UDim2", name)
    for tag, v in (("XS", repr(float(xs))), ("XO", str(int(xo))), ("YS", repr(float(ys))), ("YO", str(int(yo)))):
        ET.SubElement(e, tag).text = v


def p_font(props, name, family):
    e = _sub(props, "Font", name)
    fam = ET.SubElement(e, "Family")
    ET.SubElement(fam, "url").text = f"rbxasset://fonts/families/{family}.json"
    ET.SubElement(e, "Weight").text = "400"
    ET.SubElement(e, "Style").text = "Normal"


def encode_attributes(attrs: dict) -> str:
    """Roblox attribute blob: u32 count, then per entry u32-len key, u8 type, value.
    Only strings (type 0x02) are written here."""
    buf = struct.pack("<I", len(attrs))
    for k, v in attrs.items():
        kb, vb = str(k).encode("utf-8"), str(v).encode("utf-8")
        buf += struct.pack("<I", len(kb)) + kb + b"\x02" + struct.pack("<I", len(vb)) + vb
    return base64.b64encode(buf).decode("ascii")


def decode_attributes(text: str) -> dict:
    """Inverse of encode_attributes for string attributes (other types are skipped
    by length where known, else decoding stops)."""
    raw = base64.b64decode(text or "")
    out, i = {}, 0
    if len(raw) < 4:
        return out
    (n,) = struct.unpack_from("<I", raw, i)
    i += 4
    for _ in range(n):
        (kl,) = struct.unpack_from("<I", raw, i)
        i += 4
        key = raw[i:i + kl].decode("utf-8")
        i += kl
        t = raw[i]
        i += 1
        if t == 0x02:
            (vl,) = struct.unpack_from("<I", raw, i)
            i += 4
            out[key] = raw[i:i + vl].decode("utf-8")
            i += vl
        elif t == 0x03:
            out[key] = raw[i] != 0
            i += 1
        elif t == 0x06:
            out[key] = struct.unpack_from("<d", raw, i)[0]
            i += 8
        else:
            break
    return out


def p_attributes(props, attrs: dict):
    _sub(props, "BinaryString", "AttributesSerialize").text = encode_attributes(attrs)


# --------------------------------------------------------------------------
# XML helpers for editing existing items (contract parts copied from a blockout)
# --------------------------------------------------------------------------

def item_name(item):
    props = item.find("Properties")
    if props is None:
        return None
    for e in props:
        if e.get("name") == "Name":
            return e.text
    return None


def child(item, name):
    for c in item.findall("Item"):
        if item_name(c) == name:
            return c
    return None


def get_prop(item, name):
    props = item.find("Properties")
    for e in props:
        if e.get("name") == name:
            return e
    return None


def set_prop(item, tag, name, text):
    """Replace (or add) a simple text property on an existing Item."""
    props = item.find("Properties")
    for e in list(props):
        if e.get("name") == name:
            props.remove(e)
    _sub(props, tag, name).text = text


# --------------------------------------------------------------------------
# the emitter
# --------------------------------------------------------------------------

class Emitter:
    def __init__(self, variant=VARIANT, ref_prefix="RBXS"):
        self.root = ET.Element("roblox", {"version": "4"})
        self.variant = variant
        self.prefix = ref_prefix
        self._ref = 0
        self.parts = 0
        self.boxes = []     # collidable parts: {"name","tag","cf","size","visible"}
        self.props = []     # decorative anchors for density checks: {"name","centre","size"}

    # -- structure -------------------------------------------------------
    def ref(self):
        self._ref += 1
        return f"{self.prefix}{self._ref}"

    def item(self, parent, cls, name):
        it = ET.SubElement(parent, "Item", {"class": cls, "referent": self.ref()})
        props = ET.SubElement(it, "Properties")
        p_string(props, "Name", name)
        return it, props

    def folder(self, parent, name, attrs=None):
        it, props = self.item(parent, "Folder", name)
        if attrs:
            p_attributes(props, attrs)
        return it

    def model(self, parent, name, asset=None, attrs=None):
        it, props = self.item(parent, "Model", name)
        a = dict(attrs or {})
        if asset:
            a["Asset"] = asset
        if a:
            p_attributes(props, a)
        return it

    def adopt(self, parent, item):
        """Deep-copy an existing Item (e.g. a contract part from the blockout) under
        `parent`, renumbering every referent so they cannot collide with ours."""
        c = copy.deepcopy(item)
        for it in c.iter("Item"):
            it.set("referent", self.ref())
            if it.get("class") in BASEPART_CLASSES:
                self.parts += 1
        parent.append(c)
        return c

    def note_prop(self, name, centre, size):
        self.props.append({"name": name, "centre": tuple(centre), "size": tuple(size)})

    # -- parts -------------------------------------------------------------
    def part(self, parent, name, size, cf: CF, rgb, *, collide=False, studs=True, jit=True,
             cls="Part", material=None, transparency=0.0, shadow=True, tag=None, key=None,
             query=None):
        """One BasePart. `studs` = Plastic + stud MaterialVariant (the environment look);
        otherwise SmoothPlastic, or `material` when given (e.g. "Neon")."""
        it, props = self.item(parent, cls, name)
        size = tuple(max(0.05, float(s)) for s in size)
        if jit and studs:
            k = key or f"{name}|{cf.p[0]:.2f},{cf.p[1]:.2f},{cf.p[2]:.2f}|{size[0]:.2f},{size[1]:.2f},{size[2]:.2f}"
            rgb = jitter(rgb, k)
        p_cframe(props, "CFrame", cf)
        p_vector3(props, "size", size)
        p_color3uint8(props, "Color3uint8", rgb)
        p_bool(props, "Anchored", True)
        p_bool(props, "CanCollide", bool(collide))
        p_bool(props, "CanQuery", bool(collide if query is None else query))
        p_bool(props, "CanTouch", bool(collide))
        p_bool(props, "CastShadow", bool(shadow))
        p_float(props, "Transparency", transparency)
        if material:
            p_token(props, "Material", MATERIAL[material])
        elif studs:
            p_token(props, "Material", MATERIAL["Plastic"])
            p_string(props, "MaterialVariantSerialized", self.variant)
        else:
            p_token(props, "Material", MATERIAL["SmoothPlastic"])
        p_token(props, "TopSurface", 0)      # Enum.SurfaceType.Smooth
        p_token(props, "BottomSurface", 0)
        self.parts += 1
        if collide:
            self.boxes.append({"name": name, "tag": tag or name, "cf": cf, "size": size,
                               "visible": transparency < 1.0})
        return it

    def block(self, parent, name, x0, x1, y0, y1, z0, z1, rgb, **kw):
        """Axis-aligned part from its bounds."""
        return self.part(parent, name, (x1 - x0, y1 - y0, z1 - z0),
                         CF((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2), rgb, **kw)

    def wedge_tri(self, parent, name, m, c, a, thick, rgb, **kw):
        """Right-triangle slab: right angle at m, base corner c, apex a (ReferenceStyleKit.Triangle)."""
        zA = vunit(vsub(m, c))
        yA = vunit(vsub(a, m))
        xA = vcross(yA, zA)
        centre = vadd(vadd(vadd(m, vmul(vsub(c, m), 0.5)), vmul(vsub(a, m), 0.5)), vmul(xA, -thick / 2))
        cf = CF.from_matrix(centre, xA, yA, zA)
        return self.part(parent, name, (thick, vlen(vsub(a, m)), vlen(vsub(c, m))), cf, rgb,
                         cls="WedgePart", **kw)

    def point_light(self, parent, rgb, rng=12.0, brightness=1.0):
        it, props = self.item(parent, "PointLight", "Light")
        p_color3(props, "Color", rgb)
        p_float(props, "Range", rng)
        p_float(props, "Brightness", brightness)
        p_bool(props, "Shadows", False)
        return it

    def surface_text(self, part_item, text, *, face=5, ppu=24, rgb=None, stroke=None,
                     font="PressStart2P"):
        """Static SurfaceGui text on a part's face (5 = Front)."""
        gui, gp = self.item(part_item, "SurfaceGui", "Label")
        p_token(gp, "Face", face)
        p_token(gp, "SizingMode", 1)          # PixelsPerStud
        p_float(gp, "PixelsPerStud", ppu)
        p_float(gp, "LightInfluence", 0.4)
        tl, tp = self.item(gui, "TextLabel", "Text")
        p_string(tp, "Text", text)
        p_float(tp, "BackgroundTransparency", 1)
        p_color3(tp, "TextColor3", rgb or C["boardText"])
        p_bool(tp, "TextScaled", True)
        p_udim2(tp, "Size", 0.9, 0, 0.8, 0)
        p_udim2(tp, "Position", 0.05, 0, 0.1, 0)
        p_float(tp, "TextStrokeTransparency", 0.2)
        p_color3(tp, "TextStrokeColor3", stroke or C["frame"])
        p_font(tp, "FontFace", font)
        return gui

    def write(self, path):
        ET.indent(self.root, space=" ")
        with open(path, "wb") as f:
            f.write(ET.tostring(self.root, encoding="utf-8", xml_declaration=False))


# --------------------------------------------------------------------------
# props
# --------------------------------------------------------------------------

_DIRS = {"-x": (-1, 0), "+x": (1, 0), "-z": (0, -1), "+z": (0, 1)}


def drips(e, parent, x0, x1, z0, z1, top, face, rgb, key, every=7.0):
    """Short grass drips hanging down one face of a block whose cap sits at `top`."""
    rng = rng_for("drip|" + key + face)
    dx, dz = _DIRS[face]
    span = (x1 - x0) if dx == 0 else (z1 - z0)
    n = max(1, int(span / every))
    for _ in range(n):
        w = rng.uniform(1.5, 3.2)
        h = rng.uniform(1.2, 2.8)
        y = top - 0.6 - h / 2 + 0.7
        if dx == 0:
            x = rng.uniform(x0 + w / 2, x1 - w / 2) if x1 - x0 > w else (x0 + x1) / 2
            z = (z0 - 0.15) if dz < 0 else (z1 + 0.15)
            size = (w, h, 0.7)
        else:
            z = rng.uniform(z0 + w / 2, z1 - w / 2) if z1 - z0 > w else (z0 + z1) / 2
            x = (x0 - 0.15) if dx < 0 else (x1 + 0.15)
            size = (0.7, h, w)
        e.part(parent, "GrassDrip", size, CF(x, y, z), rgb, shadow=False)


def hill_block(e, parent, x0, x1, z0, z1, y0, y1, earth, grass, faces=(), key="", tag="Hill",
               collide=True, every=7.0):
    """One earth block with its overhanging grass cap and drips on `faces`.
    The earth collides; cap and drips are decoration (nobody reaches a cap top)."""
    e.part(parent, "HillEarth", (x1 - x0, y1 - y0, z1 - z0), CF((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2),
           earth, collide=collide, tag=tag, key=f"earth|{key}")
    cap_rgb = jitter(grass, f"cap|{key}", val=0.06)
    e.part(parent, "HillGrass", (x1 - x0 + 0.8, 1.4, z1 - z0 + 0.8), CF((x0 + x1) / 2, y1 + 0.1, (z0 + z1) / 2),
           cap_rgb, jit=False)
    for f in faces:
        drips(e, parent, x0, x1, z0, z1, y1, f, cap_rgb, key, every=every)


def hill(e, parent, base_y, tiers, earth, grass, faces=(), key="", tag="Hill", drip_every=7.0,
         drip_tiers=None):
    """Stepped hill (ReferenceStyleKit.Hill): tiers = [(x0, x1, z0, z1, top), ...];
    each tier's bottom is the previous tier's top, so tiers abut and never overlap.
    `drip_tiers` limits drips to those tier indices (part budget on long walls)."""
    bottom = base_y
    for i, (x0, x1, z0, z1, top) in enumerate(tiers):
        f = faces if drip_tiers is None or i in drip_tiers else ()
        hill_block(e, parent, x0, x1, z0, z1, bottom, top, earth, grass, f, f"{key}|t{i}", tag, every=drip_every)
        bottom = top


def tuft(e, parent, x, y, z, key, colours=None, blades=None):
    """A small 2-3 blade grass clump (the user's rule: mostly small clumps)."""
    rng = rng_for("tuft|" + key)
    a, b = colours or (C["blade"], C["bladeDark"])
    n = blades or (2 if rng.random() < 0.55 else 3)
    for i in range(n):
        h = rng.uniform(1.0, 2.0)
        cf = CF(x + rng.uniform(-0.5, 0.5), y + h / 2, z + rng.uniform(-0.5, 0.5)) * CF.angles(
            math.radians(rng.uniform(-10, 10)), rng.uniform(0, 1.5), math.radians(rng.uniform(-10, 10)))
        e.part(parent, "Blade", (0.45, h, 0.45), cf, a if i % 2 == 0 else b, shadow=False)
    e.note_prop("Tuft", (x, y + 1, z), (1.5, 2, 1.5))


def flower(e, parent, x, y, z, rgb, key):
    rng = rng_for("flower|" + key)
    h = rng.uniform(0.9, 1.6)
    e.part(parent, "Stem", (0.3, h, 0.3), CF(x, y + h / 2, z), C["stem"], shadow=False)
    head = CF(x, y + h + 0.1, z) * CF.yaw(rng.uniform(0, math.pi / 2))
    e.part(parent, "Center", (0.6, 0.4, 0.6), head, C["centre"], shadow=False)
    for ox, oz in ((0.62, 0), (-0.62, 0), (0, 0.62), (0, -0.62)):
        e.part(parent, "Petal", (0.7, 0.3, 0.7), head.off(ox, -0.03, oz), rgb, shadow=False)
    e.note_prop("Flower", (x, y + 1, z), (1.6, 2, 1.6))


def lamp(e, parent, base: CF, name="LampPost"):
    """Square timber post with a warm Neon lantern on its -Z face (ReferenceStyleKit.LampPost)."""
    m = e.model(parent, name)
    wd, w = C["woodDark"], C["wood"]
    e.part(m, "Base", (2.0, 1.0, 2.0), base.off(0, 0.5, 0), wd)
    e.part(m, "Post", (1.2, 9.5, 1.2), base.off(0, 5.25, 0), w)
    e.part(m, "Cap", (1.7, 0.6, 1.7), base.off(0, 10.2, 0), wd)
    e.part(m, "Arm", (0.8, 0.6, 1.6), base.off(0, 9.0, -1.2), wd)
    e.part(m, "LanternTop", (1.9, 0.4, 1.9), base.off(0, 8.5, -1.75), wd)
    g = e.part(m, "LanternGlow", (1.4, 1.8, 1.4), base.off(0, 7.4, -1.75), C["glow"], studs=False,
               jit=False, material="Neon", shadow=False)
    e.point_light(g, C["glow"], 14, 1.2)
    e.part(m, "LanternBottom", (1.9, 0.4, 1.9), base.off(0, 6.3, -1.75), wd)
    for x in (-0.8, 0.8):
        e.part(m, "LanternFrame", (0.3, 1.8, 0.3), base.off(x, 7.4, -2.5), wd)
    e.note_prop(name, base.off(0, 5, 0).p, (2, 10, 2))
    return m


def awning(e, parent, frame: CF, width, depth, rise, rgb):
    """Sloped striped awning with a toothed valance; frame's -Z is the front."""
    stripes = max(3, int(width / 2.6 + 0.5))
    sw = width / stripes
    slope = math.atan2(rise, depth)
    ln = math.sqrt(depth * depth + rise * rise)
    for i in range(stripes):
        x = -width / 2 + (i + 0.5) * sw
        cf = frame * CF(x, rise / 2, 0) * CF.angles(-slope, 0, 0)
        e.part(parent, "AwningStripe", (sw + 0.02, 0.5, ln + 0.6), cf, rgb if i % 2 == 0 else C["white"])
    teeth = stripes * 2
    tw = width / teeth
    for i in range(teeth):
        x = -width / 2 + (i + 0.5) * tw
        front = frame * CF(x, -0.25, -depth / 2 - 0.3)
        col = rgb if i % 2 == 0 else C["white"]
        e.part(parent, "ValanceBand", (tw + 0.02, 0.8, 0.4), front.off(0, -0.4, 0), col)
        m = front.off(0, -0.8, 0).p
        r = frame.right()
        a = front.off(0, -1.8, 0).p
        e.wedge_tri(parent, "ValanceTooth", vadd(m, vmul(r, 0.01)), front.off(-tw / 2, -0.8, 0).p, a, 0.4, col)
        e.wedge_tri(parent, "ValanceTooth", vsub(m, vmul(r, 0.01)), front.off(tw / 2, -0.8, 0).p, a, 0.4, col)


def board(e, parent, cf: CF, w, h, text=None, *, thick=0.5, name="NameBoard", ppu=24):
    """Brown wooden board with a dark frame (front = local -Z) and optional pixel text."""
    b = e.part(parent, name, (w, h, thick), cf, C["board"])
    if text:
        e.surface_text(b, text, ppu=ppu)
    frame_around(e, parent, cf, w, h, thick)
    return b


def frame_around(e, parent, cf: CF, w, h, thick, bar=0.4, ground=None, roof=False):
    """Dark frame strips OUTSIDE a board's rectangle so its Front face stays clear.
    With `ground` (world y), the side strips run down to it as legs."""
    d = thick + 0.3
    zc = 0.15                       # flush with the front face, proud at the back
    e.part(parent, "FrameTop", (w + 2 * bar, bar, d), cf.off(0, h / 2 + bar / 2, zc), C["frame"])
    if ground is None:
        e.part(parent, "FrameBottom", (w + 2 * bar, bar, d), cf.off(0, -h / 2 - bar / 2, zc), C["frame"])
        for sx in (-1, 1):
            e.part(parent, "FrameSide", (bar, h + 2 * bar, d), cf.off(sx * (w / 2 + bar / 2), 0, zc), C["frame"])
    else:
        top = cf.p[1] + h / 2 + bar
        hgt = top - ground
        for sx in (-1, 1):
            e.part(parent, "FrameLeg", (bar * 1.6, hgt, d + 0.2),
                   cf.off(sx * (w / 2 + bar * 0.8), (ground + hgt / 2) - cf.p[1], zc), C["woodDark"])
    if roof:
        e.part(parent, "FrameRoof", (w + 2 * bar + 1.2, 0.5, d + 1.2), cf.off(0, h / 2 + bar + 0.25, zc), C["woodDark"])


def fence(e, parent, a, b, y, key, gap=None, post_every=3.5, height=3.0):
    """Wooden fence from a=(x,z) to b=(x,z) on ground y; `gap` = (t0, t1) fraction kept open.

    FIXED 2026-10-13 (Chop for Eggs, user screenshot): the gap used to drop the posts
    inside it and end the rails half a post-spacing short, so the opening was framed by
    a free-standing post and a rail stub that met nothing. Now a GATE POST stands exactly
    on each gap edge, the rails run to it, and regular posts too close to a gate post are
    dropped so no two posts touch. Rails sit at fractions of `height`.
    """
    L = math.dist(a, b)
    if L < 0.5:
        return
    ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    yaw = math.atan2(-uz, ux)                 # local X along the fence
    n = max(1, int(L / post_every))
    min_dt = 1.2 / L                           # closest a regular post may stand to a gate post

    def post(t, name="FencePost", w=0.8):
        x, z = a[0] + ux * L * t, a[1] + uz * L * t
        e.part(parent, name, (w, height, w), CF.yaw(yaw, x, y + height / 2, z), C["woodDark"])

    for i in range(n + 1):
        t = i / n
        if gap is not None and gap[0] - min_dt < t < gap[1] + min_dt:
            continue
        post(t)
    if gap is not None:
        post(gap[0], "GatePost", 1.0)
        post(gap[1], "GatePost", 1.0)
    spans = [(0.0, 1.0)] if gap is None else [(0.0, gap[0]), (gap[1], 1.0)]
    for t0, t1 in spans:
        if t1 - t0 <= 0.02:
            continue
        mx, mz = a[0] + ux * L * (t0 + t1) / 2, a[1] + uz * L * (t0 + t1) / 2
        for f in (0.33, 0.75):
            e.part(parent, "FenceRail", (L * (t1 - t0), 0.45, 0.4), CF.yaw(yaw, mx, y + height * f, mz), C["wood"])


def voxel_log(e, parent, x, y, z, key, scale=1.0):
    """Chunky upright voxel stump, player height (~5.5) at scale 1, with an axe in the top.

    `scale` (added 2026-10-12, Chop for Eggs: the user wanted a smaller stump in the
    corner of the training area) shrinks every size and offset about the base."""
    s = float(scale)
    rng = rng_for("log|" + key)
    bark, barkD, cut, ring = C["trunk"], C["trunkDark"], (222, 170, 104), (176, 112, 58)
    e.part(parent, "LogCore", (4.2 * s, 5.0 * s, 4.2 * s), CF(x, y + 2.5 * s, z), bark)
    for band, (y0, h) in enumerate(((0.0, 2.6), (2.6, 2.4))):
        for sx, sz, w, d in ((1, 0, 0.6, 4.6), (-1, 0, 0.6, 4.6), (0, 1, 4.6, 0.6), (0, -1, 4.6, 0.6)):
            off = rng.uniform(-0.12, 0.12)
            col = barkD if (band + abs(sx)) % 2 == 0 else bark
            e.part(parent, "Bark", (w * s, h * s, d * s),
                   CF(x + sx * (2.2 + off) * s, y + (y0 + h / 2) * s, z + sz * (2.2 + off) * s), col)
    e.part(parent, "CutTop", (4.0 * s, 0.3 * s, 4.0 * s), CF(x, y + 5.15 * s, z), cut)
    e.part(parent, "CutRing", (2.4 * s, 0.34 * s, 2.4 * s), CF(x, y + 5.17 * s, z), ring)
    e.part(parent, "CutHeart", (0.9 * s, 0.38 * s, 0.9 * s), CF(x, y + 5.19 * s, z), cut)
    for sx, sz in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
        e.part(parent, "Root", (1.6 * s, 1.0 * s, 1.6 * s), CF(x + sx * 2.2 * s, y + 0.5 * s, z + sz * 2.2 * s)
               * CF.yaw(0.3 * sx), barkD)
    tilt = CF(x + 0.6 * s, y + 5.0 * s, z) * CF.angles(0, rng.uniform(0, 3.1), math.radians(18))
    e.part(parent, "AxeHandle", (0.4 * s, 3.4 * s, 0.4 * s), tilt.off(0, 1.5 * s, 0), C["wood"])
    e.part(parent, "AxeHead", (1.6 * s, 1.1 * s, 0.3 * s), tilt.off(0.6 * s, 0.2 * s, 0), (170, 176, 186), jit=False)
    e.note_prop("TrainingLog", (x, y + 3 * s, z), (5 * s, 6 * s, 5 * s))

def small_tree(e, parent, x, y, z, key, leaf=None, leaf_dark=None):
    """Small voxel tree for the compound edges (decoration, sunk trunk)."""
    rng = rng_for("tree|" + key)
    lf, ld = leaf or C["leaf"], leaf_dark or C["leafDark"]
    e.part(parent, "Trunk", (1.8, 5.0, 1.8), CF(x, y + 1.5, z), C["trunk"])        # sunk 1 stud
    e.part(parent, "Trunk", (1.5, 4.0, 1.5), CF(x + 0.2, y + 5.5, z), C["trunkDark"])
    yaw = rng.uniform(0, 1.5)
    base = CF(x, y, z) * CF.yaw(yaw)
    e.part(parent, "Crown", (8.0, 2.8, 8.0), base.off(0, 8.4, 0), ld)
    e.part(parent, "Crown", (6.2, 2.6, 6.2), base.off(0.3, 10.9, -0.2), lf)
    e.part(parent, "Crown", (4.0, 2.2, 4.0), base.off(-0.2, 13.0, 0.3), lf)
    for sx, sz in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
        h = rng.uniform(1.2, 2.2)
        e.part(parent, "LeafDrop", (1.6, h, 1.6), base.off(sx * 3.4, 7.0 - h / 2 + 0.6, sz * 3.4), ld)
    e.note_prop("Tree", (x, y + 7, z), (8, 14, 8))


def plank_house(e, parent, F: CF, w, d, eave, siding, roof, awning_rgb, title, *, rise=4.5,
                window=(2.6, 6.6), collide_walls=True, tag="Stall"):
    """Plank-sided market stall house (ShopHouseBuilder rules) on floor frame F, front = -Z.
    Footprint w (local X) by d (local Z); walls collide, roof and trim do not."""
    HW, ZF, ZB = w / 2, -d / 2, d / 2
    WX = min(w / 2 - 2.0, 5.0)
    WY0, WY1 = window
    rowH = 0.9
    DARK, STONE = (88, 50, 26), C["stone"]

    def L(x, y, z):
        return F.off(x, y, z)

    def wall(name, size, cf, col):
        e.part(parent, name, size, cf, col, collide=collide_walls, tag=tag)

    y = 1.2
    while y < eave - 0.3:
        row = int(math.floor(y / rowH + 0.5))
        tone = siding[row % 2]
        off = 0.06 if row % 2 == 0 else 0.0
        h = min(rowH - 0.04, eave - y)
        yc = y + h / 2
        if y + rowH <= WY0 + 0.01 or y >= WY1 - 0.01:
            wall("Siding", (2 * HW, h, 0.5), L(0, yc, ZF - 0.25 - off), tone)
        else:
            sw = HW - WX - 0.35
            wall("Siding", (sw, h, 0.5), L(-HW + sw / 2, yc, ZF - 0.25 - off), tone)
            wall("Siding", (sw, h, 0.5), L(HW - sw / 2, yc, ZF - 0.25 - off), tone)
        wall("Siding", (2 * HW, h, 0.5), L(0, yc, ZB + 0.25 + off), tone)
        for sx in (-1, 1):
            wall("Siding", (0.5, h, d), L(sx * (HW + 0.25 + off), yc, 0), tone)
        y += rowH
    # skirting, corner posts, wall plates
    wall("Skirting", (2 * HW + 1, 1.2, 0.9), L(0, 0.6, ZF - 0.35), STONE)
    wall("Skirting", (2 * HW + 1, 1.2, 0.9), L(0, 0.6, ZB + 0.35), STONE)
    for sx in (-1, 1):
        wall("Skirting", (0.9, 1.2, d), L(sx * (HW + 0.35), 0.6, 0), STONE)
        for z in (ZF - 0.3, ZB + 0.3):
            wall("CornerPost", (1.6, eave, 1.6), L(sx * (HW + 0.3), eave / 2, z), DARK)
    e.part(parent, "WallPlate", (2 * HW + 1.6, 0.7, 0.9), L(0, eave - 0.35, ZF - 0.45), DARK)
    # window frame and a collidable counter in front of it
    e.part(parent, "WindowLintel", (2 * WX + 1.6, 0.8, 0.9), L(0, WY1 + 0.4, ZF - 0.45), DARK)
    for sx in (-1, 1):
        e.part(parent, "WindowJamb", (0.8, WY1 - WY0 + 0.8, 0.9), L(sx * (WX + 0.4), (WY0 + WY1) / 2, ZF - 0.45), DARK)
    e.part(parent, "CounterBody", (2 * WX + 1.0, WY0 + 0.2, 1.6), L(0, (WY0 + 0.2) / 2, ZF - 0.8), C["wood"],
           collide=True, tag="Counter")
    e.part(parent, "CounterLip", (2 * WX + 1.6, 0.35, 2.0), L(0, WY0 + 0.35, ZF - 0.9), (170, 104, 52))
    awning(e, parent, L(0, WY1 + 0.9, ZF - 1.5), 2 * WX + 2, 2.4, 0.9, awning_rgb)
    # wall lanterns
    for sx in (-1, 1):
        x = sx * (WX + 1.9)
        e.part(parent, "LanternBracket", (0.3, 0.3, 1.0), L(x, 7.6, ZF - 0.9), DARK)
        e.part(parent, "LanternCap", (1.3, 0.35, 1.3), L(x, 7.45, ZF - 1.5), (40, 36, 34))
        g = e.part(parent, "LanternGlow", (0.9, 1.3, 0.9), L(x, 6.6, ZF - 1.5), C["glow"], studs=False,
                   jit=False, material="Neon", shadow=False)
        e.point_light(g, (255, 190, 110), 12, 1.0)
        e.part(parent, "LanternBase", (1.1, 0.3, 1.1), L(x, 5.8, ZF - 1.5), (40, 36, 34))
    # gable roof, ridge along local X
    RZF, RZB = ZF - 1.6, ZB + 1.2
    mid = (RZF + RZB) / 2

    def slope(a0):
        ln = abs(mid - a0)
        h = math.sqrt(ln * ln + rise * rise)
        ang = math.atan2(rise, mid - a0)
        for i in range(4):
            t = (i + 0.5) / 4
            e.part(parent, "Shingles", (2 * (HW + 1.2), 0.55, h / 4 + 0.35),
                   F * CF(0, eave + rise * t + 0.25 + (i % 2) * 0.08, a0 + (mid - a0) * t) * CF.angles(-ang, 0, 0),
                   roof[i % 2])
    slope(RZF)
    slope(RZB)
    e.part(parent, "RidgeCap", (2 * HW + 3.0, 0.7, 1.2), L(0, eave + rise + 0.55, mid), DARK)
    for sx in (-1, 1):
        x = sx * (HW + 0.75)
        m, apex = L(x, eave, mid).p, L(x, eave + rise - 0.3, mid).p
        e.wedge_tri(parent, "Gable", m, L(x, eave, RZF + 0.4).p, apex, 0.5, siding[0])
        e.wedge_tri(parent, "Gable", m, L(x, eave, RZB - 0.4).p, apex, 0.5, siding[0])
    # name board hanging in front of the roof edge
    bw = min(2 * HW - 1.0, len(title) * 1.35 + 4)
    sign = L(0, eave + 1.2, RZF - 0.4)
    board(e, parent, sign, bw, 2.6, title, ppu=30)
    for sx in (-1, 1):
        e.part(parent, "BoardHanger", (0.25, 1.4, 0.25), sign.off(sx * (bw / 2 - 1), -2.0, 0.1), C["iron"])
    e.note_prop(title, F.off(0, eave / 2, 0).p, (w, eave, d))


# --------------------------------------------------------------------------
# demo / self-test
# --------------------------------------------------------------------------

def demo(path):
    e = Emitter()
    root = e.folder(e.root, "StyleKitDemo")
    e.block(root, "Ground", -40, 40, -1, 0, -40, 40, C["grass"], collide=True)
    hill(e, root, 0, [(-30, -10, 20, 36, 12), (-28, -12, 26, 36, 20), (-26, -14, 31, 36, 28)],
         C["earth"], C["grass"], faces=("-z",), key="demo")
    plank_house(e, root, CF.facing(0, -1, 10, 0, 20), 16, 6, 10, ((184, 54, 42), (162, 44, 34)),
                ((74, 46, 30), (60, 38, 26)), (40, 136, 220), "AXE SHOP")
    lamp(e, root, CF(0, 0, 0))
    for i in range(6):
        tuft(e, root, -20 + i * 3, 0, -10, f"d{i}")
    flower(e, root, 0, 0, -14, FLOWERS[1], "d")
    voxel_log(e, root, 20, 0, -10, "d")
    small_tree(e, root, -20, 0, -25, "d")
    fence(e, root, (-10, -30), (10, -30), 0, "d", gap=(0.4, 0.6))
    board(e, root, CF.facing(0, -1, 0, 4, 30), 8, 3, "HELLO")
    e.write(path)
    print(f"wrote {path}: {e.parts} parts, {len(e.boxes)} collidable")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--demo", metavar="OUT.rbxmx", help="emit one of every prop to this file")
    a = ap.parse_args(argv)
    if a.demo:
        demo(a.demo)
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
