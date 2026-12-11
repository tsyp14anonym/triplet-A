extends Node3D
## Smart object: loads the GLB, exposes named slots, keeps a PropState and drives its moving parts from it.

const PropState := preload("res://lab/prop_state.gd")

const W := 0.75
const SEAT := 0.43
const TOP := 0.50
const TT := 0.75

var kind := "door"
var file := "door"
var state := PropState.new()
var parts := {}
var rest := {}
var slots := {}
var claims := {}                  # slot name -> Character
var light: OmniLight3D
var bulb_mat: StandardMaterial3D
var holder = null
var holder_eff := "hand_R"
var cup_yaw := 0.0
var grip_slot := "slot_cup_grip_R"
var follow_fn: Callable = Callable()
var flame_mat: StandardMaterial3D
var fire_t := 0.0
var soil_mat: StandardMaterial3D
var water_mat: StandardMaterial3D
var ripple_mats := []
var cast_from := Vector3.ZERO

func _ready() -> void:
	kind = kind.trim_suffix("_job")      # the city names the job props "fence_job", "sweep_job", "fishing_job"; their visuals are keyed by the bare kind
	var inst := (load("res://lab/props/%s.glb" % file) as PackedScene).instantiate() as Node3D
	add_child(inst)
	for n in inst.find_children("*", "Node3D", true, false):
		if n.name.begins_with("slot_"):
			slots[n.name] = n
		else:
			parts[n.name] = n
			rest[n.name] = n.transform
	match kind:
		"door":
			state.values = {"door_angle": 0.0, "handle_angle": 0.0, "latch": 0.0, "locked": false}
			_col("Door_Panel", [[Vector3(W / 2, 0, 1.0), Vector3(W, 0.045, 2.0)]])
			_col("Door_Frame", [[Vector3(-W / 2 - 0.045, 0, 1.02), Vector3(0.09, 0.14, 2.04)], [Vector3(W / 2 + 0.045, 0, 1.02), Vector3(0.09, 0.14, 2.04)], [Vector3(0, 0, 2.075), Vector3(W + 0.18, 0.14, 0.09)]])
		"chair":
			state.values = {"pulled": 0.0, "occupied": false}
			var legs := []
			for lp in [Vector2(-0.24, -0.22), Vector2(0.24, -0.22), Vector2(-0.24, 0.17), Vector2(0.24, 0.17)]:
				legs.append([Vector3(lp.x, lp.y, 0.19), Vector3(0.04, 0.04, 0.38)])
			_col("Chair_Frame", [[Vector3(0, -0.03, SEAT - 0.02), Vector3(0.58, 0.50, 0.04)], [Vector3(0, 0.25, SEAT + 0.22), Vector3(0.54, 0.16, 0.40)]] + legs)
		"bed":
			state.values = {"occupied": false, "cover": 0.0}
			_col("Bed_Frame", [[Vector3(0, 0, 0.18), Vector3(1.0, 1.6, 0.24)], [Vector3(0, 0, TOP - 0.1), Vector3(0.96, 1.96, 0.2)], [Vector3(0, 1.0, 0.55), Vector3(1.04, 0.06, 0.9)]])
			_col("Bed_Pillow", [[Vector3(0, 0.80, TOP + 0.02), Vector3(0.6, 0.26, 0.04)]])
		"drawer":
			state.values = {"extension": 0.0, "item_taken": false}
			_col("Drawer_Cabinet", [[Vector3(-0.41, 0.18, 0.415), Vector3(0.04, 0.36, 0.83)], [Vector3(0.41, 0.18, 0.415), Vector3(0.04, 0.36, 0.83)],
				[Vector3(0, 0.10, 0.35), Vector3(0.80, 0.20, 0.70)], [Vector3(0, 0.21, 0.84), Vector3(0.90, 0.36, 0.02)],
				[Vector3(0, 0.35, 0.415), Vector3(0.80, 0.03, 0.83)], [Vector3(0, 0.17, 0.70), Vector3(0.78, 0.30, 0.02)]])
			_col("Drawer_Box", [[Vector3(0, 0.02, 0.77), Vector3(0.78, 0.04, 0.11)], [Vector3(0, 0.17, 0.73), Vector3(0.74, 0.30, 0.02)], [Vector3(-0.37, 0.17, 0.78), Vector3(0.02, 0.30, 0.08)],
				[Vector3(0.37, 0.17, 0.78), Vector3(0.02, 0.30, 0.08)], [Vector3(0, 0.31, 0.78), Vector3(0.74, 0.02, 0.08)]])
		"cup_table":
			state.values = {"holder": "", "on_table": true}
			var legs2 := []
			for sx in [-1, 1]:
				for sy in [-1, 1]:
					legs2.append([Vector3(sx * 0.36, sy * 0.25, (TT - 0.04) / 2), Vector3(0.05, 0.05, TT - 0.04)])
			_col("Table", [[Vector3(0, 0, TT - 0.02), Vector3(0.8, 0.6, 0.04)]] + legs2)
		"switch_lamp":
			state.values = {"switch_on": false, "light_level": 0.0}
			_col("Wall_Panel", [[Vector3(0, 0.06, 1.2), Vector3(1.2, 0.1, 2.4)]])
			light = OmniLight3D.new()
			light.omni_range = 6.0
			light.light_energy = 0.0
			slots["slot_lamp_light"].add_child(light)
			var mi := parts["Lamp_Bulb"] as MeshInstance3D
			bulb_mat = StandardMaterial3D.new()
			bulb_mat.albedo_color = Color(1, 0.95, 0.7)
			bulb_mat.emission_enabled = true
			bulb_mat.emission = Color(1, 0.9, 0.6)
			bulb_mat.emission_energy_multiplier = 0.0
			mi.material_override = bulb_mat
		"lever":
			state.values = {"lever_angle": 0.0, "indicator": false}
			_col("Wall_Panel", [[Vector3(0, 0.06, 1.2), Vector3(1.2, 0.1, 2.4)]])
			bulb_mat = StandardMaterial3D.new()
			bulb_mat.albedo_color = Color(0.4, 1.0, 0.4)
			bulb_mat.emission_enabled = true
			bulb_mat.emission = Color(0.3, 1.0, 0.3)
			bulb_mat.emission_energy_multiplier = 0.0
			(parts["Indicator"] as MeshInstance3D).material_override = bulb_mat
		"bucket":
			state.values = {"carried": false}
			_col("Pallet_A", [[Vector3(0, 0, 0.225), Vector3(0.5, 0.12, 0.45)]])
			_col("Pallet_B", [[Vector3(0, 0, 0.225), Vector3(0.5, 0.12, 0.45)]])
		"pitcher":
			state.values = {"glass_level": 0.0, "holder": ""}
			var lg := []
			for sx in [-1, 1]:
				for sy in [-1, 1]:
					lg.append([Vector3(sx * 0.36, sy * 0.25, (TT - 0.04) / 2), Vector3(0.05, 0.05, TT - 0.04)])
			_col("Table", [[Vector3(0, 0, TT - 0.02), Vector3(0.8, 0.6, 0.04)]] + lg)
		"shelf":
			state.values = {"pulled": 0.0}
			var sb := [[Vector3(-0.45, 0.15, 0.9), Vector3(0.03, 0.3, 1.8)], [Vector3(0.45, 0.15, 0.9), Vector3(0.03, 0.3, 1.8)], [Vector3(0, 0.29, 0.9), Vector3(0.9, 0.02, 1.8)]]
			for zz in [0.02, 0.5, 0.95, 1.4, 1.78]:
				sb.append([Vector3(0, 0.15, zz), Vector3(0.9, 0.3, 0.03)])
			_col("Shelf_Unit", sb)
		"bench":
			state.values = {"occupant_L": "", "occupant_R": ""}
			_col("Bench_Frame", [[Vector3(0, 0, 0.39), Vector3(1.7, 0.44, 0.04)], [Vector3(0, 0.27, 0.74), Vector3(1.7, 0.04, 0.34)],
				[Vector3(-0.78, 0, 0.2), Vector3(0.05, 0.44, 0.4)], [Vector3(0.78, 0, 0.2), Vector3(0.05, 0.44, 0.4)]])
		"picnic":
			state.values = {"holder": "", "on_table": true}
			_col("Table", [[Vector3(0, 0, 0.725), Vector3(1.24, 2.84, 0.04)], [Vector3(-0.97, 0, 0.33), Vector3(0.3, 3.0, 0.04)], [Vector3(0.97, 0, 0.33), Vector3(0.3, 3.0, 0.04)],
				[Vector3(0, -1.0, 0.2), Vector3(1.9, 0.08, 0.4)], [Vector3(0, 1.0, 0.2), Vector3(1.9, 0.08, 0.4)]])
		"bin":
			state.values = {"lid_t": 0.0, "item_in": false}
			# round can approximated by a cross plus a clipped square (an octagon), so the box corners do not poke out past the real surface
			_col("Bin_Body", [[Vector3(0, 0, 0.453), Vector3(0.58, 0.40, 0.906)], [Vector3(0, 0, 0.453), Vector3(0.40, 0.58, 0.906)], [Vector3(0, 0, 0.453), Vector3(0.46, 0.46, 0.906)]])
			(parts["Bin_Item"] as Node3D).visible = false
		"lamp_post":
			state.values = {"switch_on": false, "light_level": 0.0}
			_col("Lamp_Post", [[Vector3(0, 0, 1.9), Vector3(0.24, 0.24, 3.8)]])
			light = OmniLight3D.new()
			light.omni_range = 9.0
			light.light_energy = 0.0
			light.light_color = Color(1.0, 0.86, 0.6)
			slots["slot_lamp_light"].add_child(light)
			var lp := parts["Lamp_Post"] as MeshInstance3D
			bulb_mat = StandardMaterial3D.new()
			bulb_mat.albedo_color = Color(1, 0.95, 0.7)
			bulb_mat.emission_enabled = true
			bulb_mat.emission = Color(1, 0.85, 0.55)
			bulb_mat.emission_energy_multiplier = 0.0
			for si in lp.mesh.get_surface_count():
				var mn := lp.mesh.surface_get_material(si).resource_name if lp.mesh.surface_get_material(si) else ""
				if mn.contains("bulb"):
					lp.set_surface_override_material(si, bulb_mat)
		"fire_pit":
			state.values = {"logs": 2, "fire": 0.0}
			_col("Pit", [[Vector3(0, 0, 0.21), Vector3(0.64, 0.64, 0.42)]])
			light = OmniLight3D.new()
			light.omni_range = 7.0
			light.light_energy = 0.0
			light.light_color = Color(1.0, 0.55, 0.2)
			slots["slot_fire_light"].add_child(light)
			flame_mat = StandardMaterial3D.new()
			flame_mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
			flame_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
			flame_mat.albedo_color = Color(1.0, 0.55, 0.12, 0.85)
			(parts["Fire_Flame"] as MeshInstance3D).material_override = flame_mat
			(parts["Fire_Flame"] as Node3D).visible = false
		"garden":
			state.values = {"holder": "", "plant": 0.0, "wet": 0.0}
			var gl := []
			for sx in [-1, 1]:
				for sy in [-1, 1]:
					gl.append([Vector3(sx * 0.35, sy * 0.2, (TT - 0.05) / 2), Vector3(0.06, 0.06, TT - 0.05)])
			_col("Bench", [[Vector3(0, 0, TT - 0.025), Vector3(0.8, 0.5, 0.05)]] + gl)
			_col("Planter", [[Vector3(-0.9, 0, 0.21), Vector3(0.91, 0.41, 0.42)]])
			soil_mat = StandardMaterial3D.new()
			soil_mat.albedo_color = Color(0.3, 0.2, 0.12)
			(parts["Soil"] as MeshInstance3D).material_override = soil_mat
		"ball":
			state.values = {"holder": "", "scored": false}
			_col("Pedestal", [[Vector3(0, 0, 0.375), Vector3(0.5, 0.5, 0.75)]])
			_col("Hoop", [[Vector3(0, 0.35, 1.3), Vector3(0.12, 0.12, 2.95)], [Vector3(0, 0.25, 2.67), Vector3(0.9, 0.05, 0.6)]])
		"tap":
			state.values = {"tap_angle": 0.0, "flow": 0.0}
			_col("Wall_Panel", [[Vector3(0, 0.06, 0.95), Vector3(1.4, 0.1, 1.9)]])
			water_mat = StandardMaterial3D.new()
			water_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
			water_mat.albedo_color = Color(0.55, 0.75, 1.0, 0.6)
			water_mat.roughness = 0.1
			(parts["Tap_Water"] as MeshInstance3D).material_override = water_mat
			(parts["Tap_Puddle"] as MeshInstance3D).material_override = water_mat
		"flagpole":
			state.values = {"handle": 0.0, "flag": 0.0}
			_col("Pole", [[Vector3(0, 0, 2.1), Vector3(0.09, 0.09, 4.2)], [Vector3(0, 0, 0.08), Vector3(0.28, 0.28, 0.16)]])
		"meadow":
			state.values = {"picked": false, "in_jar": false}
			_col("Stump", [[Vector3(0.95, -0.45, 0.22), Vector3(0.36, 0.36, 0.44)]])
		"pond":
			state.values = {"holder": "", "thrown": false, "ripple": 0.0}
			_col("Rock", [[Vector3(0.25, -1.70, 0.11), Vector3(0.58, 0.44, 0.22)], [Vector3(0.25, -1.70, 0.29), Vector3(0.34, 0.28, 0.14)]])
			water_mat = StandardMaterial3D.new()
			water_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
			water_mat.albedo_color = Color(0.3, 0.55, 0.8, 0.6)
			water_mat.roughness = 0.1
			(parts["Pond_Water"] as MeshInstance3D).material_override = water_mat
			for k in 3:
				var rm := StandardMaterial3D.new()
				rm.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
				rm.albedo_color = Color(0.85, 0.93, 1.0, 0.0)
				rm.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
				ripple_mats.append(rm)
				(parts["Ripple_%d" % (k + 1)] as MeshInstance3D).material_override = rm
		"birdfeed":
			state.values = {"scattered": 0.0, "hop": 0.0}
			_col("Feeder_Post", [[Vector3(0, 0, 0.55), Vector3(0.1, 0.1, 1.1)], [Vector3(0, 0, 1.115), Vector3(0.26, 0.26, 0.03)]])
		"lumber":
			state.values = {"split": 0.0, "shake": 0.0, "strikes": 0}
			_col("Chopping_Block", [[Vector3(0, 0, 0.25), Vector3(0.5, 0.3, 0.5)], [Vector3(0, 0, 0.25), Vector3(0.3, 0.5, 0.5)]])
			_col("Log_Pile", [[Vector3(1.35, 0.04, 0.2), Vector3(0.8, 0.34, 0.4)]])
			_col("Rest_Stump", [[Vector3(0, 0, 0.4), Vector3(0.42, 0.26, 0.8)], [Vector3(0, 0, 0.4), Vector3(0.26, 0.42, 0.8)]])
		"fence":
			state.values = {"paint0": 0.0, "paint1": 0.0, "paint2": 0.0, "paint3": 0.0, "paint4": 0.0}
			_col("Fence", [[Vector3(0, -0.05, 0.275), Vector3(0.98, 0.30, 0.55)], [Vector3(0, 0.0, 0.92), Vector3(0.92, 0.06, 0.74)]])
			_col("Paint_Tin", [[Vector3(0.40, -0.13, 0.67), Vector3(0.17, 0.17, 0.25)]])
		"sweep":
			state.values = {"swept": 0.0}
			_col("Wall", [[Vector3(-1.2, 0.1, 0.45), Vector3(0.25, 1.2, 0.9)]])
		"fishing":
			state.values = {"cast": 0.0, "bite": 0.0, "reel": 0.0, "lift": 0.0, "drop": 0.0, "caught": false}
			_col("Rod_Rest", [[Vector3(0, 0, 0.42), Vector3(0.2, 0.05, 0.84)]])
			_col("Bucket", [[Vector3(0.75, 0.0, 0.17), Vector3(0.6, 0.6, 0.34)]])
			_col("Tackle_Box", [[Vector3(1.4, -0.15, 0.125), Vector3(0.5, 0.4, 0.25)]])
		"site":
			state.values = {}
			for mi in inst.find_children("*", "MeshInstance3D", true, false):
				var mesh := (mi as MeshInstance3D).mesh
				for si in mesh.get_surface_count():
					var mat := mesh.surface_get_material(si)
					if mat is BaseMaterial3D and mat.resource_name == "modular_chainlink_fence_wire":
						var bm := mat as BaseMaterial3D
						bm.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA_SCISSOR
						bm.alpha_scissor_threshold = 0.35
						bm.cull_mode = BaseMaterial3D.CULL_DISABLED
						bm.albedo_color = Color(0.72, 0.74, 0.76)
		"carpentry":
			state.values = {"nail0": 0.0, "nail1": 0.0, "nail2": 0.0, "cut": 0.0}
			_col("Sawhorses", [[Vector3(-1.55, 0, 0.37), Vector3(0.62, 0.26, 0.72)], [Vector3(-0.1, 0, 0.37), Vector3(0.62, 0.26, 0.72)], [Vector3(1.35, 0, 0.37), Vector3(0.62, 0.26, 0.72)]])
			_col("Plank_Nail", [[Vector3(-1.2, 0, 0.02), Vector3(1.1, 0.14, 0.04)]])
			_col("Plank_Saw", [[Vector3(0.85, 0, 0.02), Vector3(0.6, 0.14, 0.04)]])
		"bell":
			state.values = {"pull": 0.0, "swing": 0.0, "rings": 0}
			_col("Bell_Frame", [[Vector3(-0.45, 0, 1.2), Vector3(0.09, 0.09, 2.4)], [Vector3(0.45, 0, 1.2), Vector3(0.09, 0.09, 2.4)], [Vector3(0, 0, 2.36), Vector3(1.0, 0.09, 0.09)],
				[Vector3(-0.45, 0, 0.04), Vector3(0.2, 0.2, 0.08)], [Vector3(0.45, 0, 0.04), Vector3(0.2, 0.2, 0.08)]])
		"orchard":
			state.values = {"picked": false, "in_basket": false}
			_col("Tree", [[Vector3(0, 0, 1.1), Vector3(0.26, 0.26, 2.2)], [Vector3(0, -0.45, 1.98), Vector3(0.08, 0.95, 0.08)]])
			_col("Basket_Stand", [[Vector3(1.5, -0.55, 0.70), Vector3(0.5, 0.5, 0.04)], [Vector3(1.29, -0.76, 0.35), Vector3(0.04, 0.04, 0.70)], [Vector3(1.71, -0.76, 0.35), Vector3(0.04, 0.04, 0.70)], [Vector3(1.29, -0.34, 0.35), Vector3(0.04, 0.04, 0.70)], [Vector3(1.71, -0.34, 0.35), Vector3(0.04, 0.04, 0.70)]])
			_col("Basket", [[Vector3(0, 0, 0.07), Vector3(0.34, 0.34, 0.14)]])
		"crate":
			state.values = {"carried": false}
			_col("Crate", [[Vector3(0, 0, 0.095), Vector3(0.46, 0.23, 0.19)]])
			_col("Pallet_A", [[Vector3(0, 0, 0.35), Vector3(0.38, 0.24, 0.70)]])
			_col("Pallet_B", [[Vector3(0, 0, 0.35), Vector3(0.38, 0.24, 0.70)]])
	apply()

