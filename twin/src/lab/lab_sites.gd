extends RefCounted
## Where the lab's work sites stand in the city and what stands on them. A site is a paved pad on open ground (found with WorldPlan)
## carrying the lab props of one kind of work, joined to the nearest pavement by a paved path. The pad and path top out at y = 0,
## the ground level the lab's motion code works at, so the people and tools on them behave exactly as they did in the lab.

const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
const StartupCache := preload("res://scripts/startup_cache.gd")
const SiteRules := preload("res://lab/site_rules.gd")
const ConstructionLot := preload("res://lab/construction_lot.gd")
const GardenFence := preload("res://lab/garden_fence.gd")
const Workshop := preload("res://lab/workshop.gd")
const Ground := preload("res://lab/ground.gd")

## What each kind of site holds: its props (key, kind, glb, offset from the site origin) and the pad it needs.
## The props' front is +Z: the walking lane of the site runs in front of them.
const CATALOGUE := {
	"wood_yard": {"title": "Wood yard", "pad": Vector2.ZERO, "max_curb": 170.0, "props": [["lumber", "lumber", "lumber", Vector3(0.0, 0.0, 0.0)], ["sawhorses", "carpentry", "carpentry", Vector3(5.5, 0.0, 0.0)]]},
	"garden_fence": {"title": "House garden fence", "pad": Vector2.ZERO, "garden": true, "props": []},
	"fence_yard": {"title": "House garden fence", "pad": Vector2.ZERO, "garden": true, "job_section": true, "max_curb": 60.0, "props": [["fence", "fence_job", "fence_job", Vector3(0.0, 0.0, 0.0)]]},
	"building_lot": {"title": "Building site", "pad": Vector2.ZERO, "lot": true, "max_curb": 70.0, "gate_half": 2.5, "props": [["bench_saw", "carpentry", "carpentry", Vector3(-4.0, 0.0, 0.0)], ["bench_nail", "carpentry", "carpentry", Vector3(4.0, 0.0, 0.0)]]},
	"sweep_yard": {"title": "Street pavement", "pad": Vector2.ZERO, "props": [["sweep", "sweep_job", "sweep_job", Vector3(0.0, 0.0, 0.0)]]},
	"carpentry_yard": {"title": "Carpenter's workshop", "pad": Vector2.ZERO, "workshop": true, "props": [["carpentry", "carpentry", "carpentry", Vector3(0.0, 0.0, 0.0)]]},
	# The fishing prop carries its own small lake behind it (towards -Z), so its pad reaches further back.
	"fishing_spot": {"title": "Fishing spot", "pad": Vector2(6.0, 8.0), "pad_dz": 2.0, "max_curb": 170.0, "props": [["fishing", "fishing_job", "fishing_job", Vector3(0.0, 0.0, 0.0)]]},
}

## The work done at each kind of site: the interaction of the lab's library that performs it, on which prop, and the words for it.
const JOBS := {
	"chop_wood": {"site": "wood_yard", "prop": "lumber", "title": "chopping firewood at the wood yard"},
	"paint_fence": {"site": "fence_yard", "prop": "fence", "title": "painting the fence pickets"},
	"sweep_street": {"site": "sweep_yard", "prop": "sweep", "title": "sweeping the pavement into a pile"},
	"hammer_nails": {"site": "carpentry_yard", "prop": "carpentry", "title": "hammering nails at the carpentry bench"},
	"saw_plank": {"site": "carpentry_yard", "prop": "carpentry", "title": "sawing a plank at the carpentry bench"},
	"saw_log": {"site": "wood_yard", "prop": "sawhorses", "fn": "saw_plank", "title": "sawing logs to length at the wood yard"},
	"saw_site": {"site": "building_lot", "prop": "bench_saw", "fn": "saw_plank", "title": "cutting formwork boards on the building site"},
	"hammer_site": {"site": "building_lot", "prop": "bench_nail", "fn": "hammer_nails", "title": "nailing formwork together on the building site"},
	"hammer_fence": {"site": "fence_yard", "prop": "repair_bench", "fn": "hammer_nails", "title": "nailing a loose fence board back"},
	"fish_pond": {"site": "fishing_spot", "prop": "fishing", "title": "fishing from the pond edge"},
}

const PAD_THICKNESS := 0.4
const PATH_WIDTH := 2.4
const MIN_CURB := 12.0
const MAX_CURB := 52.0
const MIN_SPACING := 70.0

