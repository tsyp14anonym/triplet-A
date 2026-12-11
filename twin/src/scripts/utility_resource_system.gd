extends Node

const CitySectors := preload("res://scripts/city_sectors.gd")
const POWER_METER_SCENE := preload("res://assets/poly_pizza/city_props/Power Box.glb")
const WATER_METER_SCENE := preload("res://scenes/WaterMeterWorkProp.tscn")

## Deterministic utility simulation. Demand comes from each block's authored
## building mix, while water is assigned to the nearest municipal reservoir.
## It stays fully local and repeatable: no external service controls meters.

# Utilities consume at one quarter of the prior rate. Outages are still based
# on actual demand, but reserves now deplete gradually instead of cutting a
# service area too quickly during a normal session.
@export var simulation_hours_per_second := 0.0125
@export var auto_recharge_interval_seconds := 300.0
@export var auto_recharge_enabled := true
# Automatic service protection is deliberately enabled by default. It cuts a
# depleted reservoir's service area and makes one conservative power shed when
# the reserve is exhausted; operator-selected cuts are always honoured too.
@export var auto_outage_enabled := true
@export var power_capacity_kwh := 42000.0

const RESERVOIR_CAPACITIES := {
	"Reservoir_B_4": 5200.0,
	"Reservoir_O_1": 4400.0,
	"Reservoir_A_1": 3600.0,
	"Reservoir_D_2": 4000.0,
	"Reservoir_M_3": 3400.0,
	"Reservoir_P_4": 4600.0,
}
const RESERVOIR_START_FILL := {
	"Reservoir_B_4": 0.93,
	"Reservoir_O_1": 0.76,
	"Reservoir_A_1": 0.88,
	"Reservoir_D_2": 0.70,
	"Reservoir_M_3": 0.81,
	"Reservoir_P_4": 0.65,
}

var _city: Node3D
var _blocks: Array[Dictionary] = []
var _reservoirs: Dictionary = {}
var _power_available_kwh := 0.0
var _elapsed_seconds := 0.0
var _bookkeeping_elapsed := 0.0
var _next_recharge_seconds := 0.0
var _hud_power_label: Label
var _hud_power_bar: ProgressBar
var _hud_water_labels: Dictionary = {}
var _hud_water_bars: Dictionary = {}
var _hud_outage_label: Label
var _power_shed_cluster := ""
const BOOKKEEPING_INTERVAL := 0.2
var _water_outage_blocks: Array[String] = []
var _manual_water_clusters: Dictionary = {}
var _manual_power_clusters: Dictionary = {}
## Sources under a supply crisis ("grid", or a reservoir's name): they run down with demand and nothing refills them until the
## crisis ends (the repair crew's work, incident_types.py UtilityCrisisIncident).
var _crises: Dictionary = {}
## What a failed source still holds when the crisis starts, as a share of its capacity.
const CRISIS_RESERVE := 0.08
## In a power crisis the plant still delivers this share of the demand it had when it failed.
const CRISIS_SUPPLY_SHARE := 0.5
var _crisis_supply_kw := 0.0
## Sectors the city sheds by itself in a power crisis once storage is empty (lowest criticality first, one per tick).
var _crisis_shed: Dictionary = {}
var _service_clusters: Dictionary = {}
var _power_meter_states: Dictionary = {}
var _water_meter_states: Dictionary = {}
var _water_outage_volume_material: StandardMaterial3D
var _power_outage_volume_material: StandardMaterial3D
var _reservoir_meter_labels: Dictionary = {}
var _reservoir_meter_fills: Dictionary = {}
var _reservoir_meter_materials: Dictionary = {}


func _ready() -> void:
	_city = get_parent() as Node3D
	_power_available_kwh = power_capacity_kwh * 0.84
	_build_reservoir_states()
	_build_block_profiles()
	_register_service_meter_states()
	_next_recharge_seconds = auto_recharge_interval_seconds
	_refresh_service_outages()
	_update_service_meter_readings()
	_sync_infrastructure_meter_metadata()
	call_deferred("_build_city_hud")
	call_deferred("_build_world_reservoir_meters")
	call_deferred("_build_physical_service_meters")


func _process(delta: float) -> void:
	_elapsed_seconds += delta
	# Meter bookkeeping, scene metadata and HUD/world readouts change slowly
	# and rewrite hundreds of nodes, labels, meshes and materials, so they run
	# on a fixed tick; manual cuts and recharges still refresh immediately.
	_bookkeeping_elapsed += delta
	if _bookkeeping_elapsed < BOOKKEEPING_INTERVAL:
		return
	var step := _bookkeeping_elapsed
	_bookkeeping_elapsed = 0.0
	if _elapsed_seconds < RESERVOIR_SETTLE_SECONDS:
		_assign_reservoirs()
	_update_sector_usage(false, step)
	_refresh_service_outages()
	_update_service_meter_readings()
	var simulation_hours := step * simulation_hours_per_second
	var power_demand := _total_power_demand_kw()
	_power_available_kwh = clampf(_power_available_kwh - (power_demand - _crisis_supply_kw) * simulation_hours, 0.0, power_capacity_kwh)
	_step_crisis_shedding(power_demand)
	for reservoir_name in _reservoirs:
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		reservoir.current_m3 = maxf(0.0, float(reservoir.current_m3) - _active_reservoir_demand_m3h(str(reservoir_name)) * simulation_hours)
		_reservoirs[reservoir_name] = reservoir
	if auto_recharge_enabled and _elapsed_seconds >= _next_recharge_seconds:
		recharge_all()
	_refresh_service_outages()
	_update_service_meter_readings()
	_sync_infrastructure_meter_metadata()
	_update_world_reservoir_meters()
	_update_city_hud()


## The reservoir sites are put on their parcels (and nudged by the world's clean-up) during the first seconds: until then
## each sector's nearest reservoir is looked up again.
const RESERVOIR_SETTLE_SECONDS := 20.0


func _assign_reservoirs() -> void:
	## Each sector draws its water from the reservoir nearest its centre.
	var changed := false
	for index in _blocks.size():
		var block := _blocks[index] as Dictionary
		var nearest := _nearest_reservoir(CitySectors.centre(str(block.service_cluster)))
		if nearest.is_empty() or nearest == str(block.get("reservoir", "")):
			continue
		block.reservoir = nearest
		_blocks[index] = block
		var sector := str(block.service_cluster)
		(_service_clusters[sector] as Dictionary).reservoirs = {nearest: true}
		for states in [_power_meter_states, _water_meter_states]:
			if (states as Dictionary).has(sector):
				((states as Dictionary)[sector] as Dictionary).reservoir = nearest
		changed = true
	if not changed:
		return
	for reservoir_name in _reservoirs:
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		reservoir.demand_m3h = 0.0
		reservoir.blocks = 0
		for block in _blocks:
			if str((block as Dictionary).reservoir) == str(reservoir_name):
				reservoir.demand_m3h = float(reservoir.demand_m3h) + float((block as Dictionary).water_m3h)
				reservoir.blocks = int(reservoir.blocks) + 1
		_reservoirs[reservoir_name] = reservoir
	_sync_infrastructure_meter_metadata()


