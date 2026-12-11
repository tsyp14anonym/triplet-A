extends SceneTree

## The threaded merge of the static batcher: same vertices as SurfaceTool.append_from, same normals for a rotated instance,
## and for a non-uniformly scaled one the true surface normal (SurfaceTool does not give that one); a mirrored instance (negative
## scale) keeps its faces turned outwards, as the engine draws it unbatched.

func _init() -> void:
	var box := BoxMesh.new()
	var sphere := SphereMesh.new()
	var skewed := Transform3D(Basis.from_euler(Vector3(0.3, 1.1, -0.4)).scaled(Vector3(2, 0.5, 3)), Vector3(5, 1, -7))
	var turned := Transform3D(Basis.from_euler(Vector3(0, 2.0, 0)), Vector3(-3, 0, 9))
	var tool := SurfaceTool.new()
	tool.append_from(box, 0, skewed)
	tool.append_from(sphere, 0, turned)
	var reference := tool.commit().surface_get_arrays(0)
	var merged: Array = (load("res://scripts/static_mesh_batcher.gd") as GDScript).call("_merge_arrays", [[box.surface_get_arrays(0), skewed], [sphere.surface_get_arrays(0), turned]])
	var a := reference[Mesh.ARRAY_VERTEX] as PackedVector3Array
	var b := merged[Mesh.ARRAY_VERTEX] as PackedVector3Array
	var na := reference[Mesh.ARRAY_NORMAL] as PackedVector3Array
	var nb := merged[Mesh.ARRAY_NORMAL] as PackedVector3Array
	var ia := reference[Mesh.ARRAY_INDEX] as PackedInt32Array
	var ib := merged[Mesh.ARRAY_INDEX] as PackedInt32Array
	var failures := 0
	if a.size() != b.size() or ia.size() != ib.size():
		printerr("FAIL sizes %d/%d, %d/%d" % [a.size(), b.size(), ia.size(), ib.size()])
		failures += 1
	else:
		var box_indices := (box.surface_get_arrays(0)[Mesh.ARRAY_INDEX] as PackedInt32Array).size()
		for k in ib.size():
			if a[ia[k]].distance_to(b[ib[k]]) > 0.001:
				failures += 1
				printerr("FAIL vertex differs at index ", k)
				break
			if k >= box_indices and na[ia[k]].distance_to(nb[ib[k]]) > 0.01:
				failures += 1
				printerr("FAIL rotated normal differs at index ", k)
				break
		for k in range(0, box_indices, 3):
			var face := (b[ib[k + 1]] - b[ib[k]]).cross(b[ib[k + 2]] - b[ib[k]]).normalized()
			if absf(face.dot(nb[ib[k]])) < 0.999:
				failures += 1
				printerr("FAIL scaled normal is not the face normal at ", k)
				break
	var source := box.surface_get_arrays(0)
	var sv := source[Mesh.ARRAY_VERTEX] as PackedVector3Array
	var sn := source[Mesh.ARRAY_NORMAL] as PackedVector3Array
	var si := source[Mesh.ARRAY_INDEX] as PackedInt32Array
	var mirrored := Transform3D(Basis.from_euler(Vector3(1.57, 0.2, 0)).scaled(Vector3(-60, -60, -60)), Vector3(4, 0, 2))
	var flipped: Array = (load("res://scripts/static_mesh_batcher.gd") as GDScript).call("_merge_arrays", [[source, mirrored]])
	var mv := flipped[Mesh.ARRAY_VERTEX] as PackedVector3Array
	var mn := flipped[Mesh.ARRAY_NORMAL] as PackedVector3Array
	var mi := flipped[Mesh.ARRAY_INDEX] as PackedInt32Array
	for k in range(0, si.size(), 3):
		var own := (sv[si[k + 1]] - sv[si[k]]).cross(sv[si[k + 2]] - sv[si[k]]).dot(sn[si[k]]) > 0.0
		var baked := (mv[mi[k + 1]] - mv[mi[k]]).cross(mv[mi[k + 2]] - mv[mi[k]]).dot(mn[mi[k]]) > 0.0
		if own != baked:
			failures += 1
			printerr("FAIL mirrored instance turned a face inwards at ", k)
			break
	print("test_static_batcher_merge: ", "OK" if failures == 0 else "FAILED")
	quit(failures)