## boxes given in Blender axes: [centre, size]; converted to Godot (x, z, -y).
func _col(part: String, boxes: Array) -> void:
	var host: Node3D = parts[part]
	var body := StaticBody3D.new()
	body.name = "col_" + part
	host.add_child(body)
	for b in boxes:
		var c := CollisionShape3D.new()
		var sh := BoxShape3D.new()
		var bc: Vector3 = b[0]
		var bs: Vector3 = b[1]
		sh.size = Vector3(bs.x, bs.z, bs.y)
		c.shape = sh
		c.position = Vector3(bc.x, bc.z, -bc.y)
		body.add_child(c)

func s(n: String) -> Node3D:
	return slots["slot_" + n]

# ------------------------------------------------------------ reservation
func try_claim(names: Array, who) -> bool:
	for n in names:
		if claims.has(n) and claims[n] != who:
			return false
	for n in names:
		claims[n] = who
	return true

func release_claim(who) -> void:
	for n in claims.keys():
		if claims[n] == who:
			claims.erase(n)

# ------------------------------------------------------------ visuals follow state
func _process(_d: float) -> void:
	apply()

func _local_rot(n: String, axis: Vector3, ang: float) -> void:
	var r: Transform3D = rest[n]
	parts[n].transform = Transform3D(r.basis * Basis(axis, ang), r.origin)

