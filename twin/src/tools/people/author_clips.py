"""Author animation clips for a character .blend and export GLB.
Run: blender -b <char>.blend -P author_clips.py -- <out_glb> <clip_info.json>
Pose DSL: per bone euler XYZ degrees (delta in parent-accumulated armature-axis frame), cumulative.
Keys: tilt (hips pitch, legs auto-compensated), hipflex g, knee k (both legs), plant (keep ankles at rest y/z).
"""
import bpy, math, json, sys
from mathutils import Vector, Matrix, Euler

argv = sys.argv[sys.argv.index("--") + 1:]
OUT_GLB, OUT_INFO = argv[0], argv[1]
ao = [o for o in bpy.data.objects if o.type == 'ARMATURE'][0]
if ao.animation_data is None:
    ao.animation_data_create()
FPS = 30
bpy.context.scene.render.fps = FPS

bones = list(ao.pose.bones)
order = []
def visit(b):
    order.append(b)
    for c in b.children:
        visit(c)
visit([b for b in bones if b.parent is None][0])
rest = {b.name: b.bone.matrix_local.copy() for b in bones}
S = rest["LeftFoot"].translation.z  # not used for scale
HEIGHT_SCALE = max(v.co.z for v in [o for o in bpy.data.objects if o.type == 'MESH'][0].data.vertices) / 1.74


def build_pose(pose, hips_off=Vector((0, 0, 0))):
    """Return dict name -> armature-space 4x4 matrix, and local basis matrices."""
    P, W, basis = {}, {}, {}
    for pb in order:
        n = pb.name
        e = pose.get(n, (0, 0, 0))
        D = Euler([math.radians(a) for a in e], 'XYZ').to_matrix().to_4x4()
        Wp = W[pb.parent.name] if pb.parent else Matrix.Identity(4)
        Wb = Wp @ D
        W[n] = Wb
        R = rest[n]
        rot = (Wb.to_3x3() @ R.to_3x3()).to_4x4()
        if pb.parent:
            loc = rest[pb.parent.name].inverted() @ R
            pos = P[pb.parent.name] @ loc.translation
            pm = Matrix.Translation(pos) @ rot
            basis[n] = loc.inverted() @ P[pb.parent.name].inverted() @ pm
        else:
            pm = Matrix.Translation(R.translation + hips_off) @ rot
            basis[n] = R.inverted() @ pm
        P[n] = pm
    return P, basis


def expand(spec):
    """Turn high-level spec into pose dict + hips offset."""
    pose = {k: tuple(v) for k, v in spec.get("pose", {}).items()}
    t = spec.get("tilt", 0)
    g = spec.get("hipflex", 0)
    k = spec.get("knee", 0)
    gl = spec.get("hipflex_L", g)
    gr = spec.get("hipflex_R", g)
    kl = spec.get("knee_L", k)
    kr = spec.get("knee_R", k)
    def add(name, i, v):
        cur = list(pose.get(name, (0, 0, 0)))
        cur[i] += v
        pose[name] = tuple(cur)
    add("Hips", 0, t)
    for side, gg, kk in (("Left", gl, kl), ("Right", gr, kr)):
        add(side + "UpperLeg", 0, -t - gg)
        add(side + "LowerLeg", 0, kk)
        if spec.get("flat", True):
            net = -gg + kk  # net x rotation of shin frame excluding hips tilt (hips tilt cancelled by thigh)
            # foot D must cancel accumulated thigh+knee (thigh net -gg, knee kk)
            add(side + "Foot", 0, gg - kk)
    off = Vector(spec.get("hips", (0, 0, 0))) * HEIGHT_SCALE
    if spec.get("plant", True):
        P, _ = build_pose(pose)
        a = Vector(rest["LeftFoot"].translation)
        b = Vector(P["LeftFoot"].translation)
        auto = Vector((0, a.y - b.y, a.z - b.z))
        if spec.get("plant_y", True) is False:
            auto.y = 0
        off = off + auto
    return pose, off


def key_pose(spec, frame, mix=None):
    pose, off = expand(spec)
    P, basis = build_pose(pose, off)
    for pb in order:
        pb.rotation_mode = 'QUATERNION'
        bm = basis[pb.name]
        pb.rotation_quaternion = bm.to_quaternion()
        pb.keyframe_insert("rotation_quaternion", frame=frame)
        if pb.parent is None:
            pb.location = bm.translation
            pb.keyframe_insert("location", frame=frame)
    return P, off


def new_action(name, length):
    act = bpy.data.actions.new(name)
    act.use_fake_user = True
    ao.animation_data.action = act
    for pb in order:
        pb.rotation_mode = 'QUATERNION'
    return act


def finish(act, loop=True):
    for fc in act.fcurves if hasattr(act, "fcurves") else []:
        pass