func _build_reservoir_states() -> void:
	for site_value in get_tree().get_nodes_in_group("water_reservoir_sites"):
		var site := site_value as Node3D
		var name := site.name
		var capacity := float(RESERVOIR_CAPACITIES.get(name, 3600.0))
		var initial_fill := float(RESERVOIR_START_FILL.get(name, 0.75))
		_reservoirs[name] = {
			"node": site,
			"capacity_m3": capacity,
			"current_m3": capacity * initial_fill,
			"demand_m3h": 0.0,
			"blocks": 0,
		}


func _empty_bucket() -> Dictionary:
	return {"power_kw": 3.0, "water_m3h": 1.2, "building_count": 0, "criticality": 15, "residents": 0, "jobs": 0, "jobs_round_the_clock": 0, "services": {}}


func _build_block_profiles() -> void:
	## One service area per city sector (sumo/city_sectors.json): every building standing inside the sector's shape adds its
	## power and water demand to it, so what a sector consumes, what a cut switches off and what the map highlights are the
	## same buildings. (The old 8 x 8 block grid is not used: its squares straddle the sector borders.)
	var buckets: Dictionary = {}
	for group_name in ["buildings", "backdrop_buildings"]:
		for value in get_tree().get_nodes_in_group(group_name):
			var building := value as Node3D
			if building == null or not building.is_visible_in_tree():
				continue
			var sector := CitySectors.sector_of_position(building.global_position)
			if sector.is_empty():
				continue
			var bucket := buckets.get(sector, _empty_bucket()) as Dictionary
			var profile := _building_profile(building)
			bucket.power_kw = float(bucket.power_kw) + float(profile.power_kw)
			bucket.water_m3h = float(bucket.water_m3h) + float(profile.water_m3h)
			bucket.residents = int(bucket.residents) + int(profile.residents)
			if str(profile.kind) == "hospital":
				bucket.jobs_round_the_clock = int(bucket.jobs_round_the_clock) + int(profile.jobs)
			else:
				bucket.jobs = int(bucket.jobs) + int(profile.jobs)
			var services := bucket.services as Dictionary
			services[str(profile.kind)] = int(services.get(str(profile.kind), 0)) + 1
			bucket.building_count = int(bucket.building_count) + 1
			bucket.criticality = maxi(int(bucket.criticality), int(profile.criticality))
			buckets[sector] = bucket
	var holder := _city.get_node_or_null("SectorServiceAreas") as Node3D
	if holder == null:
		holder = Node3D.new()
		holder.name = "SectorServiceAreas"
		# The city is still setting up its children while this runs: the holder joins it afterwards.
		_city.add_child.call_deferred(holder)
	for sector_value in CitySectors.IDS:
		var sector := str(sector_value)
		var demand := buckets.get(sector, _empty_bucket()) as Dictionary
		var area_node := holder.get_node_or_null("Sector_%s" % sector) as Node3D
		if area_node == null:
			area_node = Node3D.new()
			area_node.name = "Sector_%s" % sector
			holder.add_child(area_node)
		# The holder sits at the city's origin, so the local position is the world position (it is not in the tree yet).
		area_node.position = CitySectors.centre(sector)
		area_node.set_meta("sector", sector)
		var reservoir_name := _nearest_reservoir(area_node.position)
		_blocks.append({
			"name": "Sector %s" % sector,
			"node": area_node,
			"power_kw": snappedf(float(demand.power_kw), 0.1),
			"water_m3h": snappedf(float(demand.water_m3h), 0.1),
			"reservoir": reservoir_name,
			"service_cluster": sector,
			"building_count": int(demand.building_count),
			"criticality": int(demand.criticality),
			"base_power_kw": float(demand.power_kw),
			"base_water_m3h": float(demand.water_m3h),
			"residents": int(demand.residents),
			"jobs": int(demand.jobs),
			"jobs_round_the_clock": int(demand.jobs_round_the_clock),
			"services": demand.services,
			"land_m2": CitySectors.area(sector),
			"people": 0,
			"power_connected": true,
			"water_connected": true,
		})
		var usage := _sector_usage(_blocks.back() as Dictionary, _clock_hour())
		_blocks.back().power_kw = usage.power_kw
		_blocks.back().water_m3h = usage.water_m3h
		_blocks.back().people = usage.people
		demand = demand.duplicate()
		demand.power_kw = usage.power_kw
		demand.water_m3h = usage.water_m3h
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		reservoir.demand_m3h = float(reservoir.get("demand_m3h", 0.0)) + float(demand.water_m3h)
		reservoir.blocks = int(reservoir.get("blocks", 0)) + 1
		_reservoirs[reservoir_name] = reservoir
		_service_clusters[sector] = {"name": sector, "blocks": 1, "power_kw": float(demand.power_kw), "water_m3h": float(demand.water_m3h),
			"criticality": int(demand.criticality), "reservoirs": {reservoir_name: true}, "nodes": [area_node]}


func _register_service_meter_states() -> void:
	# Order: after MapAdapter, before the devices of SmartCityAssets, so the meters take their turn in the spreading.
	var cluster_names := _service_clusters.keys()
	cluster_names.sort()
	for cluster_name_value in cluster_names:
		var cluster_name := str(cluster_name_value)
		var cluster := _service_clusters[cluster_name] as Dictionary
		var nodes := cluster.nodes as Array
		if nodes.is_empty():
			continue
		var first_block := nodes.front() as Node3D
		var last_block := nodes.back() as Node3D
		var reservoirs := (cluster.reservoirs as Dictionary).keys()
		reservoirs.sort()
		var reservoir_name := str(reservoirs.front())
		# The meters stand beside the pavement of the sector's own streets, on dry ground, near the middle of the buildings it
		# serves (not at fixed offsets from the block grid).
		var middle := Vector3.ZERO
		for node_value in nodes:
			middle += (node_value as Node3D).position
		middle /= float(nodes.size())
		var sector_rect := CitySectors.rect(cluster_name) if CitySectors.is_sector(cluster_name) else Rect2()
		var own_sector := cluster_name if CitySectors.is_sector(cluster_name) else ""
		var power_site := WorldPlan.nearest_to(get_tree(), middle, sector_rect, own_sector)
		var water_site := WorldPlan.nearest_to(get_tree(), middle + Vector3(40.0, 0.0, 40.0), sector_rect, own_sector)
		if not power_site.is_finite():
			power_site = WorldPlan.nearest_to(get_tree(), middle)
		if not water_site.is_finite():
			water_site = WorldPlan.nearest_to(get_tree(), middle + Vector3(40.0, 0.0, 40.0))
		if not power_site.is_finite():
			power_site = first_block.position + Vector3(-29.0, 0.17, -29.0)
		if not water_site.is_finite():
			water_site = last_block.position + Vector3(29.0, 0.17, 29.0)
		_power_meter_states[cluster_name] = {"cluster": cluster_name, "node": null, "position": power_site, "reading_kw": 0.0, "capacity_kw": float(cluster.power_kw), "reservoir": reservoir_name}
		_water_meter_states[cluster_name] = {"cluster": cluster_name, "node": null, "position": water_site, "reading_m3h": 0.0, "capacity_m3h": float(cluster.water_m3h), "reservoir": reservoir_name}


