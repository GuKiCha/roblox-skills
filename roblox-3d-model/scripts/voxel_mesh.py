"""voxel_mesh.py - voxels in; a Roblox-ready GLB, a palette-atlas PNG and a MEASURED report out.

WHY THIS EXISTS (2026-10-11, Chop for Eggs). The user's art direction is blocky
voxel. Hi3DGen produces smooth organic meshes, which is the wrong style, and it
needs a 16 GB CUDA GPU that this machine does not have. Building the voxels from
parts makes hundreds of instances per tree, but the game needs ONE instance per
tree. So this script turns a voxel set into ONE surface mesh:

  * SURFACE greedy meshing. A face between two solid voxels is culled. Coplanar
    faces of the same colour key are merged into rectangles.
  * Colour comes from a small PALETTE ATLAS. Each colour is a solid cell of at
    least 16x16 px with a gutter, and every UV of a face sits at its cell CENTRE,
    so bilinear filtering can never bleed one colour into the next.
  * 1 voxel = 1 unit in the export, so measured studs equal voxel counts.
  * GLB, Y-up, CCW outward winding. The winding is never flipped.

EVERY number in the report is MEASURED by reading the written files back.
Nothing is copied from the generator's own state. Bounds and tri counts come from
parsing the GLB. Winding is checked as the geometric normal against the NORMAL
attribute. Atlas colours come from decoding the PNG and sampling each UV. This is
because hand-typed bounds have drifted by up to 47% in a real build.

Gates (each one can fail; prove it with --selftest):
  hidden_faces   faces emitted between two solid voxels. Must be 0.
  inward_faces   faces whose "inside" voxel is empty, i.e. pointing the wrong way. Must be 0.
  winding_bad    triangles whose geometric normal opposes their NORMAL. Must be 0.
  colour_misses  palette entries whose sampled atlas pixel != the requested hex. Must be 0.
                 (This catches the linear-vs-sRGB trap. Values are written as sRGB bytes.)

Usage
  python voxel_mesh.py --spec model.json --out DIR --name NAME [--no-cull]
  python voxel_mesh.py --archetype path/to/module.py:func --out DIR --name NAME
  python voxel_mesh.py --selftest --out DIR      # proves the gates FAIL on bad input

Spec JSON (or the dict an archetype function returns):
  {"voxels": [[x,y,z,key], ...]    key is "#rrggbb" or a slot name
   "palettes": {"Name": {key: "#rrggbb"}}   optional. One PNG per palette, all sharing one mesh
   "origin": [ox,oy,oz]           subtracted from voxel coords on export (e.g. trunk axis / ground)
   "jitter_block": 2              optional. Hash shade jitter (3 shades, +-6% value, +-1.4 deg hue) per block of N voxels
   "textured": true               false = untextured neutral mesh (tinted in game by MeshPart.Color)
   "meta": {...}}                 copied into the report
Archetype functions may also return {"vox": {(x,y,z): key}, ...} with tuple keys and rgb tuples.
"""
from __future__ import annotations

import argparse
import colorsys
import importlib.util
import json
import math
import struct
import sys
import zlib
from pathlib import Path

# --------------------------------------------------------------------------- helpers

def h32(*vals: int) -> int:
    """Deterministic integer hash (FNV-1a plus a final mix). Python's hash() is salted per process."""
    n = 2166136261
    for v in vals:
        n ^= int(v) & 0xFFFFFFFF
        n = (n * 16777619) & 0xFFFFFFFF
    n ^= n >> 15
    n = (n * 2246822519) & 0xFFFFFFFF
    n ^= n >> 13
    return n


def hex_to_rgb(s) -> tuple:
    if isinstance(s, (tuple, list)):
        return tuple(int(c) for c in s[:3])
    s = s.lstrip("#")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def rgb_to_hex(c) -> str:
    return "#%02X%02X%02X" % tuple(c)


SHADES = ((-0.06, -1.4), (0.0, 0.0), (0.06, 1.4))  # (value delta, hue delta in degrees)


def shade(rgb, k: int) -> tuple:
    dv, dh = SHADES[k]
    h, s, v = colorsys.rgb_to_hsv(*(c / 255.0 for c in rgb))
    h = (h + dh / 360.0) % 1.0
    v = max(0.0, min(1.0, v * (1.0 + dv)))
    return tuple(int(round(c * 255)) for c in colorsys.hsv_to_rgb(h, s, v))