CLIP_INFO = {}
ACTIONS = []


def hold_clip(name, spec, length=30):
    act = new_action(name, length)
    P, off = key_pose(spec, 1)
    key_pose(spec, length + 1)
    ACTIONS.append(act)
    h = P["Hips"].translation
    CLIP_INFO[name] = dict(hips=[h.x, h.y, h.z], length=length / FPS, kind="pose")


def cycle_clip(name, fn, length, step=2):
    act = new_action(name, length)
    for f in range(0, length + 1, step):
        ph = 2 * math.pi * f / length
        key_pose(fn(ph), f + 1)
    ACTIONS.append(act)
    CLIP_INFO[name] = dict(length=length / FPS, kind="cycle")


IDLE_ARMS = {
    "LeftUpperArm": (0, 0, 0), "RightUpperArm": (0, 0, 0),
}
def arms(l=None, r=None):
    d = {}
    if l:
        d.update({"Left" + k: v for k, v in l.items()})
    if r:
        d.update({"Right" + k: v for k, v in r.items()})
    return d

REST_ARM = dict(UpperArm=(0, 5, 0), LowerArm=(-8, 0, 0))
REST_ARM_R = dict(UpperArm=(0, -5, 0), LowerArm=(-8, 0, 0))


def idle_fn(ph):
    b = math.sin(ph)
    pose = arms(REST_ARM, REST_ARM_R)
    pose["Chest"] = (1.5 * b, 0, 0)
    pose["Head"] = (-1.0 * b, 0, 0)
    return dict(pose=pose, hips=(0, 0, 0.004 * b), plant=False)


def gait(A, K, B, bob, lean, elbow, sway_deg, lift):
    def fn(ph):
        pose = {}
        sL, sR = math.sin(ph), math.sin(ph + math.pi)
        kL, kR = K * max(0, math.cos(ph)), K * max(0, math.cos(ph + math.pi))
        spec = dict(pose=pose, tilt=lean, hipflex_L=A * sL, hipflex_R=A * sR, knee_L=kL, knee_R=kR, plant=False)
        spec["flat"] = True
        # arm swing opposite leg: left arm back when left leg forward (positive rx = back)
        pose["LeftUpperArm"] = (B * sL, 5, 0)
        pose["RightUpperArm"] = (B * sR, -5, 0)
        pose["LeftLowerArm"] = (-elbow - 0.25 * elbow * (-sL), 0, 0)
        pose["RightLowerArm"] = (-elbow - 0.25 * elbow * (-sR), 0, 0)
        pose["Spine"] = (0, 0, sway_deg * math.sin(ph))
        pose["Chest"] = (0, 0, sway_deg * math.sin(ph))
        pose["Head"] = (-lean * 0.8, 0, -2 * sway_deg * math.sin(ph))
        # ground-contact: hips height from deepest leg compression so a foot stays near floor
        spec["hips"] = (0, 0, -bob * (1 - abs(math.cos(ph))) * 0.0 + lift)
        return spec
    return fn


def planted_hips(spec):
    """Gait clips: compute hips z so the lowest foot touches rest height."""
    return spec


# ---- clips ----
cycle_clip("idle", idle_fn, 90, 3)

def gait_with_ground(A, K, B, bob, lean, elbow, sway):
    base = gait(A, K, B, bob, lean, elbow, sway, 0)
    def fn(ph):
        spec = base(ph)
        pose, _ = expand(spec)
        P, _ = build_pose(pose)
        def clearance(P):
            low = 9.0
            for side in ("Left", "Right"):
                low = min(low, P[side + "Foot"].translation.z - 0.045 * HEIGHT_SCALE, P[side + "Toes"].translation.z - 0.035 * HEIGHT_SCALE)
                tail = P[side + "Toes"] @ Vector(( 0, ao.pose.bones[side + "Toes"].bone.length, 0))
                low = min(low, tail.z - 0.025 * HEIGHT_SCALE)
            return low
        P0, _ = build_pose({})
        spec["hips"] = (0, 0, clearance(P0) - clearance(P) + 0.004)
        return spec
    return fn

cycle_clip("walk", gait_with_ground(26, 38, 22, 0.02, 2, 22, 5), 36, 2)
cycle_clip("run", gait_with_ground(46, 78, 50, 0.04, 12, 85, 7), 22, 1)
cycle_clip("turn", gait_with_ground(8, 12, 6, 0.01, 0, 15, 6), 36, 2)