func _build_physical_service_meters() -> void:
	if _city.has_node("ServiceMeters"):
		return
	var holder := Node3D.new()
	holder.name = "ServiceMeters"
	_city.add_child(holder)
	var meter_index := 0
	for cluster_name_value in _service_clusters.keys():
		meter_index += 1
		var cluster_name := str(cluster_name_value)
		var power_state := _power_meter_states[cluster_name] as Dictionary
		var power_meter := Node3D.new()
		power_meter.name = "PowerMeter_%s" % cluster_name
		power_meter.add_to_group("power_service_meters")
		power_meter.add_to_group("sensors")
		power_meter.position = power_state.position as Vector3
		power_meter.set_meta("service_cluster", cluster_name)
		power_meter.set_meta("meter_kind", "power")
		power_meter.set_meta("sensor_id", "PWR-%02d" % meter_index)
		power_meter.set_meta("asset_type", "sector_power_meter")
		power_meter.set_meta("sensed_metrics", ["power_demand", "supply_status"])
		power_meter.set_meta("highlightable", true)
		holder.add_child(power_meter)
		var power_asset := POWER_METER_SCENE.instantiate() as Node3D
		power_asset.name = "PowerMeterModel"
		power_meter.add_child(power_asset)
		_fit_meter_asset_to_height(power_asset, 1.60)
		power_state.node = power_meter
		_power_meter_states[cluster_name] = power_state
		var water_state := _water_meter_states[cluster_name] as Dictionary
		var water_meter := Node3D.new()
		water_meter.name = "WaterMeter_%s" % cluster_name
		water_meter.add_to_group("water_service_meters")
		water_meter.add_to_group("sensors")
		water_meter.position = water_state.position as Vector3
		water_meter.set_meta("service_cluster", cluster_name)
		water_meter.set_meta("meter_kind", "water")
		water_meter.set_meta("sensor_id", "WTR-%02d" % meter_index)
		water_meter.set_meta("asset_type", "sector_water_meter")
		water_meter.set_meta("sensed_metrics", ["water_flow", "supply_status"])
		water_meter.set_meta("highlightable", true)
		holder.add_child(water_meter)
		var water_asset := WATER_METER_SCENE.instantiate() as Node3D
		water_asset.name = "WaterMeterModel"
		water_meter.add_child(water_asset)
		_fit_meter_asset_to_height(water_asset, 1.25)
		water_state.node = water_meter
		_water_meter_states[cluster_name] = water_state
	_update_service_meter_readings()


func _update_service_meter_readings() -> void:
	for cluster_name_value in _service_clusters.keys():
		var cluster_name := str(cluster_name_value)
		var power_reading := 0.0
		var water_reading := 0.0
		for block_value in _blocks:
			var block := block_value as Dictionary
			if str(block.get("service_cluster", "")) != cluster_name:
				continue
			if bool(block.get("power_connected", true)):
				power_reading += float(block.get("power_kw", 0.0))
			if bool(block.get("water_connected", true)):
				water_reading += float(block.get("water_m3h", 0.0))
		var power_state := _power_meter_states[cluster_name] as Dictionary
		power_state.reading_kw = snappedf(power_reading, 0.1)
		_power_meter_states[cluster_name] = power_state
		var power_node := power_state.get("node") as Node3D
		if power_node != null:
			power_node.set_meta("reading_kw", power_state.reading_kw)
			power_node.set_meta("capacity_kw", power_state.capacity_kw)
			power_node.set_meta("service_online", power_reading > 0.0)
		var water_state := _water_meter_states[cluster_name] as Dictionary
		water_state.reading_m3h = snappedf(water_reading, 0.1)
		_water_meter_states[cluster_name] = water_state
		var water_node := water_state.get("node") as Node3D
		if water_node != null:
			water_node.set_meta("reading_m3h", water_state.reading_m3h)
			water_node.set_meta("capacity_m3h", water_state.capacity_m3h)
			water_node.set_meta("reservoir", water_state.reservoir)
			water_node.set_meta("service_online", water_reading > 0.0)


func _fit_meter_asset_to_height(asset: Node3D, height_value: float) -> void:
	var bounds := _meter_local_bounds(asset)
	if bounds.size.y > 0.001:
		asset.scale *= height_value / bounds.size.y
		asset.position.y = 0.17 - bounds.position.y * asset.scale.y


func _meter_local_bounds(target: Node3D) -> AABB:
	var result := AABB()
	var has_bounds := false
	for mesh_value in target.find_children("*", "MeshInstance3D", true, false):
		var mesh := mesh_value as MeshInstance3D
		if mesh.mesh == null:
			continue
		for corner in _aabb_corners(mesh.mesh.get_aabb()):
			var point := target.to_local(mesh.to_global(corner))
			result = AABB(point, Vector3.ZERO) if not has_bounds else result.expand(point)
			has_bounds = true
	return result


func _building_profile(building: Node3D) -> Dictionary:
	## What a building is and who uses it: its fixed load (what runs whoever is there: refrigeration, pumps, lifts,
	## ventilation, an industrial process), the people who live in it and the people who work in or visit it.
	var source := (building.scene_file_path + " " + building.name).to_lower()
	if "city_industrial" in source:
		return {"kind": "industry", "power_kw": 22.0, "water_m3h": 8.0, "residents": 0, "jobs": 80, "criticality": 30}
	if "hospital" in source:
		return {"kind": "hospital", "power_kw": 14.0, "water_m3h": 7.0, "residents": 0, "jobs": 220, "criticality": 100}
	if "skyscraper" in source:
		return {"kind": "office", "power_kw": 9.0, "water_m3h": 2.5, "residents": 30, "jobs": 150, "criticality": 48}
	if "hotel" in source:
		return {"kind": "hotel", "power_kw": 7.0, "water_m3h": 4.0, "residents": 60, "jobs": 25, "criticality": 58}
	if "large building" in source or "big building" in source:
		return {"kind": "office", "power_kw": 6.0, "water_m3h": 2.0, "residents": 10, "jobs": 60, "criticality": 38}
	if "apartment" in source:
		return {"kind": "homes", "power_kw": 3.0, "water_m3h": 2.0, "residents": 40, "jobs": 2, "criticality": 72}
	if "pizza" in source or "bar" in source or "corner" in source:
		return {"kind": "shops", "power_kw": 5.0, "water_m3h": 2.5, "residents": 4, "jobs": 8, "criticality": 25}
	if "building" in source:
		return {"kind": "mixed", "power_kw": 3.0, "water_m3h": 1.5, "residents": 12, "jobs": 15, "criticality": 35}
	if "town house" in source or "house" in source:
		return {"kind": "homes", "power_kw": 1.0, "water_m3h": 0.8, "residents": 5, "jobs": 0, "criticality": 75}
	return {"kind": "mixed", "power_kw": 2.0, "water_m3h": 1.0, "residents": 6, "jobs": 6, "criticality": 45}


