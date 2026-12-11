extends Node3D
## The world the lab interactions run in, inside the city: the registry of the lab's smart objects (props with named slots)
## standing at the work sites. The Interactions library only asks this object for `props`, the phase `hook`, the lane of the
## site a character is working at and the frame loop, so it runs here exactly as it ran in the showcase.

const Prop := preload("res://lab/prop.gd")

## How far in front of a prop (towards +Z) the walking lane of its site runs.
const LANE_DEPTH := 5.2

var props := {}                     # key -> Prop
var hook: Callable = Callable()
var current := ""
var alex = null                     # the showcase's two lead characters: the city has none
var sam = null
var crew := {}
var solids: Array = []                # fixed solid things of the sites (fences, frames): oriented boxes the physics guard keeps people out of
var _sites := {}                    # id -> origin (Vector3, y = 0 on the site's pad)
var _yaws := {}                     # id -> the way the site faces


func _ready() -> void:
	name = "LabWorld"


## Where a site's props stand and its lane runs.
func add_site(id: String, origin: Vector3, yaw: float = 0.0) -> void:
	_sites[id] = origin
	_yaws[id] = yaw


## The site nearest to a point: {origin, yaw}.
func site_frame(point: Vector3) -> Dictionary:
	var best := INF
	var frame := {"origin": point - Vector3(0.0, 0.0, LANE_DEPTH), "yaw": 0.0}
	for id in _sites:
		var origin: Vector3 = _sites[id]
		var distance := Vector2(point.x - origin.x, point.z - origin.z).length()
		if distance < best:
			best = distance
			frame = {"origin": origin, "yaw": float(_yaws[id])}
	return frame


func add_solid(solid: Dictionary) -> void:
	solids.append(solid)


func lane_z_for(point: Vector3) -> float:
	## The lane of the site nearest to a point (the lane is a line of constant z in front of the site's props).
	var best := INF
	var lane := point.z + LANE_DEPTH
	for id in _sites:
		var origin: Vector3 = _sites[id]
		var distance := Vector2(point.x - origin.x, point.z - origin.z).length()
		if distance < best:
			best = distance
			lane = origin.z + LANE_DEPTH
	return lane


func add_prop(key: String, kind: String, file: String, at: Vector3, yaw: float = 0.0) -> Prop:
	var prop := Prop.new()
	prop.kind = kind
	prop.file = file
	prop.name = key
	prop.position = at
	prop.rotation.y = yaw
	add_child(prop)
	props[key] = prop
	_tone_down_white.call_deferred(prop)
	_adapt_to_city.call_deferred(prop, at)
	return prop


## The lab's plain white stand-ins (plinths, walls) are overexposed in the city's sun: they take a concrete colour.
func _tone_down_white(prop: Node) -> void:
	for node in prop.find_children("*", "MeshInstance3D", true, false):
		var mesh := node as MeshInstance3D
		if mesh.mesh == null:
			continue
		for surface in mesh.mesh.get_surface_count():
			var material := mesh.get_active_material(surface) as StandardMaterial3D
			if material != null and material.albedo_texture == null and material.albedo_color.get_luminance() > 0.5 and not material.emission_enabled:
				var toned := material.duplicate() as StandardMaterial3D
				toned.albedo_color = Color(0.46, 0.42, 0.36)      # weathered, not the lab's plain white (glaring in the city's sun)
				mesh.set_surface_override_material(surface, toned)
	# the chopping yard's wood chips are a flat pink-tan disc in the lab: here they are dark chips on the earth
	var chips := prop.find_child("Wood_Chips", true, false) as MeshInstance3D
	if chips != null:
		var dark := StandardMaterial3D.new()
		dark.albedo_color = Color(0.3, 0.21, 0.13)
		dark.roughness = 1.0
		chips.material_override = dark


## A fresh copy of a prop that has been used (the log is whole again, the paint tin full): the old one is replaced where it stands.
func renew_prop(key: String) -> Prop:
	var old: Prop = props[key]
	var kind := old.kind
	var file := old.file
	var at := old.position
	var yaw := old.rotation.y
	props.erase(key)
	old.queue_free()
	return add_prop(key, kind, file, at, yaw)


func all_chars() -> Array:
	return []


## Scenery the lab brought along that the city already has or does not want: the fishing prop's own lake and bank (the real lake is
## there), the sweeping prop's paving and wall (the real pavement is there). They are hidden, not removed, so the prop's slots
## stay where its motion code expects them. The fishing line then lands on the real water, wherever its surface lies below.
const FOREIGN_PARTS := {"fishing_job": ["Lake", "Bank"], "sweep_job": ["Paving", "Wall"], "fence_job": ["Fence"]}
const WATER_LEVEL := -2.19


func _adapt_to_city(prop: Node, at: Vector3) -> void:
	if not is_instance_valid(prop):
		return
	for part_name in FOREIGN_PARTS.get(str((prop as Prop).file), []):
		for part in prop.find_children(str(part_name), "Node3D", true, false):
			(part as Node3D).visible = false
	if str((prop as Prop).file) == "fence_job":
		# the lab's loose pickets stay hidden: the painter paints the real boards of the fence in front of him
		var origin_xz := Vector2(at.x, at.z)
		var boards: Array = []
		for node in prop.get_tree().get_nodes_in_group("paint_board"):
			var site_origin: Vector3 = node.get_meta("site_origin")
			if Vector2(site_origin.x, site_origin.z).distance_to(origin_xz) < 1.5:
				boards.append(node)
		var chosen: Array = []
		for picket_name in ["Paint_0", "Paint_1", "Paint_2", "Paint_3", "Paint_4"]:
			var picket := prop.find_child(picket_name, true, false) as Node3D
			var pick: Node3D = null
			var best := INF
			if picket != null:
				(picket as MeshInstance3D).mesh = null      # nothing of the lab's own is drawn: the real board takes the paint
				for board in boards:
					var side: Vector3 = (board as Node3D).global_basis.x
					var gap := absf(side.dot((board as Node3D).global_position - picket.global_position))
					if gap < best:
						best = gap
						pick = board
			chosen.append(pick)
		prop.set_meta("real_boards", chosen)
	if str((prop as Prop).file) == "fishing_job":
		# the prop's water, bobber and fish sit at the bank height; lower them to the real water surface
		var drop := WATER_LEVEL - at.y
		for node_name in ["slot_fish_water", "slot_fish_gaze", "Float", "Fish"]:
			var node := prop.find_child(node_name, true, false) as Node3D
			if node != null:
				node.position.y += drop
