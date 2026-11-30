"""Generate the DARA test scene with only procedural assets (works in Blender 4.2 - 5.x).

Usage:
  blender -b --factory-startup --python scripts/make_test_scene.py -- scenes/dara_test.blend
  blender -b --factory-startup --python scripts/make_test_scene.py -- scenes/dara_test.blend --samples 32
Options after the output path: --samples N --width W --height H --frames N
"""
import argparse
import math
import os
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
p = argparse.ArgumentParser()
p.add_argument("out", nargs="?", default="scenes/dara_test.blend")
p.add_argument("--samples", type=int, default=32)
p.add_argument("--width", type=int, default=640)
p.add_argument("--height", type=int, default=360)
p.add_argument("--frames", type=int, default=120)
a = p.parse_args(argv)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"  # same work every frame
scene = bpy.context.scene
scene.name = "DARA"


def nodes_on(idblock):
    try:
        idblock.use_nodes = True  # deprecated (always on) in newer Blender
    except Exception:
        pass


def material(name, color, metallic=0.0, roughness=0.4, checker=None):
    m = bpy.data.materials.new(name)
    nodes_on(m)
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if checker:
        c = nt.nodes.new("ShaderNodeTexChecker")
        c.inputs["Scale"].default_value = 12
        c.inputs["Color1"].default_value = (*color, 1)
        c.inputs["Color2"].default_value = (*checker, 1)
        nt.links.new(c.outputs["Color"], bsdf.inputs["Base Color"])
    return m


def smooth(obj):
    for poly in getattr(obj.data, "polygons", []):
        poly.use_smooth = True
    return obj


bpy.ops.mesh.primitive_plane_add(size=30)
bpy.context.object.data.materials.append(
    material("Floor", (0.8, 0.8, 0.8), roughness=0.3, checker=(0.15, 0.15, 0.18)))

bpy.ops.object.empty_add(location=(0, 0, 0))
pivot = bpy.context.object
pivot.name = "Pivot"

bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 1.6))
monkey = smooth(bpy.context.object)
monkey.data.materials.append(material("Gold", (1.0, 0.72, 0.3), metallic=1.0, roughness=0.25))
mod = monkey.modifiers.new("Subsurf", "SUBSURF")
mod.levels = mod.render_levels = 2
monkey.parent = pivot

bpy.ops.mesh.primitive_cylinder_add(radius=1.1, depth=0.6, location=(0, 0, 0.3))
bpy.context.object.data.materials.append(material("Pedestal", (0.9, 0.9, 0.92), roughness=0.15))

glass = bpy.data.materials.new("Glass")
nodes_on(glass)
g = glass.node_tree.nodes["Principled BSDF"]
g.inputs["Transmission Weight"].default_value = 1.0
g.inputs["Roughness"].default_value = 0.02
g.inputs["IOR"].default_value = 1.45
colors = [(0.9, 0.1, 0.1), (0.1, 0.5, 0.9), (0.1, 0.8, 0.3), (0.9, 0.5, 0.1), (0.6, 0.2, 0.9)]
for i in range(6):
    ang = i * math.tau / 6
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.45, location=(2.6 * math.cos(ang), 2.6 * math.sin(ang), 0.45))
    s = smooth(bpy.context.object)
    s.data.materials.append(glass if i % 2 == 0 else material(f"Ball{i}", colors[i % 5], roughness=0.3))
    s.parent = pivot

scene.frame_start, scene.frame_end = 1, a.frames
scene.render.fps = 24
pivot.rotation_euler = (0, 0, 0)
pivot.keyframe_insert("rotation_euler", frame=1)
pivot.rotation_euler = (0, 0, math.tau)
pivot.keyframe_insert("rotation_euler", frame=a.frames + 1)

bpy.ops.object.light_add(type="AREA", location=(4, -4, 6))
key = bpy.context.object
key.data.energy = 1500
key.data.size = 3
key.rotation_euler = (math.radians(45), 0, math.radians(45))
bpy.ops.object.light_add(type="POINT", location=(-4, 3, 3))
bpy.context.object.data.energy = 400
bpy.context.object.data.color = (0.5, 0.7, 1.0)

world = bpy.data.worlds.new("World")
scene.world = world
nodes_on(world)
bg = world.node_tree.nodes.get("Background") or world.node_tree.nodes.new("ShaderNodeBackground")
bg.inputs["Color"].default_value = (0.05, 0.06, 0.09, 1)
bg.inputs["Strength"].default_value = 1.0
out = world.node_tree.nodes.get("World Output") or world.node_tree.nodes.new("ShaderNodeOutputWorld")
if not out.inputs["Surface"].is_linked:
    world.node_tree.links.new(bg.outputs["Background"], out.inputs["Surface"])

bpy.ops.object.camera_add(location=(0, -8.5, 3.6))
cam = bpy.context.object
cam.rotation_euler = (math.radians(73), 0, 0)
cam.data.lens = 40
scene.camera = cam

r = scene.render
r.engine = "CYCLES"
r.resolution_x, r.resolution_y, r.resolution_percentage = a.width, a.height, 100
r.image_settings.file_format = "PNG"
c = scene.cycles
c.device = "CPU"
c.samples = a.samples
c.use_adaptive_sampling = False
c.use_denoising = False
c.max_bounces = 8
c.seed = 0
c.use_animated_seed = False

path = os.path.abspath(a.out)
os.makedirs(os.path.dirname(path), exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=path)
print(f"saved {path}: {a.width}x{a.height}, frames 1-{a.frames}, samples {a.samples}, Blender {bpy.app.version_string}")