# --- what a sector uses, hour by hour -------------------------------------------------------------------------------
## Use per person (the share of the networks each person stands for: home, work, shops and losses).
const WATER_AT_HOME_M3H := 0.16
const WATER_AT_WORK_M3H := 0.06
const POWER_AT_HOME_KW := 0.12
const POWER_AT_WORK_KW := 0.2
## The sector's public ground: street lighting by night (per m² of the sector), watering of verges and parks morning and evening.
const STREET_LIGHT_KW_PER_M2 := 0.0012
const IRRIGATION_M3H_PER_M2 := 0.0006
## Share of the residents at home and of the workers at work, hour by hour (00:00 ... 23:00).
const AT_HOME := [0.95, 0.95, 0.95, 0.95, 0.95, 0.93, 0.85, 0.6, 0.45, 0.35, 0.33, 0.33, 0.4, 0.36, 0.33, 0.35, 0.42, 0.55, 0.68, 0.78, 0.85, 0.9, 0.93, 0.95]
const AT_WORK := [0.05, 0.05, 0.05, 0.05, 0.05, 0.07, 0.15, 0.45, 0.8, 0.92, 0.95, 0.95, 0.75, 0.9, 0.95, 0.9, 0.78, 0.5, 0.3, 0.2, 0.12, 0.08, 0.06, 0.05]
var _usage_hour := -1.0


func _clock_hour() -> float:
	var environment := _city.get_node_or_null("EnvironmentSystem") if _city != null else null
	return fposmod(float(environment.get("simulation_minute")), 1440.0) / 60.0 if environment != null else 12.0


static func _hourly(table: Array, hour: float) -> float:
	var low := int(floor(hour)) % 24
	return lerpf(float(table[low]), float(table[(low + 1) % 24]), hour - floor(hour))


func _sector_usage(block: Dictionary, hour: float) -> Dictionary:
	## The sector's power and water demand at this hour: its buildings' fixed load, the people there now (residents at
	## home, workers and visitors at work; a hospital is staffed day and night) and its public ground.
	var residents := float(block.get("residents", 0)) * _hourly(AT_HOME, hour)
	var workers := float(block.get("jobs", 0)) * _hourly(AT_WORK, hour) + float(block.get("jobs_round_the_clock", 0)) * 0.85
	var land := float(block.get("land_m2", 0.0))
	var night := 1.0 if hour < 6.5 or hour >= 19.0 else (0.0 if hour >= 7.5 and hour < 18.0 else 0.5)
	var watering := 1.0 if (hour >= 5.0 and hour < 8.0) or (hour >= 18.0 and hour < 21.0) else 0.0
	return {
		"people": int(round(residents + workers)),
		"power_kw": snappedf(float(block.get("base_power_kw", 0.0)) + residents * POWER_AT_HOME_KW + workers * POWER_AT_WORK_KW + land * STREET_LIGHT_KW_PER_M2 * night, 0.1),
		"water_m3h": snappedf(float(block.get("base_water_m3h", 0.0)) + residents * WATER_AT_HOME_M3H + workers * WATER_AT_WORK_M3H + land * IRRIGATION_M3H_PER_M2 * watering, 0.1),
	}


## How quickly a sector's use follows a change of hour (seconds): moving the clock glides the use, as the light does.
const USAGE_EASE_SECONDS := 2.5


func _update_sector_usage(force := false, step := 0.0) -> void:
	## Each sector's demand follows the hour; what a sector draws drains its own reservoir.
	var hour := _clock_hour()
	_usage_hour = hour
	var blend := 1.0 if force or step <= 0.0 else 1.0 - exp(-step / USAGE_EASE_SECONDS)
	var totals := {}
	for index in _blocks.size():
		var block := _blocks[index] as Dictionary
		var target := _sector_usage(block, hour)
		var usage := {
			"power_kw": snappedf(lerpf(float(block.get("power_kw", target.power_kw)), float(target.power_kw), blend), 0.1),
			"water_m3h": snappedf(lerpf(float(block.get("water_m3h", target.water_m3h)), float(target.water_m3h), blend), 0.1),
			"people": int(round(lerpf(float(block.get("people", target.people)), float(target.people), blend))),
		}
		block.power_kw = usage.power_kw
		block.water_m3h = usage.water_m3h
		block.people = usage.people
		_blocks[index] = block
		var sector := str(block.service_cluster)
		if _service_clusters.has(sector):
			var cluster := _service_clusters[sector] as Dictionary
			cluster.power_kw = usage.power_kw
			cluster.water_m3h = usage.water_m3h
			cluster.people = usage.people
		for states in [_power_meter_states, _water_meter_states]:
			if (states as Dictionary).has(sector):
				var meter := (states as Dictionary)[sector] as Dictionary
				if meter.has("capacity_kw"):
					meter.capacity_kw = usage.power_kw
				if meter.has("capacity_m3h"):
					meter.capacity_m3h = usage.water_m3h
		var reservoir_name := str(block.get("reservoir", ""))
		totals[reservoir_name] = float(totals.get(reservoir_name, 0.0)) + float(usage.water_m3h)
	for reservoir_name in _reservoirs:
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		reservoir.demand_m3h = snappedf(float(totals.get(str(reservoir_name), 0.0)), 0.1)
		_reservoirs[reservoir_name] = reservoir


func _nearest_reservoir(location: Vector3) -> String:
	var nearest_name := ""
	var nearest_distance := INF
	for reservoir_name in _reservoirs:
		var site := (_reservoirs[reservoir_name] as Dictionary).node as Node3D
		var where := site.global_position if site.is_inside_tree() else site.position
		var distance := Vector2(location.x, location.z).distance_squared_to(Vector2(where.x, where.z))
		if distance < nearest_distance:
			nearest_distance = distance
			nearest_name = str(reservoir_name)
	return nearest_name


func _stable_code(text_value: String) -> int:
	# Node names are short. This explicit loop avoids randomized hash values.
	var code := 0
	for index in text_value.length():
		code = (code * 31 + text_value.unicode_at(index)) % 100000
	return code


func _total_power_demand_kw() -> float:
	var total := 0.0
	for meter_state_value in _power_meter_states.values():
		total += float((meter_state_value as Dictionary).get("reading_kw", 0.0))
	return total


func _active_reservoir_demand_m3h(reservoir_name: String) -> float:
	var total := 0.0
	for meter_state_value in _water_meter_states.values():
		var meter_state := meter_state_value as Dictionary
		if str(meter_state.get("reservoir", "")) == reservoir_name:
			total += float(meter_state.get("reading_m3h", 0.0))
	return total


