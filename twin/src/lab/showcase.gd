extends Node3D
## Empty showcase world: floor, light, two humanoids and eight props placed in a line.

const Character := preload("res://lab/character.gd")
const Prop := preload("res://lab/prop.gd")

const STATIONS := {"door": -24.0, "chair": -18.0, "bed": -12.0, "drawer": -6.0, "cup": 0.0, "switch": 6.0, "crate": 12.0, "handover": 18.0, "lever": 24.0, "bucket": 30.0, "pitcher": 36.0, "shelf": 42.0,
	"bench": 48.0, "picnic": 54.0, "bin": 60.0, "lamp": 66.0, "fire": 72.0, "water": 78.0, "tap": 84.0, "ball": 90.0, "flag": 96.0, "orchard": 102.0, "bell": 110.0, "meadow": 118.0, "pond": 126.0, "birds": 134.0, "lumber": 144.0, "fence": 152.0, "sweep": 160.0, "fishing": 172.0, "site": 210.0, "site_crate": 199.0, "site_bucket": 203.0, "site_cup": 218.0, "site_lever": 222.0, "site_bin": 226.0, "carpentry": 210.3}
const LANE_Z := 5.2
const CLIPS := ["idle", "reach_mid", "reach_cup", "reach_table", "crouch_grip", "crouch_deep", "crouch_hinge", "give_cup", "pull_door", "reach_high", "reach_low"]
func lane_z_for(_p: Vector3) -> float:
	return LANE_Z

var crew := {}          # name -> Character, the site workers spawned on demand

var alex: Character
var sam: Character
var props := {}
var hook: Callable = Callable()
var current := ""
var ready_done := false

func _ready() -> void:
	var region: NavigationRegion3D = $NavigationRegion3D
	var src := NavigationMeshSourceGeometryData3D.new()
	var nm := region.navigation_mesh
	nm.geometry_parsed_geometry_type = NavigationMesh.PARSED_GEOMETRY_STATIC_COLLIDERS
	nm.agent_radius = 0.3
	NavigationServer3D.parse_source_geometry_data(nm, src, region)
	NavigationServer3D.bake_from_source_geometry_data(nm, src)
	region.navigation_mesh = nm
	_prop("door", "door", "door")
	_prop("chair", "chair", "chair")
	_prop("bed", "bed", "bed")
	_prop("drawer", "drawer", "drawer")
	_prop("cup_table", "cup_table", "cup")
	_prop("switch_lamp", "switch_lamp", "switch")
	_prop("crate", "crate", "crate")
	_prop("cup_table", "cup_table", "handover")
	_prop("lever", "lever", "lever")
	_prop("bucket", "bucket", "bucket")
	_prop("pitcher", "pitcher_glass", "pitcher")
	_prop("shelf", "shelf", "shelf")
	_prop("bench", "park_bench", "bench")
	_prop("picnic", "picnic_table", "picnic")
	_prop("bin", "park_bin", "bin")
	_prop("lamp_post", "street_lamp", "lamp")
	_prop("fire_pit", "fire_pit", "fire")
	_prop("garden", "garden_bed", "water")
	_prop("tap", "garden_tap", "tap")
	_prop("ball", "ball_hoop", "ball")
	_prop("flagpole", "flagpole", "flag")
	_prop("orchard", "orchard", "orchard")
	_prop("bell", "bell_post", "bell")
	_prop("meadow", "meadow", "meadow")
	_prop("pond", "pond", "pond")
	_prop("birdfeed", "birdfeed", "birds")
	_prop("lumber", "lumber", "lumber")
	_prop("fence", "fence_job", "fence")
	_prop("sweep", "sweep_job", "sweep")
	_prop("fishing", "fishing_job", "fishing")
	_prop("site", "site_scene", "site")
	_prop("carpentry", "carpentry", "carpentry")
	_prop("crate", "crate", "site_crate")
	_prop("bucket", "bucket", "site_bucket")
	_prop("cup_table", "cup_table", "site_cup")
	_prop("lever", "lever", "site_lever")
	_prop("bin", "park_bin", "site_bin")
	alex = _char("Alex", 1.047, Vector3(-28, 0, LANE_Z))
	sam = _char("Sam", 1.0, Vector3(-27, 0, LANE_Z + 1.0))
	for i in 4:
		await get_tree().process_frame
	var clips := CLIPS
	var done := [0]
	var run := func(c: Character) -> void:
		await c.calibrate(clips)
		done[0] += 1
	run.call(alex)
	run.call(sam)
	while done[0] < 2:
		await get_tree().process_frame
	ready_done = true

## A site worker: a second body on the Alex or Sam model (same rig, so every interaction works), in a hard hat and hi-vis vest.
func spawn_worker(n: String, model: String, k: float, pos: Vector3, hat: Color, vest: Color) -> Character:
	if crew.has(n):
		return crew[n]
	var c := _char(model, k, pos)
	c.name = n
	crew[n] = c
	for i in 4:
		await get_tree().process_frame
	await c.calibrate(CLIPS)
	c.dress(hat, vest)
	return c

func all_chars() -> Array:
	var a: Array = [alex, sam]
	a.append_array(crew.values())
	return a

func _prop(kind: String, file: String, key: String) -> void:
	var p := Prop.new()
	p.kind = kind
	p.file = file
	p.name = key
	p.position = Vector3(STATIONS[key], 0, 0)
	add_child(p)
	props[key] = p

func _char(n: String, k: float, pos: Vector3) -> Character:
	var c := Character.new()
	c.cname = n
	c.scale_k = k
	c.name = n
	c.position = pos
	c.rotation.y = PI
	add_child(c)
	return c