R = {}
hold_clip("reach_mid", dict(tilt=4, pose=arms(REST_ARM, dict(UpperArm=(-68, -4, 0), LowerArm=(-22, 0, 0), Hand=(-5, 0, 0)))))
hold_clip("reach_high", dict(tilt=0, pose=arms(REST_ARM, dict(UpperArm=(-100, -4, 0), LowerArm=(-18, 0, 0), Hand=(-5, 0, 0)))))
hold_clip("pull_door", dict(tilt=-6, hips=(0, 0.03, 0), pose=arms(REST_ARM, dict(UpperArm=(-55, -4, 0), LowerArm=(-12, 0, 0)))))
hold_clip("reach_low", dict(tilt=32, hipflex=38, knee=58, pose=arms(
    dict(UpperArm=(-35, 8, 0), LowerArm=(-10, 0, 0)), dict(UpperArm=(-55, -4, 0), LowerArm=(-12, 0, 0)))))
hold_clip("sit", dict(tilt=0, hipflex=90, knee=92, pose=arms(
    dict(UpperArm=(-25, 4, 0), LowerArm=(-45, 0, 0)), dict(UpperArm=(-25, -4, 0), LowerArm=(-45, 0, 0)))))
hold_clip("bed_sit", dict(tilt=0, hipflex=86, knee=86, pose=arms(
    dict(UpperArm=(-22, 12, 0), LowerArm=(-40, 0, 0)), dict(UpperArm=(-22, -12, 0), LowerArm=(-40, 0, 0)))))
hold_clip("bed_lie", dict(tilt=0, plant=False, hips=(0, 0, 0), flat=False, pose=dict(Hips=(-90, 0, 0), Neck=(10, 0, 0), Head=(6, 0, 0), **arms(
    dict(UpperArm=(0, 8, 0), LowerArm=(-8, 0, 0)), dict(UpperArm=(0, -8, 0), LowerArm=(-8, 0, 0))))))
hold_clip("crouch_grip", dict(tilt=28, hipflex=70, knee=105, pose=arms(
    dict(UpperArm=(26, 34, 0), LowerArm=(-15, 0, 0)), dict(UpperArm=(-30, -10, 0), LowerArm=(-25, 0, 0)))))
hold_clip("crouch_hinge", dict(tilt=42, hipflex=38, knee=68, pose=arms(
    dict(UpperArm=(26, 34, 0), LowerArm=(-15, 0, 0)), dict(UpperArm=(-30, -10, 0), LowerArm=(-25, 0, 0)))))
hold_clip("crouch_deep", dict(tilt=35, hipflex=88, knee=128, pose=arms(
    dict(UpperArm=(-45, 14, 0), LowerArm=(-15, 0, 0)), dict(UpperArm=(-45, -14, 0), LowerArm=(-15, 0, 0)))))
hold_clip("carry_crate", dict(tilt=-4, hipflex=8, knee=14, pose=dict(Spine=(-2, 0, 0), **arms(
    dict(UpperArm=(-38, 6, 0), LowerArm=(-62, 0, 0)), dict(UpperArm=(-38, -6, 0), LowerArm=(-62, 0, 0))))))
hold_clip("carry_cup", dict(tilt=1, pose=arms(REST_ARM, dict(UpperArm=(-40, -24, 0), LowerArm=(-85, 0, 0), Hand=(-5, 0, 0)))))
hold_clip("reach_cup", dict(tilt=10, hipflex=10, knee=16, pose=arms(REST_ARM, dict(UpperArm=(-48, -4, 0), LowerArm=(-28, 0, 0)))))
hold_clip("reach_table", dict(tilt=47, hipflex=17, knee=29, pose=arms(dict(UpperArm=(12, 8, 0), LowerArm=(-8, 0, 0)), dict(UpperArm=(-50, -4, 0), LowerArm=(-20, 0, 0)))))
hold_clip("give_cup", dict(tilt=2, pose=arms(REST_ARM, dict(UpperArm=(-62, -8, 0), LowerArm=(-25, 0, 0)))))

# every action as NLA track so the glTF exporter writes each one
ao.animation_data.action = None
for act in ACTIONS:
    tr = ao.animation_data.nla_tracks.new()
    tr.name = act.name
    st = tr.strips.new(act.name, 1, act)
    st.name = act.name
# reset to rest pose
for pb in order:
    pb.rotation_quaternion = (1, 0, 0, 0)
    pb.location = (0, 0, 0)

json.dump(CLIP_INFO, open(OUT_INFO, "w"), indent=1)
bpy.ops.export_scene.gltf(filepath=OUT_GLB, export_format='GLB', export_animations=True,
                          export_animation_mode='NLA_TRACKS', export_apply=False, export_yup=True,
                          export_force_sampling=True, export_optimize_animation_size=False, export_image_format='WEBP', export_image_quality=88,
                          use_selection=False)
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath.replace(".blend", "_anim.blend"))
print("EXPORTED", OUT_GLB, len(ACTIONS), "clips")