func _refresh_service_outages() -> void:
	var changed := false
	var next_water_outages: Array[String] = []
	for index in _blocks.size():
		var block := _blocks[index]
		var reservoir := _reservoirs[str(block.get("reservoir", ""))] as Dictionary
		var water_available := not auto_outage_enabled or float(reservoir.get("current_m3", 0.0)) > 0.01
		var manually_cut := _manual_water_clusters.has(str(block.get("service_cluster", "")))
		var should_connect := water_available and not manually_cut
		if bool(block.get("water_connected", true)) != should_connect:
			block.water_connected = should_connect
			_blocks[index] = block
			changed = true
		if not should_connect:
			next_water_outages.append(str(block.get("name", "")))
	if _water_outage_blocks != next_water_outages:
		_water_outage_blocks = next_water_outages
		changed = true
	if not auto_outage_enabled or _power_available_kwh > 0.01:
		if not _power_shed_cluster.is_empty():
			_power_shed_cluster = ""
			changed = true
	elif _power_shed_cluster.is_empty():
		_power_shed_cluster = _select_power_shed_cluster()
		if not _power_shed_cluster.is_empty():
			changed = true
	for index in _blocks.size():
		var block := _blocks[index]
		var manually_cut := _manual_power_clusters.has(str(block.get("service_cluster", "")))
		var automatically_shed := str(block.get("service_cluster", "")) == _power_shed_cluster or _crisis_shed.has(str(block.get("service_cluster", "")))
		var should_connect := not manually_cut and not automatically_shed
		if bool(block.get("power_connected", true)) != should_connect:
			block.power_connected = should_connect
			_blocks[index] = block
			changed = true
	if changed:
		_rebuild_outage_highlights()


func _select_power_shed_cluster() -> String:
	# Automatic shedding uses the same compact sector the operator sees. Sectors
	# containing critical services are protected; otherwise higher load is shed
	# first when criticality is equal.
	var selected_name := ""
	for cluster_name in _service_clusters:
		if _manual_power_clusters.has(str(cluster_name)):
			continue
		var candidate := _service_clusters[cluster_name] as Dictionary
		if selected_name.is_empty():
			selected_name = str(cluster_name)
			continue
		var selected := _service_clusters[selected_name] as Dictionary
		if int(candidate.criticality) < int(selected.criticality) or (int(candidate.criticality) == int(selected.criticality) and float(candidate.power_kw) > float(selected.power_kw)):
			selected_name = str(cluster_name)
	return selected_name


func _rebuild_outage_highlights() -> void:
	# Retain one holder and replace only its children. Queueing the entire holder
	# and immediately creating another one leaves same-named nodes alive for one
	# frame, which can briefly show stale blue/red service areas.
	var holder := _city.get_node_or_null("UtilityOutageHighlights") as Node3D
	if holder == null:
		holder = Node3D.new()
		holder.name = "UtilityOutageHighlights"
		_city.add_child(holder)
	for child in holder.get_children():
		child.queue_free()
	# Every sector without supply is drawn, whatever the reason (a cut, the grid shedding it, a dry reservoir).
	for block in _blocks:
		var state := block as Dictionary
		var sector := str(state.get("service_cluster", ""))
		if not CitySectors.is_sector(sector):
			continue
		if not bool(state.get("water_connected", true)):
			_add_sector_outage_overlay(holder, sector, true)
		if not bool(state.get("power_connected", true)):
			_add_sector_outage_overlay(holder, sector, false)


func _add_sector_outage_overlay(parent: Node3D, sector: String, water: bool) -> void:
	## The cut sector's own shape: a tinted ground fill and open walls on its border that fade to clear upward. The shape is
	## the sector's clean outline, so two cut neighbours meet along one line; water sits a little inside power when both are
	## cut, so the two never fight for the same pixels.
	var colour := Color(0.06, 0.48, 1.0) if water else Color(1.0, 0.06, 0.04)
	var group_name := "water_outage_blocks" if water else "power_outage_blocks"
	var marker := Node3D.new()
	marker.name = "Outage%s_%s" % ["Water" if water else "Power", sector]
	marker.add_to_group(group_name)
	marker.set_meta("sector", sector)
	parent.add_child(marker)
	var inset := 1.2 if water else 0.3
	var ground := MeshInstance3D.new()
	ground.name = "GroundBase"
	ground.mesh = CitySectors.outline_mesh(sector, 0.34 + (0.02 if water else 0.0), Color(colour.r, colour.g, colour.b, 0.2))
	ground.material_override = _get_outage_volume_material(water)
	ground.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	marker.add_child(ground)
	var edge := MeshInstance3D.new()
	edge.name = "Border"
	edge.mesh = CitySectors.outline_ribbon(sector, 0.37 + (0.02 if water else 0.0), 1.4, Color(colour.r, colour.g, colour.b, 0.85), inset)
	edge.material_override = _get_outage_volume_material(water)
	edge.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	marker.add_child(edge)
	var volume := MeshInstance3D.new()
	volume.name = "FadingVerticalBlock"
	volume.mesh = CitySectors.outline_walls(sector, 0.42, 24.0, Color(colour.r, colour.g, colour.b, 0.34), Color(colour.r, colour.g, colour.b, 0.0), inset)
	volume.material_override = _get_outage_volume_material(water)
	volume.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	volume.add_to_group("utility_outage_fading_volumes")
	marker.add_child(volume)


func _get_outage_volume_material(water: bool) -> StandardMaterial3D:
	var material := _water_outage_volume_material if water else _power_outage_volume_material
	if material != null:
		return material
	material = StandardMaterial3D.new()
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	material.vertex_color_use_as_albedo = true
	material.cull_mode = BaseMaterial3D.CULL_DISABLED
	if water:
		_water_outage_volume_material = material
	else:
		_power_outage_volume_material = material
	return material


func recharge_all() -> void:
	if not _crises.has("grid"):
		_power_available_kwh = power_capacity_kwh
	for reservoir_name in _reservoirs:
		if _crises.has(str(reservoir_name)):
			continue
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		reservoir.current_m3 = float(reservoir.capacity_m3)
		_reservoirs[reservoir_name] = reservoir
	_power_shed_cluster = ""
	_water_outage_blocks.clear()
	_refresh_service_outages()
	_update_service_meter_readings()
	_next_recharge_seconds = _elapsed_seconds + auto_recharge_interval_seconds
	_sync_infrastructure_meter_metadata()
	_update_city_hud()


