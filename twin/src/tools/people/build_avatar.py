"""Convert a Microsoft Rocketbox avatar (FBX) of the city to the people rig (from the PeopleLab project).
Run: blender -b -P build_avatar.py -- <fbx> <texture_dir> <out_blend> <char_name>
The avatar keeps all of its own materials (body, head, helmet, tools, opacity ...) from the city's texture folder.
Steps: import, apply transforms, rename bones to the showcase scheme, thighs -> pelvis, point bones at their
children, bring the arms in from the 45 degree A-pose to ~12 degrees, bake that as the rest pose, rebuild materials
from the colour textures. Character faces -Y, left = +X (same as the procedural rig).
"""
import bpy, sys, math
from mathutils import Vector, Matrix

fbx, texdir, out, name = sys.argv[sys.argv.index("--") + 1:][:4]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=fbx)
arm = [o for o in bpy.data.objects if o.type == 'ARMATURE'][0]
mesh = [o for o in bpy.data.objects if o.type == 'MESH'][0]
for o in list(bpy.data.objects):
    o.animation_data_clear()
for a in list(bpy.data.actions):
    bpy.data.actions.remove(a)
for o in list(bpy.data.objects):
    if o.type == 'EMPTY':
        bpy.data.objects.remove(o)

# --- clean transforms (armature carries a 0.01 scale and a 90 degree rotation)
mw = mesh.matrix_world.copy()
mesh.parent = None
mesh.matrix_world = mw
for o in (arm, mesh):
    o.select_set(False)
bpy.context.view_layer.objects.active = arm
for o in (arm, mesh):
    bpy.ops.object.select_all(action='DESELECT')
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
bpy.context.view_layer.update()

# --- rename
FING = {"0": "Thumb", "1": "Index", "2": "Middle", "3": "Ring", "4": "Pinky"}
PART = ["Proximal", "Intermediate", "Distal"]
def newname(n):
    n = n.replace("Bip01 ", "")
    fixed = {"Pelvis": "Hips", "Spine": "Spine", "Spine1": "Chest", "Spine2": "UpperChest", "Neck": "Neck", "Head": "Head"}
    if n in fixed:
        return fixed[n]
    for s, S in (("L ", "Left"), ("R ", "Right")):
        if n.startswith(s):
            m = n[2:]
            base = {"Clavicle": "Shoulder", "UpperArm": "UpperArm", "Forearm": "LowerArm", "Hand": "Hand",
                    "Thigh": "UpperLeg", "Calf": "LowerLeg", "Foot": "Foot", "Toe0": "Toes"}
            if m in base:
                return S + base[m]
            if m.startswith("Finger"):
                d = m[6:]
                f = FING[d[0]]
                k = 0 if len(d) == 1 else int(d[1])
                return f"{S}{f}{PART[k]}"
    return "Face_" + n.replace(" ", "_")
bpy.context.view_layer.objects.active = arm
for b in arm.data.bones:
    b.name = newname(b.name)

# --- edit bones: thighs to pelvis, point bones at children, roll so local Z faces forward (-Y)
bpy.ops.object.mode_set(mode='EDIT')
eb = arm.data.edit_bones
for s in ("Left", "Right"):
    eb[s + "UpperLeg"].parent = eb["Hips"]
MAIN = {"Hips": "Spine", "Spine": "Chest", "Chest": "UpperChest", "UpperChest": "Neck", "Neck": "Head"}
for s in ("Left", "Right"):
    MAIN.update({s + "Shoulder": s + "UpperArm", s + "UpperArm": s + "LowerArm", s + "LowerArm": s + "Hand", s + "Hand": s + "MiddleProximal",
                 s + "UpperLeg": s + "LowerLeg", s + "LowerLeg": s + "Foot", s + "Foot": s + "Toes"})
    for f in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
        MAIN[s + f + "Proximal"] = s + f + "Intermediate"
        MAIN[s + f + "Intermediate"] = s + f + "Distal"
heads = {b.name: b.head.copy() for b in eb}
for n, c in MAIN.items():
    if n in eb and c in eb:
        eb[n].tail = heads[c]
# leaf bones
for n in ("Head",):
    eb[n].tail = eb[n].head + Vector((0, 0, 0.22))
for s in ("Left", "Right"):
    for f in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
        d = eb[s + f + "Distal"]
        par = eb[s + f + "Intermediate"]
        dirv = (par.tail - par.head).normalized()
        d.tail = d.head + dirv * 0.022
    t = eb[s + "Toes"]
    t.tail = t.head + Vector((0, -0.08, 0))
for b in eb:
    if (b.tail - b.head).length < 1e-4:
        b.tail = b.head + Vector((0, 0, 0.02))
    b.use_connect = False
for b in eb:
    b.align_roll(Vector((0, -1, 0)) if abs((b.tail - b.head).normalized().y) < 0.9 else Vector((0, 0, 1)))
bpy.ops.object.mode_set(mode='OBJECT')

arm.scale = (1, 1, 1)
arm.rotation_euler = (0, 0, 0)
arm.location = (0, 0, 0)
bpy.context.view_layer.update()
# --- arms: bring in from ~45 deg A-pose to ~12 deg, then bake as rest pose
for mod in list(mesh.modifiers):
    if mod.type == 'ARMATURE':
        bpy.context.view_layer.objects.active = mesh
        mesh.select_set(True)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode='POSE')
for s, sign in (("Left", 1), ("Right", -1)):
    pb = arm.pose.bones[s + "UpperArm"]
    head = pb.head.copy()
    a = math.radians(33) * sign
    R = Matrix.Rotation(a, 4, 'Y')
    T = Matrix.Translation(head) @ R @ Matrix.Translation(-head)
    pb.matrix = T @ pb.matrix
    bpy.context.view_layer.update()
bpy.ops.object.mode_set(mode='OBJECT')
# apply the armature modifier to the mesh at the posed state, then set the pose as the rest pose
bpy.context.view_layer.objects.active = mesh
for mod in list(mesh.modifiers):
    if mod.type == 'ARMATURE':
        bpy.ops.object.modifier_apply(modifier=mod.name)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode='POSE')
bpy.ops.pose.armature_apply()
bpy.ops.object.mode_set(mode='OBJECT')
mod = mesh.modifiers.new("Armature", 'ARMATURE')
mod.object = arm
mesh.parent = arm

# --- materials from the avatar's own colour textures (<prefix>_<part>_color.tga), keeping every part (helmet, tools, glasses ...)
import os
def find_color(mat_name):
    for ext in ("tga", "png"):
        p = os.path.join(texdir, mat_name + "_color." + ext)
        if os.path.exists(p):
            return p
    return None
for slot in mesh.material_slots:
    m = slot.material
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        if n.type != 'OUTPUT_MATERIAL' and n.type != 'BSDF_PRINCIPLED':
            nt.nodes.remove(n)
    bsdf = nt.nodes["Principled BSDF"]
    path = find_color(m.name)
    if path is None:
        print("RB_NO_TEXTURE", m.name)
        continue
    image = bpy.data.images.load(path)
    image.pack()
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = image
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.8
    if m.name.endswith("opacity"):
        nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
        m.blend_method = 'HASHED' if hasattr(m, "blend_method") else m.blend_method
mesh.name = name + "_Mesh"
arm.name = name
arm.data.name = name + "_Armature"
dims = mesh.dimensions
print("RB_BUILT", name, "height", round(max(v.co.z for v in mesh.data.vertices), 3), "bones", len(arm.data.bones))
bpy.ops.wm.save_as_mainfile(filepath=out)