func apply() -> void:
	var v := state.values
	match kind:
		"door":
			_local_rot("Door_Panel", Vector3.UP, -deg_to_rad(v["door_angle"]))
			_local_rot("Door_Handle", Vector3.BACK, -deg_to_rad(v["handle_angle"]))
			var r: Transform3D = rest["Door_Latch"]
			parts["Door_Latch"].transform = Transform3D(r.basis, r.origin + r.basis * Vector3(-v["latch"], 0, 0))
		"chair":
			var r: Transform3D = rest["Chair_Frame"]
			parts["Chair_Frame"].transform = Transform3D(r.basis, r.origin + Vector3(0, 0, -0.2 * (1.0 - v["pulled"])))
		"bed":
			var r: Transform3D = rest["Bed_Cover"]
			var c: float = v["cover"]
			parts["Bed_Cover"].transform = Transform3D(r.basis.scaled(Vector3(1, 1 + 1.5 * c, 1.0 - 0.7 * c)), r.origin + Vector3(0, -0.03 * c, 0.9 * c * 0.8))
		"drawer":
			var r: Transform3D = rest["Drawer_Box"]
			parts["Drawer_Box"].transform = Transform3D(r.basis, r.origin + Vector3(0, 0, v["extension"]))
			parts["Drawer_Item"].visible = not v["item_taken"]
		"switch_lamp":
			_local_rot("Switch_Toggle", Vector3.RIGHT, deg_to_rad(18) if v["switch_on"] else -deg_to_rad(18))
			var lv: float = v["light_level"]
			light.light_energy = 1.0 * lv
			bulb_mat.emission_energy_multiplier = 2.0 * lv
		"lever":
			_local_rot("Lever_Arm", Vector3.RIGHT, deg_to_rad(v["lever_angle"]))
			bulb_mat.emission_energy_multiplier = 3.0 if v["indicator"] else 0.0
		"pitcher":
			var w := parts["Glass_Water"] as Node3D
			var r2: Transform3D = rest["Glass_Water"]
			var lv: float = maxf(v["glass_level"], 0.001)
			w.transform = Transform3D(r2.basis.scaled(Vector3(1, lv, 1)), r2.origin)
		"garden":
			var pg: float = v["plant"]
			var rp: Transform3D = rest["Plant"]
			parts["Plant"].transform = Transform3D(rp.basis.scaled(Vector3(1, 0.7 + 0.45 * pg, 1) * (0.85 + 0.2 * pg)), rp.origin)
			soil_mat.albedo_color = Color(0.3, 0.2, 0.12).lerp(Color(0.14, 0.09, 0.06), v["wet"])
		"tap":
			_local_rot("Tap_Handle", Vector3.RIGHT, deg_to_rad(v["tap_angle"]))
			var fl: float = v["flow"]
			var wt := parts["Tap_Water"] as Node3D
			var rwt: Transform3D = rest["Tap_Water"]
			wt.visible = fl > 0.02
			wt.transform = Transform3D(rwt.basis.scaled(Vector3(1.0 + 0.1 * sin(Time.get_ticks_msec() * 0.03), fl, 1.0)), rwt.origin)
			var pd := parts["Tap_Puddle"] as Node3D
			var rpd: Transform3D = rest["Tap_Puddle"]
			pd.visible = fl > 0.02
			pd.transform = Transform3D(rpd.basis.scaled(Vector3(fl, 1, fl)), rpd.origin)
		"flagpole":
			var rh: Transform3D = rest["Rope_Handle"]
			parts["Rope_Handle"].transform = Transform3D(rh.basis, rh.origin + Vector3(0, -0.32 * v["handle"], 0))
			var rf: Transform3D = rest["Flag"]
			parts["Flag"].transform = Transform3D(rf.basis, rf.origin + Vector3(0, 2.6 * v["flag"], 0))
		"bell":
			_local_rot("Bell", Vector3.RIGHT, deg_to_rad(v["swing"]))
			var rk: Transform3D = rest["Bell_Knob"]
			parts["Bell_Knob"].transform = Transform3D(rk.basis, rk.origin + Vector3(0, -0.25 * v["pull"], 0))
		"pond":
			var rp: float = v["ripple"]
			for k in 3:
				var nm := "Ripple_%d" % (k + 1)
				var ph := clampf(rp * 1.7 - 0.22 * k, 0.0, 1.0)
				var rr: Transform3D = rest[nm]
				var sc := 0.06 + 0.55 * ph
				(parts[nm] as Node3D).visible = ph > 0.001 and ph < 0.999
				parts[nm].transform = Transform3D(rr.basis.scaled(Vector3(sc, 1, sc)), rr.origin)
				(ripple_mats[k] as StandardMaterial3D).albedo_color = Color(0.85, 0.93, 1.0, 0.6 * (1.0 - ph))
			(parts["Pebble"] as Node3D).visible = not v["thrown"]
		"birdfeed":
			var sd: float = v["scattered"]
			var rs: Transform3D = rest["Seeds"]
			(parts["Seeds"] as Node3D).visible = sd > 0.01
			parts["Seeds"].transform = Transform3D(rs.basis.scaled(Vector3(maxf(sd, 0.01), 1, maxf(sd, 0.01))), rs.origin)
			var hp: float = v["hop"]
			var tnow := Time.get_ticks_msec() * 0.001
			var names := ["Bird_A", "Bird_B", "Bird_C"]
			var spots := ["slot_bird_spot_A", "slot_bird_spot_B", "slot_bird_spot_C"]
			for i in 3:
				var rb: Transform3D = rest[names[i]]
				var spot: Vector3 = (slots[spots[i]] as Node3D).position
				var from := rb.origin
				var to := Vector3(spot.x, from.y, spot.z)
				var h := clampf((hp - 0.12 * i) / 0.76, 0.0, 1.0)
				var dv := to - from
				var yaw_b := atan2(dv.x, dv.z)
				var pos := from.lerp(to, smoothstep(0.0, 1.0, h))
				if h > 0.0 and h < 1.0:
					pos.y += 0.06 * absf(sin(h * 4.0 * PI))
				var pitch := 0.0
				if h >= 1.0:
					pitch = deg_to_rad(38.0) * maxf(0.0, sin(tnow * 7.0 + i * 2.1)) * (0.55 + 0.45 * sin(tnow * 1.3 + i))
				parts[names[i]].transform = Transform3D(Basis(Vector3.UP, yaw_b) * Basis(Vector3.RIGHT, pitch), pos)
		"lumber":
			var sp: float = v["split"]
			var sh: float = v["shake"]
			var tms := Time.get_ticks_msec() * 0.001
			var rl: Transform3D = rest["Log"]
			(parts["Log"] as Node3D).visible = sp < 0.001
			parts["Log"].transform = Transform3D(rl.basis * Basis(Vector3.BACK, 0.05 * sh * sin(tms * 70.0)), rl.origin + Vector3(0.01 * sh * sin(tms * 90.0), 0, 0))
			var kk := smoothstep(0.0, 1.0, sp)
			for hn in [["Log_Half_A", 1.0], ["Log_Half_B", -1.0]]:
				var rh: Transform3D = rest[hn[0]]
				var sg: float = hn[1]
				(parts[hn[0]] as Node3D).visible = sp > 0.001
				parts[hn[0]].transform = Transform3D(rh.basis * Basis(Vector3.BACK, -sg * deg_to_rad(80.0) * kk), rh.origin + Vector3(sg * 0.34 * kk, -0.33 * kk * kk, 0))
		"fence":
			for i in 5:
				var nm := "Paint_%d" % i
				var sc: float = v["paint%d" % i]
				var rr: Transform3D = rest[nm]
				(parts[nm] as Node3D).visible = false
				if has_meta("real_boards") and (get_meta("real_boards") as Array)[i] != null:
					# the brush colours the real board of the fence
					var real := (get_meta("real_boards") as Array)[i] as MeshInstance3D
					var coat := real.material_override as StandardMaterial3D
					if coat != null:
						if not real.has_meta("raw_colour"):
							real.set_meta("raw_colour", coat.albedo_color)
						coat.albedo_color = (real.get_meta("raw_colour") as Color).lerp(Color(0.82, 0.58, 0.26), clampf(sc, 0.0, 1.0))
		"sweep":
			var sw: float = v["swept"]
			var rl2: Transform3D = rest["Leaves"]
			var sx := 1.0 - 0.8 * sw
			(parts["Leaves"] as Node3D).visible = sw < 0.99
			parts["Leaves"].transform = Transform3D(rl2.basis.scaled(Vector3(sx, 1, sx)), rl2.origin + Vector3(0, 0, -0.55 * sw))
			var rp2: Transform3D = rest["Pile"]
			var pk := 0.12 + 0.88 * sw
			(parts["Pile"] as Node3D).visible = sw > 0.02
			parts["Pile"].transform = Transform3D(rp2.basis.scaled(Vector3(pk, pk, pk)), rp2.origin)
		"fishing":
			var tip: Vector3 = (slots["slot_fish_tip"] as Node3D).global_position
			var water: Vector3 = (slots["slot_fish_water"] as Node3D).global_position
			var bank: Vector3 = (slots["slot_fish_bank"] as Node3D).global_position
			var buck: Vector3 = (slots["slot_fish_bucket"] as Node3D).global_position
			var cst: float = v["cast"]
			var bte: float = v["bite"]
			var rl: float = v["reel"]
			var lf: float = v["lift"]
			var dr: float = v["drop"]
			var tn := Time.get_ticks_msec() * 0.001
			if cst <= 0.0:
				cast_from = tip + Vector3(0, -0.35, 0)
			var fpos: Vector3
			if cst < 1.0:
				fpos = cast_from.lerp(water, smoothstep(0.0, 1.0, cst)) + Vector3(0, 1.3 * sin(cst * PI), 0)
			else:
				fpos = water.lerp(bank + Vector3(0, 0, -0.1), smoothstep(0.0, 1.0, rl))
				fpos.y = water.y + 0.008 * sin(tn * 3.0)
				if bte > 0.0 and bte < 1.0:
					fpos.y -= 0.05 * absf(sin(bte * TAU * 2.0))
			var hang := tip + Vector3(0, -0.5, 0)
			var fish_pos := (fpos + Vector3(0, -0.06, 0)).lerp(hang, smoothstep(0.0, 1.0, lf)).lerp(buck + Vector3(0, -0.06, 0), smoothstep(0.0, 1.0, dr))
			var line_end := fpos if lf <= 0.0 else fish_pos + Vector3(0, 0.1, 0)
			if dr >= 1.0:
				line_end = tip + Vector3(0, -0.3, 0)
			(parts["Float"] as Node3D).global_position = fpos
			(parts["Float"] as Node3D).visible = lf <= 0.0
			var fnode := parts["Fish"] as Node3D
			fnode.visible = bte >= 1.0
			fnode.global_position = fish_pos
			fnode.rotation = Vector3(0, 0, 0) if lf < 0.5 else Vector3(deg_to_rad(70.0 * (1.0 - dr)), 0, 0)
			var dirv := line_end - tip
			var ln := maxf(dirv.length(), 0.01)
			var yv := dirv / ln
			var xv := yv.cross(Vector3.FORWARD)
			if xv.length() < 0.01:
				xv = yv.cross(Vector3.RIGHT)
			xv = xv.normalized()
			var zv := xv.cross(yv).normalized()
			(parts["Line"] as Node3D).global_transform = Transform3D(Basis(xv, yv * ln, zv), tip)
		"carpentry":
			for i in 3:
				var nn := "Nail_%d" % i
				var rn: Transform3D = rest[nn]
				parts[nn].transform = Transform3D(rn.basis, rn.origin + Vector3(0, -0.047 * float(v["nail%d" % i]), 0))
			var ck: float = v["cut"]
			var ro: Transform3D = rest["Offcut"]
			var fall := smoothstep(0.85, 1.0, ck)
			parts["Offcut"].transform = Transform3D(ro.basis * Basis(Vector3.BACK, deg_to_rad(75.0) * fall), ro.origin + Vector3(-0.05 * fall, -0.62 * fall * fall, 0))
		"bin":
			if holder == null:
				var lt: float = v["lid_t"]
				var rl: Transform3D = rest["Bin_Lid"]
				parts["Bin_Lid"].transform = rl.interpolate_with(Transform3D(Basis.IDENTITY, (slots["slot_bin_lid_on"] as Node3D).position), lt)
		"lamp_post":
			var lv2: float = v["light_level"]
			light.light_energy = 6.0 * lv2
			bulb_mat.emission_energy_multiplier = 10.0 * lv2
		"fire_pit":
			var f: float = v["fire"]
			fire_t += get_process_delta_time()
			var fl := parts["Fire_Flame"] as Node3D
			fl.visible = f > 0.01
			var flick := 1.0 + 0.12 * sin(fire_t * 13.0) + 0.08 * sin(fire_t * 23.0 + 1.0)
			fl.scale = Vector3(f * (1.0 + 0.1 * sin(fire_t * 9.0)), f * (1.0 + 0.1 * cos(fire_t * 7.0)), f * flick)
			light.light_energy = 3.5 * f * flick
		_:
			pass

## held objects follow the holder's palm (grip slot -> palm) and stay upright
func follow(ch) -> void:
	if follow_fn.is_valid():
		follow_fn.call(ch)
		return
	if kind == "cup_table" or kind == "picnic":
		var cup: Node3D = parts["Cup"]
		cup.global_basis = Basis(Vector3.UP, cup_yaw)
		cup.global_position += ch.tip(holder_eff) - (slots[grip_slot] as Node3D).global_position