func crisis_params(kind: String) -> Dictionary:
	## Which source fails in a crisis of this kind, where it stands and which sectors depend on it. Power: the power plant,
	## every sector. Water: the reservoir that feeds the most sectors (the crisis that matters most).
	if kind == "power_crisis":
		var plant := _power_plant()
		var where := plant.global_position if plant != null else Vector3.ZERO
		return {"target": "grid", "site": {"x": snappedf(where.x, 0.01), "z": snappedf(where.z, 0.01), "name": "the power plant"}, "sectors": CitySectors.IDS.duplicate(),
			"work": _work_point(where, "power_service_meters")}
	if kind == "water_crisis":
		var served: Dictionary = {}
		for block in _blocks:
			var reservoir_name := str((block as Dictionary).get("reservoir", ""))
			(served.get_or_add(reservoir_name, []) as Array).append(str((block as Dictionary).get("service_cluster", "")))
		var best := ""
		for reservoir_name in served:
			if best.is_empty() or (served[reservoir_name] as Array).size() > (served[best] as Array).size() or ((served[reservoir_name] as Array).size() == (served[best] as Array).size() and str(reservoir_name) < best):
				best = str(reservoir_name)
		if best.is_empty():
			return {}
		var site := (_reservoirs[best] as Dictionary).node as Node3D
		var sectors := served[best] as Array
		sectors.sort()
		return {"target": best, "site": {"x": snappedf(site.global_position.x, 0.01), "z": snappedf(site.global_position.z, 0.01), "name": "Reservoir %s" % CitySectors.block_label(site.global_position)}, "sectors": sectors,
			"work": _work_point(site.global_position, "water_service_meters")}
	return {}


func _work_point(near: Vector3, group: String) -> Dictionary:
	## Where the repair crew works: the network's meter nearest the failed source (it stands beside a street, so the crew's
	## truck stops by it).
	var best: Node3D = null
	for value in get_tree().get_nodes_in_group(group):
		var meter := value as Node3D
		if meter == null or not meter.is_inside_tree():
			continue
		if best == null or meter.global_position.distance_squared_to(near) < best.global_position.distance_squared_to(near):
			best = meter
	if best == null:
		return {}
	# Named as the layers see it (the API's public id: kind and block, sim_api.gd).
	var prefix := str(best.get_meta("sensor_id", "")).get_slice("-", 0)
	return {"x": snappedf(best.global_position.x, 0.01), "z": snappedf(best.global_position.z, 0.01), "name": "%s-%s" % [prefix if not prefix.is_empty() else "MTR", CitySectors.block_label(best.global_position)]}


func start_crisis(kind: String, target: String) -> void:
	if target.is_empty() or _crises.has(target):
		return
	_crises[target] = kind
	if target == "grid":
		_power_available_kwh = minf(_power_available_kwh, power_capacity_kwh * CRISIS_RESERVE)
		_crisis_supply_kw = _total_power_demand_kw() * CRISIS_SUPPLY_SHARE
	elif _reservoirs.has(target):
		var reservoir := _reservoirs[target] as Dictionary
		reservoir.current_m3 = minf(float(reservoir.current_m3), float(reservoir.capacity_m3) * CRISIS_RESERVE)
		_reservoirs[target] = reservoir
	_request_bookkeeping()


func end_crisis(_kind: String, target: String) -> void:
	if not _crises.has(target):
		return
	_crises.erase(target)
	# The repaired source is back to full supply at once (the plant on line, the pump station refilling the tower).
	if target == "grid":
		_power_available_kwh = power_capacity_kwh
		_power_shed_cluster = ""
		_crisis_supply_kw = 0.0
		_crisis_shed.clear()
	elif _reservoirs.has(target):
		var reservoir := _reservoirs[target] as Dictionary
		reservoir.current_m3 = float(reservoir.capacity_m3)
		_reservoirs[target] = reservoir
	_refresh_service_outages()
	_update_service_meter_readings()
	_request_bookkeeping()


func _step_crisis_shedding(demand_kw: float) -> void:
	## A power crisis with storage empty: the grid sheds whole sectors, least critical first, until what is still connected
	## fits what the plant delivers. Sectors a partner layer or the operator already cut count toward it.
	if not _crises.has("grid") or _power_available_kwh > 0.01 or demand_kw <= _crisis_supply_kw:
		return
	var choice := ""
	for cluster_name in _service_clusters:
		var name := str(cluster_name)
		if _crisis_shed.has(name) or _manual_power_clusters.has(name):
			continue
		var candidate := _service_clusters[name] as Dictionary
		if choice.is_empty() or int(candidate.criticality) < int((_service_clusters[choice] as Dictionary).criticality):
			choice = name
	if not choice.is_empty():
		_crisis_shed[choice] = true
		_rebuild_outage_highlights()


func _power_plant() -> Node3D:
	## The generation hub nearest the middle of the city (the hubs stand at the city's edges, some by the water).
	var best: Node3D = null
	for value in get_tree().get_nodes_in_group("power_sources"):
		var hub := value as Node3D
		if hub == null or not hub.is_inside_tree():
			continue
		if best == null or Vector2(hub.global_position.x, hub.global_position.z).length() < Vector2(best.global_position.x, best.global_position.z).length():
			best = hub
	return best if best != null else _city.get_node_or_null("PowerGrid") as Node3D


func set_auto_recharge_enabled(enabled: bool) -> void:
	auto_recharge_enabled = enabled
	if enabled:
		_next_recharge_seconds = _elapsed_seconds + auto_recharge_interval_seconds


func _request_bookkeeping() -> void:
	## Operator actions show on meters and HUD on the very next frame.
	_bookkeeping_elapsed = maxf(_bookkeeping_elapsed, BOOKKEEPING_INTERVAL)


func set_manual_water_cluster(cluster_name: String, cut: bool) -> void:
	if not _service_clusters.has(cluster_name):
		return
	if cut:
		_manual_water_clusters[cluster_name] = true
	else:
		_manual_water_clusters.erase(cluster_name)
	_refresh_service_outages()
	_update_service_meter_readings()
	_request_bookkeeping()


func set_manual_power_cluster(cluster_name: String, cut: bool) -> void:
	if not _service_clusters.has(cluster_name):
		return
	if cut:
		_manual_power_clusters[cluster_name] = true
	else:
		_manual_power_clusters.erase(cluster_name)
	_refresh_service_outages()
	_update_service_meter_readings()
	_request_bookkeeping()


func _sync_infrastructure_meter_metadata() -> void:
	var grid := _city.get_node_or_null("PowerGrid") as Node3D
	if grid != null:
		grid.set_meta("energy_available_kwh", _power_available_kwh)
		grid.set_meta("energy_capacity_kwh", power_capacity_kwh)
		grid.set_meta("energy_percent", _power_available_kwh / power_capacity_kwh * 100.0)
	for reservoir_name in _reservoirs:
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		var site := reservoir.node as Node3D
		site.set_meta("water_current_m3", float(reservoir.current_m3))
		site.set_meta("water_capacity_m3", float(reservoir.capacity_m3))
		site.set_meta("water_percent", float(reservoir.current_m3) / float(reservoir.capacity_m3) * 100.0)
		site.set_meta("water_demand_m3h", float(reservoir.demand_m3h))
	for block in _blocks:
		var state := block as Dictionary
		var block_node := state.get("node") as Node3D
		if block_node != null:
			block_node.set_meta("power_connected", bool(state.get("power_connected", true)))
			block_node.set_meta("water_connected", bool(state.get("water_connected", true)))
			block_node.set_meta("service_cluster", str(state.get("service_cluster", "")))