static var _material: StandardMaterial3D
static var _kerb_material: StandardMaterial3D
static var _path_material: StandardMaterial3D


## Picks a site for each wanted kind (the same kind may be listed twice) where the kind's rule allows it (see SiteRules): a spot
## with the surroundings the work needs, joined to the nearest pavement point by a clear path. A kind with no such spot gets no
## site. Returns id -> {type, origin, yaw, lane, curb, ground}.
static func plan(tree: SceneTree, wanted: Array, anchors: Array = [], segments: Array = []) -> Dictionary:
	## `anchors` are the pavement points a site may be joined to (the citizens' walking graph); by default the kerb spots.
	var layout := CityLayout.get_layout()
	var kerbs: Array = anchors if not anchors.is_empty() else WorldPlan.kerb_spots()
	var buildings: Array = CitySpatialSafety.building_bounds(tree)
	# The map does not change, so the choice is made once and kept (see StartupCache).
	var cache_key := StartupCache.fingerprint([str(wanted), str(kerbs.size()), str(kerbs.slice(0, 40)), str(buildings.size()), str(buildings.slice(0, 40)), str(segments.size())],
		["res://lab/lab_sites.gd", "res://lab/site_rules.gd", "res://lab/ground.gd", "res://scripts/startup_cache.gd"])
	var stored: Variant = StartupCache.fetch("lab_sites", cache_key)
	if stored is Dictionary:
		return stored
	var rules := SiteRules.new(tree, kerbs, segments)
	var by_type := {}
	for request in wanted:
		var type := str(request) if not request is Dictionary else str((request as Dictionary).type)
		if by_type.has(type):
			continue
		var limit: float = float((CATALOGUE[type] as Dictionary).get("max_curb", MAX_CURB))
		var found: Array = []
		var tried := 0
		for candidate in rules.candidates(type):
			tried += 1
			if tried > 400 or found.size() >= 24:
				break
			if type == "carpentry_yard":
				var squared: Dictionary = rules.square_to_path((candidate as Dictionary).origin, float(candidate.yaw))
				candidate = (candidate as Dictionary).duplicate()
				candidate["origin"] = squared.origin
				candidate["yaw"] = squared.yaw
			var origin: Vector3 = (candidate as Dictionary).origin
			origin.y = Ground.surface(origin.x, origin.z)
			var lane := origin + Vector3(SiteRules.front_of(float(candidate.yaw)).x, 0.0, SiteRules.front_of(float(candidate.yaw)).y) * SiteRules.LANE_DEPTH
			if type == "fence_yard" and (rules.house_distance(Vector2(origin.x, origin.z)) > 9.0 or not rules.fence_footprint_ok(origin, float(candidate.yaw), float(candidate.get("run", 18.0)), float(candidate.get("depth", 6.5)))):
				continue
			if type == "carpentry_yard" and not rules.workshop_footprint_ok(origin, float(candidate.yaw)):
				continue
			var curb := Vector3.INF
			if bool(candidate.get("on_pavement", false)):
				curb = origin
			elif type == "fence_yard":
				# a house's garden fence: joined to the nearest point of the walking network, whatever the corridor
				curb = _nearest_anchor(kerbs, lane, 60.0)
			else:
				var gate_half := float((CATALOGUE[type] as Dictionary).get("gate_half", INF))
				var lot := bool((CATALOGUE[type] as Dictionary).get("lot", false))
				curb = _clear_curb(layout, kerbs, buildings, lane, limit, float(candidate.yaw), gate_half, lot)
				if lot and not curb.is_finite():
					# no pavement spot straight in line with the gate: one a little to the side of it, still in front of the fence
					curb = _clear_curb(layout, kerbs, buildings, lane, limit, float(candidate.yaw), gate_half * 5.0, true)
			if curb.is_finite():
				var site: Dictionary = (candidate as Dictionary).duplicate()
				site["origin"] = origin
				site["ground"] = origin.y
				site["lane"] = lane
				site["curb"] = curb
				found.append(site)
		by_type[type] = found
	var chosen := {}
	var taken: Array = []
	var counter := {}
	for request in wanted:
		# A request is a kind of site, or {"type": kind, "near": point}: then the site nearest that point is taken.
		var type := str(request) if not request is Dictionary else str((request as Dictionary).type)
		var near := Vector3.INF if not request is Dictionary else (request as Dictionary).get("near", Vector3.INF) as Vector3
		var best := {}
		var best_score := -INF
		for candidate in by_type[type]:
			var spot: Vector3 = (candidate as Dictionary).origin
			var nearest := INF
			for other in taken:
				nearest = minf(nearest, Vector2(spot.x - (other as Vector3).x, spot.z - (other as Vector3).z).length())
			if nearest < MIN_SPACING:
				continue
			var score: float
			if near.is_finite():
				score = -Vector2(spot.x - near.x, spot.z - near.z).length()
			else:
				score = nearest if not taken.is_empty() else 1.0e6 - Vector2(spot.x, spot.z).length()
			if score > best_score:
				best_score = score
				best = candidate
		if best.is_empty():
			continue
		counter[type] = int(counter.get(type, 0)) + 1
		var id := "%s_%d" % [type, int(counter[type])]
		var site: Dictionary = (best as Dictionary).duplicate()
		site["type"] = type
		if request is Dictionary and (request as Dictionary).has("key"):
			site["key"] = (request as Dictionary).key
		chosen[id] = site
		taken.append(site.origin)
	# The houses' own garden fences: the world has them whether or not anybody paints one. A dozen, spread over the city, away from each other
	# and from the sites above.
	var ambient: Array = []
	var fences: Array = rules.candidates("fence_yard")
	var step := maxi(1, fences.size() / 600)
	var index := 0
	while index < fences.size() and ambient.size() < 12:
		var fence := fences[index] as Dictionary
		index += 1
		var spot: Vector3 = fence.origin
		var clear := true
		for other in taken:
			if Vector2(spot.x - (other as Vector3).x, spot.z - (other as Vector3).z).length() < 90.0:
				clear = false
		for other in ambient:
			if Vector2(spot.x - float(other.x), spot.z - float(other.z)).length() < 90.0:
				clear = false
		var house := rules.house_distance(Vector2(spot.x, spot.z))
		if not clear or house > 6.0 or not rules.fence_footprint_ok(spot, float(fence.yaw), float(fence.get("run", 18.0)), float(fence.get("depth", 6.5))):
			continue
		spot.y = Ground.surface(spot.x, spot.z)
		ambient.append(spot)
		chosen["garden_fence_%d" % ambient.size()] = {"type": "garden_fence", "origin": spot, "yaw": float(fence.yaw), "lane": spot, "curb": spot, "ground": spot.y, "run": float(fence.get("run", 18.0)), "depth": float(fence.get("depth", 6.5)), "walk_reach": float(fence.get("walk_reach", 6.0)), "closed": bool(fence.get("closed", false))}
	StartupCache.store("lab_sites", cache_key, chosen)
	return chosen