def apply_jitter(vox: dict, block: int, salt: int = 0) -> dict:
    """Swap each rgb key for one of 3 shades, picked by a hash of its N-voxel block.
    A block > 1 keeps runs mergeable, so the tri count stays in budget."""
    out = {}
    for p, c in vox.items():
        if isinstance(c, tuple) and len(c) == 3:
            k = h32(p[0] // block, p[1] // block, p[2] // block, salt) % 3
            out[p] = shade(c, k)
        else:
            out[p] = c
    return out


# --------------------------------------------------------------------------- greedy surface mesh

DIRS = [(d, s) for d in range(3) for s in (1, -1)]


def greedy_quads(vox: dict, cull: bool = True) -> list:
    """Return quads (d, s, plane, a, b, w, h, key). d = normal axis, s = +-1, (a,b) = cell in the (u,v) axes."""
    groups: dict = {}
    for p, k in vox.items():
        for d, s in DIRS:
            q = list(p)
            q[d] += s
            if cull and tuple(q) in vox:
                continue
            u, v = (d + 1) % 3, (d + 2) % 3
            plane = p[d] + (1 if s > 0 else 0)
            groups.setdefault((d, s, plane), {})[(p[u], p[v])] = k
    quads = []
    for (d, s, plane), mask in groups.items():
        used = set()
        for (a, b) in sorted(mask, key=lambda t: (t[1], t[0])):
            if (a, b) in used:
                continue
            k = mask[(a, b)]
            ok = lambda c: c in mask and c not in used and mask[c] == k  # noqa: E731
            w = 1
            while ok((a + w, b)):
                w += 1
            h = 1
            while all(ok((a + i, b + h)) for i in range(w)):
                h += 1
            for i in range(w):
                for j in range(h):
                    used.add((a + i, b + j))
            quads.append((d, s, plane, a, b, w, h, k))
    return quads


def quad_corners(d, s, plane, a, b, w, h) -> list:
    """Corners CCW seen from the side the normal points to (e_u x e_v = e_d for cyclic axes)."""
    u, v = (d + 1) % 3, (d + 2) % 3
    out = []
    for cu, cv in ((a, b), (a + w, b), (a + w, b + h), (a, b + h)):
        p = [0.0, 0.0, 0.0]
        p[d], p[u], p[v] = plane, cu, cv
        out.append(p)
    if s < 0:
        out = [out[0], out[3], out[2], out[1]]
    return out


def audit_quads(quads: list, vox: dict) -> dict:
    """Independent of how the quads were made: walk every unit cell of every quad."""
    hidden = inward = faces = 0
    for d, s, plane, a, b, w, h, _k in quads:
        u, v = (d + 1) % 3, (d + 2) % 3
        for i in range(w):
            for j in range(h):
                faces += 1
                inside = [0, 0, 0]
                inside[u], inside[v] = a + i, b + j
                inside[d] = plane - 1 if s > 0 else plane
                outside = list(inside)
                outside[d] += s
                if tuple(outside) in vox:
                    hidden += 1
                if tuple(inside) not in vox:
                    inward += 1
    return {"unit_faces": faces, "hidden_faces": hidden, "inward_faces": inward}


# --------------------------------------------------------------------------- atlas + PNG

def atlas_layout(keys: list, cell: int = 16, gutter: int = 4) -> tuple:
    n = max(1, len(keys))
    cols = math.ceil(math.sqrt(n))
    rows = math.ceil(n / cols)
    stride = cell + gutter
    need = max(cols, rows) * stride + gutter
    size = 64
    while size < need:
        size *= 2
    if size > 1024:
        raise SystemExit(f"atlas needs {size}px for {n} colours (cap 1024)")
    rects, uvs = {}, {}
    for i, k in enumerate(keys):
        x0 = gutter + (i % cols) * stride
        y0 = gutter + (i // cols) * stride
        rects[k] = (x0, y0)
        # glTF UV origin is the TOP-left of the image, the same as PNG row 0. No flip.
        uvs[k] = ((x0 + cell / 2) / size, (y0 + cell / 2) / size)
    return size, cell, gutter, rects, uvs


def paint_atlas(size, cell, gutter, rects, colours: dict) -> bytearray:
    px = bytearray(size * size * 3)
    g = gutter // 2  # bleed half the gutter with the cell's own colour
    for k, (x0, y0) in rects.items():
        r, gg, b = colours[k]
        for y in range(max(0, y0 - g), min(size, y0 + cell + g)):
            row = y * size * 3
            for x in range(max(0, x0 - g), min(size, x0 + cell + g)):
                i = row + x * 3
                px[i], px[i + 1], px[i + 2] = r, gg, b
    return px


def png_bytes(px: bytearray, size: int) -> bytes:
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        raw += px[y * size * 3:(y + 1) * size * 3]

    def chunk(t, data):
        c = struct.pack(">I", len(data)) + t + data
        return c + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    # sRGB chunk: the bytes ARE sRGB. Never write linear values here.
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"sRGB", b"\x00")
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def png_read(data: bytes) -> tuple:
    """Minimal reader for 8-bit RGB/RGBA PNGs, supporting all 5 filter types."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    pos, idat, w = 8, b"", None
    while pos < len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        t = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + ln]
        if t == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", body[:10])
            assert depth == 8 and ctype in (2, 6), f"unsupported PNG depth/type {depth}/{ctype}"
            bpp = 3 if ctype == 2 else 4
        elif t == b"IDAT":
            idat += body
        pos += 12 + ln
    raw = zlib.decompress(idat)
    stride = w * bpp
    out = bytearray(h * stride)
    prev = bytearray(stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, bpp, out


# --------------------------------------------------------------------------- GLB write / read

def _pad(b: bytes, fill: bytes = b"\x00") -> bytes:
    return b + fill * ((4 - len(b) % 4) % 4)


def write_glb(path: Path, name: str, quads: list, uvs: dict, origin, png: bytes | None,
              neutral=(200, 200, 200), flip_winding: bool = False) -> None:
    pos, nrm, tex, idx = [], [], [], []
    for d, s, plane, a, b, w, h, k in quads:
        cs = quad_corners(d, s, plane, a, b, w, h)
        n = [0.0, 0.0, 0.0]
        n[d] = float(s)
        base = len(pos)
        for c in cs:
            pos.append((c[0] - origin[0], c[1] - origin[1], c[2] - origin[2]))
            nrm.append(tuple(n))
            tex.append(uvs.get(k, (0.5, 0.5)))
        tri = [(0, 1, 2), (0, 2, 3)] if not flip_winding else [(0, 2, 1), (0, 3, 2)]
        for t in tri:
            idx.extend(base + i for i in t)
    nv = len(pos)
    big = nv > 65535
    bpos = b"".join(struct.pack("<3f", *p) for p in pos)
    bnrm = b"".join(struct.pack("<3f", *p) for p in nrm)
    btex = b"".join(struct.pack("<2f", *p) for p in tex)
    bidx = struct.pack(f"<{len(idx)}{'I' if big else 'H'}", *idx)
    blobs = [bpos, bnrm, btex, bidx] + ([png] if png else [])
    views, binary, off = [], b"", 0
    for i, bl in enumerate(blobs):
        v = {"buffer": 0, "byteOffset": off, "byteLength": len(bl)}
        if i < 3:
            v["target"] = 34962
        elif i == 3:
            v["target"] = 34963
        views.append(v)
        padded = _pad(bl)
        binary += padded
        off += len(padded)
    mins = [min(p[i] for p in pos) for i in range(3)]
    maxs = [max(p[i] for p in pos) for i in range(3)]
    acc = [
        {"bufferView": 0, "componentType": 5126, "count": nv, "type": "VEC3", "min": mins, "max": maxs},
        {"bufferView": 1, "componentType": 5126, "count": nv, "type": "VEC3"},
        {"bufferView": 2, "componentType": 5126, "count": nv, "type": "VEC2"},
        {"bufferView": 3, "componentType": 5125 if big else 5123, "count": len(idx), "type": "SCALAR"},
    ]
    mat = {"name": f"{name}_mat", "pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 1.0}}
    g = {"asset": {"version": "2.0", "generator": "roblox-3d-model/voxel_mesh.py"},
         "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": name}],
         "meshes": [{"name": name, "primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                                                   "indices": 3, "material": 0}]}],
         "materials": [mat], "accessors": acc, "bufferViews": views,
         "buffers": [{"byteLength": len(binary)}]}
    if png:
        mat["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
        g["textures"] = [{"sampler": 0, "source": 0}]
        g["samplers"] = [{"magFilter": 9728, "minFilter": 9728, "wrapS": 33071, "wrapT": 33071}]
        g["images"] = [{"bufferView": 4, "mimeType": "image/png"}]
    else:
        mat["pbrMetallicRoughness"]["baseColorFactor"] = [c / 255.0 for c in neutral] + [1.0]
    js = _pad(json.dumps(g, separators=(",", ":")).encode(), b" ")
    total = 12 + 8 + len(js) + 8 + len(binary)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total))
        f.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        f.write(struct.pack("<II", len(binary), 0x004E4942) + binary)


def measure_glb(path: Path) -> dict:
    """Parse the GLB from disk. These are the numbers the report carries."""
    data = Path(path).read_bytes()
    magic, _ver, _ln = struct.unpack("<III", data[:12])
    assert magic == 0x46546C67, "not a GLB"
    jl = struct.unpack("<I", data[12:16])[0]
    g = json.loads(data[20:20 + jl])
    bl = struct.unpack("<I", data[20 + jl:24 + jl])[0]
    binary = data[28 + jl:28 + jl + bl]
    prim = g["meshes"][0]["primitives"][0]

    def read(ai):
        a = g["accessors"][ai]
        v = g["bufferViews"][a["bufferView"]]
        n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[a["type"]]
        fmt = {5126: "f", 5125: "I", 5123: "H"}[a["componentType"]]
        cnt = a["count"] * n
        flat = struct.unpack_from(f"<{cnt}{fmt}", binary, v["byteOffset"] + a.get("byteOffset", 0))
        return [flat[i:i + n] for i in range(0, cnt, n)] if n > 1 else list(flat)
    P = read(prim["attributes"]["POSITION"])
    N = read(prim["attributes"]["NORMAL"])
    I = read(prim["indices"])
    mn = [min(p[i] for p in P) for i in range(3)]
    mx = [max(p[i] for p in P) for i in range(3)]
    bad = 0
    for t in range(0, len(I), 3):
        a, b, c = P[I[t]], P[I[t + 1]], P[I[t + 2]]
        e1 = [b[i] - a[i] for i in range(3)]
        e2 = [c[i] - a[i] for i in range(3)]
        cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
        n = N[I[t]]
        if cr[0] * n[0] + cr[1] * n[1] + cr[2] * n[2] <= 0:
            bad += 1
    return {"tris": len(I) // 3, "verts": len(P), "min": mn, "max": mx,
            "size": [round(mx[i] - mn[i], 4) for i in range(3)],
            "centre": [round((mx[i] + mn[i]) / 2, 4) for i in range(3)],
            "winding_bad": bad, "textured": "images" in g}


# --------------------------------------------------------------------------- build

def normalise_spec(spec: dict) -> dict:
    if "vox" in spec:
        vox = {tuple(int(c) for c in p): k for p, k in spec["vox"].items()}
    else:
        vox = {}
        for x, y, z, k in spec["voxels"]:
            vox[(int(x), int(y), int(z))] = hex_to_rgb(k) if isinstance(k, str) and k.startswith("#") else k
    vox = {p: (tuple(k) if isinstance(k, list) else k) for p, k in vox.items()}
    return {**spec, "vox": vox}


def build(spec: dict, out_dir: Path, name: str, cull: bool = True, flip_winding: bool = False) -> dict:
    spec = normalise_spec(spec)
    out_dir.mkdir(parents=True, exist_ok=True)
    vox = spec["vox"]
    textured = spec.get("textured", True)
    jb = spec.get("jitter_block")
    if textured and jb:
        vox = apply_jitter(vox, int(jb), int(spec.get("jitter_salt", 0)))
    if not textured:  # one key -> faces merge maximally; the game tints it
        vox = {p: "neutral" for p in vox}
    quads = greedy_quads(vox, cull=cull)
    aud = audit_quads(quads, vox)
    keys = sorted({q[7] for q in quads}, key=repr)
    origin = spec.get("origin", [0, 0, 0])
    report = {"name": name, "voxels": len(vox), "quads": len(quads), **aud, "cull": cull,
              "meta": spec.get("meta", {})}
    pngs = {}
    if textured:
        size, cell, gutter, rects, uvs = atlas_layout(keys)
        palettes = spec.get("palettes")
        if palettes:
            palettes = {pn: {k: hex_to_rgb(v) for k, v in pal.items()} for pn, pal in palettes.items()}
        else:
            palettes = {name: {k: k for k in keys}}
        for pn, pal in palettes.items():
            missing = [k for k in keys if k not in pal]
            if missing:
                raise SystemExit(f"palette {pn} lacks keys {missing}")
            data = png_bytes(paint_atlas(size, cell, gutter, rects, pal), size)
            pp = out_dir / f"{pn}.png"
            pp.write_bytes(data)
            pngs[pn] = (pp, pal)
        first_png = next(iter(pngs.values()))[0].read_bytes()
    else:
        uvs, first_png = {}, None
    glb = out_dir / f"{name}.glb"
    write_glb(glb, name, quads, uvs, origin, first_png, flip_winding=flip_winding)
    m = measure_glb(glb)
    report.update({"glb": str(glb), "tris": m["tris"], "verts": m["verts"], "bounds_min": m["min"],
                   "bounds_max": m["max"], "bounds_studs": m["size"], "bbox_centre": m["centre"],
                   "winding_bad": m["winding_bad"], "origin": list(origin)})
    # atlas colour check: decode each PNG from disk and sample at every UV
    report["atlas"] = {}
    misses = 0
    for pn, (pp, pal) in pngs.items():
        w, h, bpp, px = png_read(pp.read_bytes())
        found = []
        for k in keys:
            u, v = uvs[k]
            x, y = int(u * w), int(v * h)
            i = (y * w + x) * bpp
            got = rgb_to_hex(px[i:i + 3])
            want = rgb_to_hex(pal[k])
            if got != want:
                misses += 1
            found.append({"key": k if isinstance(k, str) else rgb_to_hex(k), "want": want, "got": got})
        report["atlas"][pn] = {"png": str(pp), "size": w, "colours": found}
    report["colour_misses"] = misses
    report["gates_pass"] = (aud["hidden_faces"] == 0 and aud["inward_faces"] == 0
                            and m["winding_bad"] == 0 and misses == 0)
    (out_dir / f"{name}.report.json").write_text(json.dumps(report, indent=1, default=str))
    return report


def load_archetype(ref: str) -> dict:
    path, func = ref.rsplit(":", 1)
    sp = importlib.util.spec_from_file_location("voxel_archetype", path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return getattr(mod, func)()


def selftest(out: Path) -> int:
    """The gates must FAIL on bad input, or they prove nothing."""
    cube = {"vox": {(x, y, z): (200, 120, 40) for x in range(3) for y in range(3) for z in range(3)}}
    good = build(cube, out / "selftest", "cube_culled")
    unculled = build(cube, out / "selftest", "cube_unculled", cull=False)
    flipped = build(cube, out / "selftest", "cube_flipped", flip_winding=True)
    rows = [("culled", good), ("unculled", unculled), ("flipped", flipped)]
    for n, r in rows:
        print(f"[selftest] {n:9s} tris={r['tris']:4d} hidden={r['hidden_faces']:3d} inward={r['inward_faces']} "
              f"winding_bad={r['winding_bad']:3d} colour_misses={r['colour_misses']} gates_pass={r['gates_pass']}")
    ok = (good["gates_pass"] and good["tris"] == 12 and good["bounds_studs"] == [3, 3, 3]
          and unculled["hidden_faces"] > 0 and not unculled["gates_pass"]
          and flipped["winding_bad"] > 0 and not flipped["gates_pass"])
    print("[selftest]", "PASS: gates detect both defects" if ok else "FAIL: a gate did not fire")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec")
    ap.add_argument("--archetype", help="path/to/module.py:function returning a spec dict")
    ap.add_argument("--out", required=True)
    ap.add_argument("--name")
    ap.add_argument("--no-cull", action="store_true", help="emit hidden faces (for proving the gate fails)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    if a.selftest:
        return selftest(out)
    if not a.name or not (a.spec or a.archetype):
        ap.error("--name and one of --spec/--archetype are required")
    spec = json.loads(Path(a.spec).read_text()) if a.spec else load_archetype(a.archetype)
    r = build(spec, out, a.name, cull=not a.no_cull)
    print(json.dumps({k: r[k] for k in ("name", "tris", "bounds_studs", "hidden_faces", "inward_faces",
                                         "winding_bad", "colour_misses", "gates_pass")}))
    return 0 if r["gates_pass"] else 2


if __name__ == "__main__":
    sys.exit(main())
