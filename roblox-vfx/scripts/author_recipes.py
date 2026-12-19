#!/usr/bin/env python3
"""Author recipe JSON by hand from a compact spec, when no harvested pack is available.

    python author_recipes.py <spec.json> --out <dir>   # writes <dir>/<Name>.json per effect

WHY (2026-10-11, Chop for Eggs section 4): the VFX library was empty and the only way to
fill it - taking Creator Store packs into the account by hand - is something a run may
not ask the user to do. SKILL.md's own fallback is "authoring recipes by hand in the
recipe format", and the cost of doing that by hand is the 31-property boilerplate that
verify_vfx.py demands on every emitter (a short property set fails). This fills every
default so a spec only states what differs. It is a FALLBACK: harvested packs are the
better source, and every recipe written here carries "authored": true so the debt is
visible and can be replaced by a harvest later.

Spec format (all values optional except texture-less defaults):

  {"effects": [{"name": "X", "layers": [{
      "name": "Chips", "class": "ParticleEmitter",
      "mode": "burst", "count": 12,            # or "continuous" (uses rate)
      "texture": "sparkle",                    # sparkles|fire|smoke|explosion|sparkle
      "size": [[0,0.5],[1,0.1]], "transparency": [[0,0],[1,1]],
      "color": [[0,[1,1,1]],[1,[0.5,0.3,0.1]]]   # or just [r,g,b]
      "lifetime": [0.3,0.6], "speed": [10,20], "spread": [180,180],
      "accel": [0,-40,0], "rot": [0,360], "rotspeed": [-90,90], "drag": 2,
      "light_emission": 0, "shape": "Sphere", "direction": "Top", "rate": 0,
      "offset": [0,0,0]}]}]}

A light layer: {"name": "L", "class": "PointLight", "mode": "pulse",
                "from": 3, "seconds": 0.2, "range": 12, "color": [1,0.8,0.5]}
"""
import argparse
import json
import pathlib
import sys

TEX = {
    "sparkles": "rbxasset://textures/particles/sparkles_main.dds",
    "fire": "rbxasset://textures/particles/fire_main.dds",
    "smoke": "rbxasset://textures/particles/smoke_main.dds",
    "explosion": "rbxasset://textures/explosion.png",
    "sparkle": "rbxasset://textures/sparkle.png",
}


def nseq(v):
    if isinstance(v, (int, float)):
        v = [[0, v], [1, v]]
    return {"NumberSequence": [[float(k[0]), float(k[1]), float(k[2]) if len(k) > 2 else 0.0] for k in v]}


def cseq(v):
    if v and isinstance(v[0], (int, float)):
        v = [[0, v], [1, v]]
    return {"ColorSequence": [[float(k[0]), [float(c) for c in k[1]]] for k in v]}


def nrange(v):
    if isinstance(v, (int, float)):
        v = [v, v]
    return {"NumberRange": [float(v[0]), float(v[1])]}


def emitter(L):
    mode = L.get("mode", "burst")
    rate = float(L.get("rate", 0 if mode == "burst" else 10))
    tex = TEX[L.get("texture", "sparkles")]
    props = {
        "Acceleration": {"Vector3": [float(c) for c in L.get("accel", [0, 0, 0])]},
        "Brightness": 1.0,
        "Color": cseq(L.get("color", [1, 1, 1])),
        "Drag": float(L.get("drag", 0)),
        "EmissionDirection": {"Enum": "NormalId." + L.get("direction", "Top")},
        "Enabled": False if mode == "burst" else (mode == "continuous" and L.get("enabled", True)),
        "FlipbookFramerate": nrange(1),
        "FlipbookLayout": {"Enum": "ParticleFlipbookLayout.None"},
        "FlipbookMode": {"Enum": "ParticleFlipbookMode.Loop"},
        "FlipbookStartRandom": False,
        "Lifetime": nrange(L.get("lifetime", [0.5, 1.0])),
        "LightEmission": float(L.get("light_emission", 0)),
        "LightInfluence": float(L.get("light_influence", 0)),
        "LockedToPart": bool(L.get("locked", False)),
        "Orientation": {"Enum": "ParticleOrientation." + L.get("orientation", "FacingCamera")},
        "Rate": 0.0 if mode == "burst" else rate,
        "RotSpeed": nrange(L.get("rotspeed", [0, 0])),
        "Rotation": nrange(L.get("rot", [0, 0])),
        "Shape": {"Enum": "ParticleEmitterShape." + L.get("shape", "Box")},
        "ShapeInOut": {"Enum": "ParticleEmitterShapeInOut." + L.get("inout", "Outward")},
        "ShapeStyle": {"Enum": "ParticleEmitterShapeStyle." + L.get("style", "Volume")},
        "Size": nseq(L.get("size", 1)),
        "SpreadAngle": {"Vector2": [float(c) for c in L.get("spread", [0, 0])]},
        "Speed": nrange(L.get("speed", [5, 5])),
        "Squash": nseq(L.get("squash", 0)),
        "Texture": tex,
        "TimeScale": 1.0,
        "Transparency": nseq(L.get("transparency", [[0, 0], [1, 1]])),
        "VelocityInheritance": 0.0,
        "WindAffectsDrag": False,
        "ZOffset": float(L.get("zoffset", 0)),
    }
    emit = {"mode": mode}
    if mode == "burst":
        emit["count"] = int(L.get("count", 10))
    return {"name": L["name"], "class": "ParticleEmitter", "offset": L.get("offset", [0, 0, 0]),
            "emit": emit, "props": props}, tex


def light(L):
    emit = {"mode": L.get("mode", "pulse")}
    if emit["mode"] == "pulse":
        emit["from"] = float(L.get("from", 3))
        emit["seconds"] = float(L.get("seconds", 0.2))
    props = {"Brightness": float(L.get("from", 3)) if emit["mode"] == "constant" else 0.0,
             "Color": {"Color3": [float(c) for c in L.get("color", [1, 1, 1])]},
             "Enabled": emit["mode"] == "pulse", "Range": float(L.get("range", 10)), "Shadows": False}
    return {"name": L["name"], "class": "PointLight", "offset": L.get("offset", [0, 0, 0]),
            "emit": emit, "props": props}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    spec = json.load(open(a.spec, encoding="utf-8-sig"))
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for fx in spec["effects"]:
        layers, refs, dur = [], set(), 0.0
        for L in fx["layers"]:
            if L.get("class", "ParticleEmitter") == "PointLight":
                layers.append(light(L))
            else:
                layer, tex = emitter(L)
                layers.append(layer)
                refs.add(tex)
                dur = max(dur, float(layer["props"]["Lifetime"]["NumberRange"][1]))
        rec = {"name": fx["name"], "duration": round(dur, 3), "authored": True,
               "texture_portable": True, "texture_refs": sorted(refs), "layers": layers}
        (out / f"{fx['name']}.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
        print(f"wrote {fx['name']}.json  {len(layers)} layers")


if __name__ == "__main__":
    sys.exit(main())
