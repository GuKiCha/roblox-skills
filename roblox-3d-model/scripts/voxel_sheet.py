"""voxel_sheet.py - ONE contact sheet for a group of voxel GLBs, textured, rendered headless.

    "$BLENDER" --background --python voxel_sheet.py -- --list sheet_trees.json --out trees.png

--list is a JSON list of {"label": str, "glb": path, "png": optional path that replaces the embedded texture}.
Each asset is normalised to the same height, laid out in a row (wrapping every --cols) and viewed
from a 3/4 camera. Textures use Closest interpolation so atlas cells stay crisp.
The sheet exists for eyes: an agent LOOKS at it and decides whether each thing reads as the named object.
"""
import json
import math
import sys

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
import argparse  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--list", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--cols", type=int, default=6)
ap.add_argument("--cell", type=int, default=360)
ap.add_argument("--engine", default="BLENDER_EEVEE_NEXT")
a = ap.parse_args(argv)
items = json.load(open(a.list))

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
spacing = 1.6
for i, it in enumerate(items):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=it["glb"])
    objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    for o in objs:
        for slot in o.material_slots:
            m = slot.material
            if not m or not m.use_nodes:
                continue
            for n in m.node_tree.nodes:
                if n.type == "TEX_IMAGE":
                    n.interpolation = "Closest"
                    if it.get("png"):
                        n.image = bpy.data.images.load(it["png"])
    # normalise: unit height, base on z=0, centred, placed in a grid
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    s = 1.0 / max(mx.z - mn.z, mx.x - mn.x, mx.y - mn.y, 1e-6)
    col, row = i % a.cols, i // a.cols
    for o in objs:
        o.location = (o.location - Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z))) * s
        o.scale = o.scale * s
        o.location += Vector((col * spacing, -row * spacing * 1.25, 0))
    bpy.ops.object.text_add(location=(col * spacing - 0.5, -row * spacing * 1.25 - 0.75, 0))
    t = bpy.context.object
    t.data.body = it["label"]
    t.data.size = 0.11

cols = min(a.cols, len(items))
rows = math.ceil(len(items) / a.cols)
cx, cy = (cols - 1) * spacing / 2, -(rows - 1) * spacing * 1.25 / 2
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
scene.collection.objects.link(cam)
cam.data.type = "ORTHO"
cam.data.ortho_scale = max(cols * spacing, rows * spacing * 1.25 * cols / max(rows, 1)) * 1.08
cam.location = (cx + 6, cy - 9, 7)
d = Vector((cx, cy, 0.4)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
scene.camera = cam
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
sun.data.energy = 3.5
sun.rotation_euler = (math.radians(50), 0, math.radians(30))
scene.collection.objects.link(sun)
world = bpy.data.worlds.new("w")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.75, 0.78, 0.82, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.9
scene.world = world
try:
    scene.render.engine = a.engine
except TypeError:
    scene.render.engine = "BLENDER_EEVEE"
scene.view_settings.view_transform = "Standard"
scene.render.resolution_x = a.cell * cols
scene.render.resolution_y = int(a.cell * rows * 1.25)
scene.render.filepath = a.out
bpy.ops.render.render(write_still=True)
print(f"[voxel_sheet] wrote {a.out} ({len(items)} assets)")
