extends RefCounted
## Building blocks for the things the city's work sites are made of: a box standing on the real ground at a point of a site's own frame
## (+Z towards the front, +X to the side, turned to the site's yaw), pieces taken from the lab's site scene, and the oriented solids
## the physics guard keeps people out of.

const Ground := preload("res://lab/ground.gd")
const SITE_SCENE := preload("res://lab/props/site_scene.glb")

static var _materials := {}


## A flat-coloured material, made once.
static func material(name: String, colour: Color, rough := 0.9, metal := 0.0, texture: Texture2D = null) -> StandardMaterial3D:
	if _materials.has(name):
		return _materials[name]
	var m := StandardMaterial3D.new()
	m.albedo_color = colour
	m.roughness = rough
	m.metallic = metal
	if texture != null:
		m.albedo_texture = texture
		m.uv1_triplanar = true
		m.uv1_scale = Vector3(0.4, 0.4, 0.4)
	_materials[name] = m
	return m


static func world_of(origin: Vector3, yaw: float, local: Vector3) -> Vector3:
	var turned := Vector3(local.x, 0.0, local.z).rotated(Vector3.UP, yaw)
	var x := origin.x + turned.x
	var z := origin.z + turned.z
	return Vector3(x, Ground.surface(x, z) + local.y, z)


## A box whose base stands at `local` (y = height of its base above the ground), `size` = (side, up, front), turned `local_yaw` more than
## the site and tilted `tilt` about its own side axis (a lean-to roof).
static func box(parent: Node3D, origin: Vector3, yaw: float, local: Vector3, size: Vector3, mat: Material, local_yaw := 0.0, tilt := 0.0) -> MeshInstance3D:
	var instance := MeshInstance3D.new()
	var mesh := BoxMesh.new()
	mesh.size = size
	instance.mesh = mesh
	instance.material_override = mat
	parent.add_child(instance)
	var base := world_of(origin, yaw, local)
	instance.global_position = base + Vector3(0.0, size.y * 0.5, 0.0)
	instance.rotation = Vector3(tilt, yaw + local_yaw, 0.0)
	return instance


## A solid for the guard: the footprint half-sizes (side, front) at a site-frame point.
static func solid(solids: Array, origin: Vector3, yaw: float, local: Vector2, half: Vector2, local_yaw := 0.0) -> void:
	var turned := Vector3(local.x, 0.0, local.y).rotated(Vector3.UP, yaw)
	solids.append({"centre": Vector2(origin.x + turned.x, origin.z + turned.z), "half": half, "yaw": yaw + local_yaw, "top": 1.2})


## One named piece of the lab's site scene (a tool cart, a ladder, barrels...) standing at a site-frame point, turned `local_yaw`.
static func scene_part(parent: Node3D, origin: Vector3, yaw: float, part_name: String, local: Vector3, local_yaw := 0.0) -> Node3D:
	var scene := SITE_SCENE.instantiate() as Node3D
	var piece := scene.find_child(part_name, true, false) as Node3D
	if piece == null:
		scene.queue_free()
		return null
	piece.get_parent().remove_child(piece)
	scene.free()
	parent.add_child(piece)
	piece.global_position = world_of(origin, yaw, local)
	piece.rotation = Vector3(0.0, yaw + local_yaw, 0.0)
	return piece
