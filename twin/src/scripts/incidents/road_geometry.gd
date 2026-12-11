extends RefCounted

## Exact mapping between SUMO's street network (sumo/city_map.json, see NetMap) and Godot world space.
##
## An "edge" here is a dictionary describing one directed street. For a straight street (``straight`` true) it is a
## complete frame: ``start`` is the road centre line at lane position 0, ``direction`` the unit travel direction and
## ``right`` the kerb side (the true right of travel), so ``start + direction * s`` is the centre line and
## ``+ right * offset`` is a point that far toward the kerb. Scenes, depots, car parks and bins are only laid out on
## straight streets. For a curved street the same functions follow the real centre line.
##
## Lane position 0 is where the street's lane starts at the junction before it, exactly SUMO's lane position.

const LANE_WIDTH := 4.5
## Distance of a carriageway's kerb from the road centre line when the street gives no width.
const KERB_OFFSET := 5.75
## Lane positions start at the junction edge: there is no junction box to skip.
const JUNCTION_HALF := 0.0
## Citizens walk a band this far off the centre line, measured past the kerb.
const WALK_BAND_MIN := 7.6
const WALK_BAND_MAX := 9.6


static func net() -> NetMap:
	return NetMap.get_map()


static func junction_position(node_id: String) -> Vector3:
	return net().node_position(node_id)


static func parse_edge(edge_id: String) -> Dictionary:
	var map := net()
	var street_data := map.street(edge_id)
	if street_data.is_empty():
		return {}
	var length := float(street_data.len)
	var direction := map.direction(street_data, length * 0.5)
	var right := NetMap.kerb_normal(direction)
	var lane_offset := lane_offset_of(street_data)
	var start := map.point(street_data, 0.0) - NetMap.kerb_normal(map.direction(street_data, 0.0)) * lane_offset
	var finish := map.point(street_data, length) - NetMap.kerb_normal(map.direction(street_data, length)) * lane_offset
	if bool(street_data.straight):
		direction = (finish - start).normalized()
		right = NetMap.kerb_normal(direction)
	return {
		"id": edge_id, "start": start, "end": finish, "direction": direction, "right": right,
		"from": str(street_data["from"]), "to": str(street_data["to"]), "reverse": str(street_data.rev),
		"length": length, "width": float(street_data.width), "kerb": kerb_offset_of(street_data),
		"lane_offset": lane_offset, "straight": bool(street_data.straight), "kind": str(street_data.kind),
		"street": street_data,
	}


static func lane_offset_of(street_data: Dictionary) -> float:
	## Distance from the road centre line to the lane centre: half a lane on a two-way street, none on a one-way one.
	return float(street_data.width) * 0.5 if str(street_data.rev) != "" else 0.0


static func kerb_offset_of(street_data: Dictionary) -> float:
	## Distance from the road centre line to the kerb: a lane and a shoulder on its kerb side.
	return lane_offset_of(street_data) + float(street_data.width) * 0.5 + SHOULDER


const SHOULDER := 1.25


static func lane_length(edge: Dictionary) -> float:
	return float(edge.get("length", 0.0))


static func right_of(direction: Vector3) -> Vector3:
	## The lane side (true right of travel) of a direction.
	return NetMap.kerb_normal(direction)


static func direction_at(edge: Dictionary, lane_position: float) -> Vector3:
	return net().direction(edge.street as Dictionary, lane_position)


static func centreline_point(edge: Dictionary, lane_position: float) -> Vector3:
	var map := net()
	var street_data: Dictionary = edge.street
	return map.point(street_data, lane_position) - NetMap.kerb_normal(map.direction(street_data, lane_position)) * float(edge.lane_offset)


static func lane_point(edge: Dictionary, lane_position: float, extra_lateral := 0.0) -> Vector3:
	## Centre of the edge's driving lane, optionally shifted toward the kerb.
	return net().point(edge.street as Dictionary, lane_position, extra_lateral)


static func side_point(edge: Dictionary, lane_position: float, offset_from_centreline: float) -> Vector3:
	return centreline_point(edge, lane_position) + right_at(edge, lane_position) * offset_from_centreline


static func right_at(edge: Dictionary, lane_position: float) -> Vector3:
	return NetMap.kerb_normal(direction_at(edge, lane_position))


static func yaw_of(direction: Vector3) -> float:
	return atan2(direction.x, direction.z)


static func lane_position_of(edge: Dictionary, point: Vector3) -> float:
	return net().project(edge.street as Dictionary, point).x


static func lateral_of(edge: Dictionary, point: Vector3) -> float:
	## Distance toward the kerb from the lane centre.
	return net().project(edge.street as Dictionary, point).y


static func is_core_block_road(edge: Dictionary) -> bool:
	## Streets where citizens walk: everything inside the city except the border gates.
	var mid := centreline_point(edge, float(edge.length) * 0.5)
	return net().border_distance(mid) > 60.0