static func _nearest_anchor(kerbs: Array, from: Vector3, max_distance: float) -> Vector3:
	var best := Vector3.INF
	var best_distance := max_distance
	var layout := CityLayout.get_layout()
	for spot_value in kerbs:
		var spot := spot_value as Vector3
		var distance := Vector2(spot.x - from.x, spot.z - from.z).length()
		# never a crossing node of the walking network (they lie on the carriageway): the worker waits on the pavement
		if distance >= MIN_CURB and distance < best_distance and layout.traffic_clearance(Vector2(spot.x, spot.z)) >= 0.3:
			best_distance = distance
			best = spot
	return best


static func _flat(centre: Vector2, ground: float) -> bool:
	## The pad must stand on level ground: the terrain at its corners within 12 cm of the middle.
	for dx in [-8.0, 8.0]:
		for dz in [-6.0, 8.0]:
			if absf(LandMask.height_at(centre + Vector2(dx, dz)) - ground) > 0.12:
				return false
	return true


static func _clear_curb(layout: CityLayout, kerbs: Array, buildings: Array, lane: Vector3, max_curb: float = MAX_CURB, yaw := 0.0, lateral_limit := INF, lot := false) -> Vector3:
	## lot: a building lot set back from a street whose pavement runs along the kerb (the walking network there lies right beside the
	## carriageway): the pavement spot must be off the carriageway, and the walk only has to come no nearer the traffic than it.
	## The nearest pavement spot whose straight walk to the lane crosses no building, road or water; INF when there is none.
	var best := Vector3.INF
	var best_distance := INF
	for spot_value in kerbs:
		var spot := spot_value as Vector3
		var distance := Vector2(spot.x - lane.x, spot.z - lane.z).length()
		if distance < MIN_CURB or distance > max_curb or distance >= best_distance:
			continue
		if lot and layout.traffic_clearance(Vector2(spot.x, spot.z)) < 0.3:
			continue
		if lateral_limit < INF and absf(Vector2(cos(yaw), -sin(yaw)).dot(Vector2(spot.x - lane.x, spot.z - lane.z))) > lateral_limit:
			continue      # a site with a gate is entered through it: the pavement point must lie in line with the gate...
		if lateral_limit < INF and Vector2(sin(yaw), cos(yaw)).dot(Vector2(spot.x - lane.x, spot.z - lane.z)) < 4.0:
			continue      # ...and in front of it, on the street side, not behind the fence
		if _corridor_clear(layout, buildings, spot, lane, lot):
			best = spot
			best_distance = distance
	return best