func _build_world_reservoir_meters() -> void:
	if _city.has_node("WaterReservoirMeters"):
		return
	var holder := Node3D.new()
	holder.name = "WaterReservoirMeters"
	_city.add_child(holder)
	var reservoir_names := _reservoirs.keys()
	reservoir_names.sort()
	for reservoir_name in reservoir_names:
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		var site := reservoir.node as Node3D
		var meter := Node3D.new()
		meter.name = "%s_Meter" % reservoir_name
		meter.add_to_group("water_reservoir_meters")
		holder.add_child(meter)
		meter.global_position = site.global_position + Vector3(0.0, _site_meter_height(site), 0.0)
		var label := Label3D.new()
		label.name = "LevelLabel"
		label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		label.pixel_size = 0.008
		label.font_size = 52
		label.outline_size = 8
		label.modulate = Color(0.50, 0.86, 1.0)
		# World meter copy is intentionally minimal: a percentage positioned at
		# the bar's right edge, never stacked above the bar or reservoir model.
		label.position = Vector3(8.0, 0.0, 0.0)
		meter.add_child(label)
		var background := _world_meter_quad("MeterBackground", Vector2(13.0, 1.15), Color(0.015, 0.03, 0.05, 0.9))
		background.position = Vector3(0.0, 0.0, 0.0)
		meter.add_child(background)
		var fill := _world_meter_quad("MeterFill", Vector2(1.0, 0.78), Color(0.08, 0.58, 1.0, 0.95))
		fill.position = Vector3(-5.9, 0.0, -0.02)
		meter.add_child(fill)
		_reservoir_meter_labels[reservoir_name] = label
		_reservoir_meter_fills[reservoir_name] = fill
		_reservoir_meter_materials[reservoir_name] = fill.material_override as StandardMaterial3D
	_update_world_reservoir_meters()


func _world_meter_quad(node_name: String, size_value: Vector2, colour: Color) -> MeshInstance3D:
	var quad := MeshInstance3D.new()
	quad.name = node_name
	var mesh := QuadMesh.new()
	mesh.size = size_value
	quad.mesh = mesh
	var material := StandardMaterial3D.new()
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	material.albedo_color = colour
	material.emission_enabled = true
	material.emission = colour
	material.emission_energy_multiplier = 0.55
	material.billboard_mode = BaseMaterial3D.BILLBOARD_ENABLED
	material.no_depth_test = true
	quad.material_override = material
	quad.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return quad


func _site_meter_height(site: Node3D) -> float:
	var highest := 0.0
	for mesh_value in site.find_children("*", "MeshInstance3D", true, false):
		var mesh := mesh_value as MeshInstance3D
		if mesh.mesh == null:
			continue
		for corner in _aabb_corners(mesh.get_aabb()):
			highest = maxf(highest, site.to_local(mesh.to_global(corner)).y)
	return maxf(16.0, highest + 4.0)


func _aabb_corners(bounds: AABB) -> Array[Vector3]:
	return [
		Vector3(bounds.position.x, bounds.position.y, bounds.position.z),
		Vector3(bounds.end.x, bounds.position.y, bounds.position.z),
		Vector3(bounds.position.x, bounds.end.y, bounds.position.z),
		Vector3(bounds.end.x, bounds.end.y, bounds.position.z),
		Vector3(bounds.position.x, bounds.position.y, bounds.end.z),
		Vector3(bounds.end.x, bounds.position.y, bounds.end.z),
		Vector3(bounds.position.x, bounds.end.y, bounds.end.z),
		Vector3(bounds.end.x, bounds.end.y, bounds.end.z),
	]


func _update_world_reservoir_meters() -> void:
	if _reservoir_meter_labels.is_empty():
		return
	for reservoir_name in _reservoirs:
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		var percent := clampf(float(reservoir.current_m3) / float(reservoir.capacity_m3) * 100.0, 0.0, 100.0)
		var label := _reservoir_meter_labels.get(reservoir_name) as Label3D
		var fill := _reservoir_meter_fills.get(reservoir_name) as MeshInstance3D
		var material := _reservoir_meter_materials.get(reservoir_name) as StandardMaterial3D
		if label != null:
			label.text = "%.0f%%" % percent
			label.modulate = Color(1.0, 0.30, 0.26) if percent <= 0.01 else Color(0.50, 0.86, 1.0)
		if fill != null:
			var mesh := fill.mesh as QuadMesh
			mesh.size = Vector2(maxf(0.16, 12.45 * percent / 100.0), 0.78)
			fill.position.x = -6.1 + mesh.size.x * 0.5
		if material != null:
			var colour := Color(1.0, 0.06, 0.05, 0.96) if percent <= 0.01 else Color(0.08, 0.58, 1.0, 0.96)
			material.albedo_color = colour
			material.emission = colour


func _out_reason(block: Dictionary, service: String) -> String:
	## Why a sector has no supply ("" while it has): "cut" (a layer or the operator cut it), "shed" (the grid shed it to
	## save the rest) or "dry" (its reservoir is empty).
	var sector := str(block.get("service_cluster", ""))
	if service == "power":
		if bool(block.get("power_connected", true)):
			return ""
		return "cut" if _manual_power_clusters.has(sector) else "shed"
	if bool(block.get("water_connected", true)):
		return ""
	return "cut" if _manual_water_clusters.has(sector) else "dry"


