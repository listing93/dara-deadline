"""產生 DARA 實驗用的固定測試場景（所有組員用同一個 .blend，結果才能比較）。

用法（在自己電腦上用 Blender 執行，不需要 AWS）：
    blender -b --factory-startup --python scripts/make_test_scene.py -- scenes/dara_test.blend

場景內容：地板 + 5 個會旋轉/移動的物體 + 攝影機 + 太陽光，共 120 格，Cycles CPU。
單格渲染時間會依機器不同，目標是在雲端 worker 上每格 10～30 秒；
太快就把 job 參數 Samples 調高，太慢就調低（不用改這個檔）。
"""
import math
import os
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
out_path = os.path.abspath(argv[0] if argv else "dara_test.blend")
os.makedirs(os.path.dirname(out_path), exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, 120
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 32
scene.render.resolution_x, scene.render.resolution_y = 640, 360
scene.render.fps = 24


def material(name, rgb, metallic=0.0, roughness=0.4):
    m = bpy.data.materials.new(name)
    try:
        m.use_nodes = True
    except Exception:
        pass
    bsdf = m.node_tree.nodes.get("Principled BSDF") if m.node_tree else None
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
        bsdf.inputs["Metallic"].default_value = metallic
        bsdf.inputs["Roughness"].default_value = roughness
    return m


# 地板
bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 0, 0))
bpy.context.object.data.materials.append(material("Floor", (0.8, 0.8, 0.8), roughness=0.6))

# 物體
adders = [
    bpy.ops.mesh.primitive_monkey_add,
    bpy.ops.mesh.primitive_uv_sphere_add,
    bpy.ops.mesh.primitive_torus_add,
    bpy.ops.mesh.primitive_cube_add,
    bpy.ops.mesh.primitive_cone_add,
]
colors = [(0.9, 0.2, 0.2), (0.2, 0.6, 0.9), (0.9, 0.7, 0.1), (0.3, 0.8, 0.3), (0.7, 0.3, 0.9)]
for i, (add, rgb) in enumerate(zip(adders, colors)):
    angle = i / len(adders) * 2 * math.pi
    add(location=(4 * math.cos(angle), 4 * math.sin(angle), 1.2))
    obj = bpy.context.object
    obj.data.materials.append(material(f"M{i}", rgb, metallic=0.5 if i % 2 else 0.0))
    try:
        bpy.ops.object.shade_smooth()
    except Exception:
        pass
    for f, rot in ((1, 0.0), (120, 2 * math.pi)):
        obj.rotation_euler = (0, 0, rot + angle)
        obj.location.z = 1.2 + (0.8 if f == 120 else 0.0) * (1 if i % 2 else -0.5)
        obj.keyframe_insert("rotation_euler", frame=f)
        obj.keyframe_insert("location", frame=f)

# 光源
sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", type="SUN"))
sun.data.energy = 3.0
sun.rotation_euler = (math.radians(50), 0, math.radians(30))
scene.collection.objects.link(sun)

# 攝影機：繞場景轉一圈
cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
scene.collection.objects.link(cam)
scene.camera = cam
target = bpy.data.objects.new("Target", None)
scene.collection.objects.link(target)
con = cam.constraints.new(type="TRACK_TO")
con.target = target
for f in (1, 60, 120):
    a = (f - 1) / 119 * math.pi
    cam.location = (11 * math.cos(a), 11 * math.sin(a), 5)
    cam.keyframe_insert("location", frame=f)

# 世界背景
world = bpy.data.worlds.new("World")
scene.world = world
try:
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.05, 0.07, 0.1, 1)
except Exception:
    pass

bpy.ops.wm.save_as_mainfile(filepath=out_path)
print(f"DARA test scene saved: {out_path}")