static func _corridor_clear(layout: CityLayout, buildings: Array, from: Vector3, to: Vector3, lenient := false) -> bool:
	var length := Vector2(from.x - to.x, from.z - to.z).length()
	var keep_clear := 2.5 if not lenient else minf(2.5, layout.traffic_clearance(Vector2(from.x, from.z)))
	var count := maxi(2, ceili(length / 1.5))
	var near_buildings: Array = []
	var corridor := Rect2(Vector2(minf(from.x, to.x), minf(from.z, to.z)), Vector2(absf(from.x - to.x), absf(from.z - to.z))).grow(3.0)
	for building in buildings:
		if corridor.intersects(Rect2((building as AABB).position.x, (building as AABB).position.z, (building as AABB).size.x, (building as AABB).size.z)):
			near_buildings.append(building)
	for i in count + 1:
		var t := float(i) / float(count)
		var p := Vector2(lerpf(from.x, to.x, t), lerpf(from.z, to.z, t))
		if not LandMask.is_land(p, 0.6):
			return false
		if t > 0.12 and (not lenient or t * length > 3.0) and layout.traffic_clearance(p) < keep_clear:
			return false
		var probe := AABB(Vector3(p.x - 1.4, 0.0, p.y - 1.4), Vector3(2.8, 3.0, 2.8))
		for building in near_buildings:
			if (building as AABB).intersects(probe):
				return false
	return true


## The paved pad and path of a site, with its props already placed in `world` (a LabWorld). Returns the node holding the paving.
static func build(world: Node3D, id: String, site: Dictionary, parent: Node3D) -> Node3D:
	var type: Dictionary = CATALOGUE[str(site.type)]
	var origin: Vector3 = site.origin
	var curb: Vector3 = site.curb
	var lane: Vector3 = site.lane
	var yaw := float(site.get("yaw", 0.0))
	var front := Vector3(sin(yaw), 0.0, cos(yaw))
	var paving := Node3D.new()
	paving.name = "LabSite_%s" % id
	parent.add_child(paving)
	if type.has("lot"):
		var solids := ConstructionLot.build(paving, origin, yaw)
		for solid in solids:
			world.call("add_solid", solid)
	if str(site.type) == "wood_yard":
		_plant_trees(paving, origin, yaw)
	if type.has("garden"):
		for solid in GardenFence.build(paving, origin, yaw, type.has("job_section"), float(site.get("run", 18.0)), float(site.get("depth", 6.5)), float(site.get("walk_reach", 6.0)), bool(site.get("closed", false))):
			world.call("add_solid", solid)
	if type.has("workshop"):
		for solid in Workshop.build(paving, origin, yaw):
			world.call("add_solid", solid)
	world.call("add_site", id, origin, yaw)
	for entry in type.props:
		var e := entry as Array
		world.call("add_prop", "%s:%s" % [id, str(e[0])], str(e[1]), str(e[2]), origin + (e[3] as Vector3).rotated(Vector3.UP, yaw), yaw)
	return paving


## A garden fence that goes on both sides of the painted section: posts, two rails and pickets, white-washed wood, `half` metres each way.
static func _fence_run(parent: Node3D, origin: Vector3, yaw: float, half: float) -> void:
	var side := Vector3(cos(yaw), 0.0, -sin(yaw))
	var material := StandardMaterial3D.new()
	material.albedo_color = Color(0.66, 0.62, 0.54)      # weathered whitewash, not fresh white (fresh white glares in the city's sun)
	material.roughness = 0.9
	var at := -half
	while at <= half:
		var base := origin + side * at - Vector3(sin(yaw), 0.0, cos(yaw)) * 0.9
		var picket := MeshInstance3D.new()
		var mesh := BoxMesh.new()
		mesh.size = Vector3(0.1, 1.1, 0.03)
		picket.mesh = mesh
		picket.material_override = material
		picket.position = Vector3(base.x, Ground.surface(base.x, base.z) + 0.55, base.z)
		picket.rotation.y = yaw
		parent.add_child(picket)
		at += 0.28
	for height in [0.3, 0.85]:
		var rail := MeshInstance3D.new()
		var rail_mesh := BoxMesh.new()
		rail_mesh.size = Vector3(half * 2.0, 0.07, 0.05)
		rail.mesh = rail_mesh
		rail.material_override = material
		rail.position = Vector3(origin.x - sin(yaw) * 0.95, origin.y + height, origin.z - cos(yaw) * 0.95)
		rail.rotation.y = yaw
		parent.add_child(rail)