func get_utility_status() -> Dictionary:
	var reservoirs: Array[Dictionary] = []
	var total_water := 0.0
	var total_capacity := 0.0
	var reservoir_names := _reservoirs.keys()
	reservoir_names.sort()
	for reservoir_name in reservoir_names:
		var reservoir := _reservoirs[reservoir_name] as Dictionary
		var capacity := float(reservoir.capacity_m3)
		var current := float(reservoir.current_m3)
		total_water += current
		total_capacity += capacity
		reservoirs.append({
			"name": reservoir_name,
			"current_m3": current,
			"capacity_m3": capacity,
			"percent": current / capacity * 100.0,
			"demand_m3h": float(reservoir.demand_m3h),
			"draw_m3h": _active_reservoir_demand_m3h(str(reservoir_name)),
			"blocks": int(reservoir.blocks),
		})
	var public_blocks: Array[Dictionary] = []
	for block in _blocks:
		var state := block as Dictionary
		public_blocks.append({
			"name": str(state.get("name", "")),
			"power_kw": float(state.get("power_kw", 0.0)),
			"water_m3h": float(state.get("water_m3h", 0.0)),
			"reservoir": str(state.get("reservoir", "")),
			"service_cluster": str(state.get("service_cluster", "")),
			"building_count": int(state.get("building_count", 0)),
			"criticality": int(state.get("criticality", 0)),
			"power_connected": bool(state.get("power_connected", true)),
			"water_connected": bool(state.get("water_connected", true)),
			"power_out_reason": _out_reason(state, "power"),
			"water_out_reason": _out_reason(state, "water"),
			"people": int(state.get("people", 0)),
			"residents": int(state.get("residents", 0)),
			"jobs": int(state.get("jobs", 0)) + int(state.get("jobs_round_the_clock", 0)),
			"services": (state.get("services", {}) as Dictionary).duplicate(),
			"land_m2": float(state.get("land_m2", 0.0)),
		})
	var public_clusters: Array[Dictionary] = []
	var cluster_names := _service_clusters.keys()
	cluster_names.sort()
	for cluster_name in cluster_names:
		var cluster := _service_clusters[cluster_name] as Dictionary
		var power_meter := _power_meter_states.get(cluster_name, {}) as Dictionary
		var water_meter := _water_meter_states.get(cluster_name, {}) as Dictionary
		var reservoirs_for_cluster := (cluster.get("reservoirs", {}) as Dictionary).keys()
		reservoirs_for_cluster.sort()
		public_clusters.append({
			"name": str(cluster_name),
			"blocks": int(cluster.get("blocks", 0)),
			"power_kw": float(cluster.get("power_kw", 0.0)),
			"water_m3h": float(cluster.get("water_m3h", 0.0)),
			"criticality": int(cluster.get("criticality", 0)),
			"reservoirs": reservoirs_for_cluster,
			"power_meter_kw": float(power_meter.get("reading_kw", 0.0)),
			"water_meter_m3h": float(water_meter.get("reading_m3h", 0.0)),
		})
	return {
		"simulation_hours": _elapsed_seconds * simulation_hours_per_second,
		"power": {"available_kwh": _power_available_kwh, "capacity_kwh": power_capacity_kwh, "percent": _power_available_kwh / power_capacity_kwh * 100.0, "demand_kw": _total_power_demand_kw()},
		"water": {"current_m3": total_water, "capacity_m3": total_capacity, "percent": total_water / total_capacity * 100.0},
		"reservoirs": reservoirs,
		"blocks": public_blocks,
		"service_clusters": public_clusters,
		"power_shed_cluster": _power_shed_cluster,
		"power_shed_block": _power_shed_cluster,
		"water_outage_blocks": _water_outage_blocks.duplicate(),
		"auto_outage_enabled": auto_outage_enabled,
		"crises": _crises.duplicate(),
		"crisis_supply_kw": snappedf(_crisis_supply_kw, 0.1),
		"crisis_shed_sectors": _crisis_shed.keys(),
		"manual_water_clusters": _manual_water_clusters.keys(),
		"manual_power_clusters": _manual_power_clusters.keys(),
		"auto_recharge_enabled": auto_recharge_enabled,
		"seconds_until_recharge": maxf(0.0, _next_recharge_seconds - _elapsed_seconds) if auto_recharge_enabled else -1.0,
	}


func _build_city_hud() -> void:
	var hud := _city.get_node_or_null("CameraControls") as CanvasLayer
	if hud == null or hud.has_node("UtilityMeters"):
		return
	var panel := PanelContainer.new()
	panel.name = "UtilityMeters"
	panel.anchor_left = 0.73
	panel.anchor_top = 0.02
	panel.anchor_right = 0.99
	panel.anchor_bottom = 0.46
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.025, 0.04, 0.06, 0.80)
	style.border_color = Color(0.18, 0.44, 0.62, 0.95)
	style.set_border_width_all(1)
	style.set_corner_radius_all(4)
	panel.add_theme_stylebox_override("panel", style)
	hud.add_child(panel)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 3)
	panel.add_child(box)
	var title := Label.new()
	title.text = "LIVE UTILITIES"
	title.add_theme_font_size_override("font_size", 15)
	title.add_theme_color_override("font_color", Color(0.78, 0.9, 1.0))
	box.add_child(title)
	_hud_power_label = _hud_label("POWER — loading")
	box.add_child(_hud_power_label)
	_hud_power_bar = _hud_bar(Color(1.0, 0.69, 0.20))
	box.add_child(_hud_power_bar)
	_hud_outage_label = _hud_label("SERVICE STATUS — all blocks supplied")
	box.add_child(_hud_outage_label)
	var water_title := _hud_label("WATER STORAGE")
	water_title.add_theme_color_override("font_color", Color(0.32, 0.82, 1.0))
	box.add_child(water_title)
	var reservoir_names := _reservoirs.keys()
	reservoir_names.sort()
	for reservoir_name in reservoir_names:
		var label := _hud_label(str(reservoir_name).replace("Reservoir", ""))
		box.add_child(label)
		var bar := _hud_bar(Color(0.18, 0.66, 1.0))
		box.add_child(bar)
		_hud_water_labels[reservoir_name] = label
		_hud_water_bars[reservoir_name] = bar
	_update_city_hud()


func _hud_label(text_value: String) -> Label:
	var label := Label.new()
	label.text = text_value
	label.add_theme_font_size_override("font_size", 11)
	label.add_theme_color_override("font_color", Color(0.88, 0.93, 0.98))
	return label


func _hud_bar(colour: Color) -> ProgressBar:
	var bar := ProgressBar.new()
	bar.show_percentage = false
	bar.custom_minimum_size = Vector2(0, 11)
	bar.max_value = 100.0
	var fill := StyleBoxFlat.new()
	fill.bg_color = colour
	fill.set_corner_radius_all(2)
	bar.add_theme_stylebox_override("fill", fill)
	return bar


func _update_city_hud() -> void:
	if _hud_power_label == null or _hud_power_bar == null:
		return
	var status := get_utility_status()
	var power := status.power as Dictionary
	_hud_power_label.text = "POWER  %.0f%%  ·  %.0f / %.0f kWh  ·  %.0f kW load" % [float(power.percent), float(power.available_kwh), float(power.capacity_kwh), float(power.demand_kw)]
	_hud_power_bar.value = float(power.percent)
	if _hud_outage_label != null:
		var water_outages := status.get("water_outage_blocks", []) as Array
		var power_shed := str(status.get("power_shed_block", ""))
		if not power_shed.is_empty():
			_hud_outage_label.text = "POWER OUTAGE — %s load-shed (RED)" % power_shed
			_hud_outage_label.add_theme_color_override("font_color", Color(1.0, 0.32, 0.28))
		elif not water_outages.is_empty():
			_hud_outage_label.text = "WATER OUTAGE — %d block(s) cut off (BLUE)" % water_outages.size()
			_hud_outage_label.add_theme_color_override("font_color", Color(0.30, 0.72, 1.0))
		else:
			_hud_outage_label.text = "SERVICE STATUS — all blocks supplied"
			_hud_outage_label.add_theme_color_override("font_color", Color(0.55, 1.0, 0.66))
	for reservoir_value in status.reservoirs:
		var reservoir := reservoir_value as Dictionary
		var name := str(reservoir.name)
		var label := _hud_water_labels.get(name) as Label
		var bar := _hud_water_bars.get(name) as ProgressBar
		if label != null:
			label.text = "%s  %.0f%%  ·  %.0f / %.0f m³" % [name.replace("Reservoir", ""), float(reservoir.percent), float(reservoir.current_m3), float(reservoir.capacity_m3)]
		if bar != null:
			bar.value = float(reservoir.percent)