static func _slab(parent: Node3D, slab_name: String, centre: Vector3, size: Vector2, yaw: float, footpath := false) -> void:
	## A kerb (dark, a hand wider) under a paved top (the city's concrete floor texture), so the edge reads as a kerb, not a plate.
	if _material == null:
		_material = StandardMaterial3D.new()
		_material.albedo_texture = load("res://assets/polyhaven/concrete_floor_01/concrete_floor_01_diff_1k.jpg")
		_material.albedo_color = Color(0.82, 0.8, 0.77)
		_material.roughness = 0.92
		_material.uv1_triplanar = true
		_material.uv1_scale = Vector3(0.25, 0.25, 0.25)
		_kerb_material = StandardMaterial3D.new()
		_kerb_material.albedo_color = Color(0.46, 0.45, 0.44)
		_kerb_material.roughness = 0.95
	if footpath:
		# A long way over open ground is a worn earth footpath, not a paved road.
		if _path_material == null:
			_path_material = StandardMaterial3D.new()
			_path_material.albedo_color = Color(0.43, 0.36, 0.27)
			_path_material.roughness = 1.0
		var strip := MeshInstance3D.new()
		strip.name = slab_name
		var strip_mesh := BoxMesh.new()
		strip_mesh.size = Vector3(size.x, 0.06, size.y)
		strip.mesh = strip_mesh
		strip.material_override = _path_material
		strip.position = Vector3(centre.x, 0.01, centre.z)
		strip.rotation.y = yaw
		strip.add_to_group("lab_paving")
		parent.add_child(strip)
		return
	var kerb_mesh := BoxMesh.new()
	kerb_mesh.size = Vector3(size.x + 0.4, PAD_THICKNESS - 0.05, size.y + 0.4)
	var kerb := MeshInstance3D.new()
	kerb.name = slab_name + "Kerb"
	kerb.mesh = kerb_mesh
	kerb.material_override = _kerb_material
	kerb.position = Vector3(centre.x, -PAD_THICKNESS * 0.5 - 0.025, centre.z)
	kerb.rotation.y = yaw
	kerb.add_to_group("lab_paving")
	parent.add_child(kerb)
	var mesh := BoxMesh.new()
	mesh.size = Vector3(size.x, PAD_THICKNESS, size.y)
	var slab := MeshInstance3D.new()
	slab.name = slab_name
	slab.mesh = mesh
	slab.material_override = _material
	slab.position = Vector3(centre.x, -PAD_THICKNESS * 0.5 + 0.004, centre.z)
	slab.rotation.y = yaw
	slab.add_to_group("lab_paving")
	parent.add_child(slab)


## A wood yard is where the timber comes from: a few of the city's own trees (copies of existing ones) stand around it.
static func _plant_trees(parent: Node3D, origin: Vector3, yaw: float) -> void:
	var tree := parent.get_tree()
	var sources: Array = tree.get_nodes_in_group("city_trees")
	if sources.is_empty():
		return
	var spots := [Vector2(-9.0, -5.0), Vector2(11.0, -8.0), Vector2(-15.0, 2.0), Vector2(15.0, 4.0), Vector2(2.0, -13.0)]
	for i in spots.size():
		var source := sources[(i * 37) % sources.size()] as Node3D
		if source == null:
			continue
		var copy := source.duplicate() as Node3D
		copy.name = "YardTree_%d" % i
		parent.add_child(copy)
		var turned := Vector3(spots[i].x, 0.0, spots[i].y).rotated(Vector3.UP, yaw)
		var at := Vector3(origin.x + turned.x, 0.0, origin.z + turned.z)
		copy.global_position = Vector3(at.x, Ground.surface(at.x, at.z), at.z)
		copy.rotation.y = float(i) * 1.3
