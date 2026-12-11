extends SceneTree
## The tag over a followed person's head (name and job): Random Citizen a few times, a screenshot each.
##     godot --path src --script ../tests/shot_follow_tag.gd -- <out dir>


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var out := OS.get_cmdline_user_args()[0] if not OS.get_cmdline_user_args().is_empty() else "/tmp"
	var control_room := (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(control_room)
	for i in 240:
		await process_frame
	var city := control_room.get("_city") as Node3D
	var camera := city.get_node("EstablishingCamera")
	for shot in 3:
		control_room.call("_follow_random_person")
		for i in 90:
			await process_frame
		var tag := camera.get("_name_tag") as Label3D
		var target: Node3D = camera.get("_selected_target")
		print("TAG %d target=%s visible=%s text=%s" % [shot, target.name if target != null else "-", tag != null and tag.visible, (tag.text if tag != null else "-").replace("\n", " | ")])
		root.get_viewport().get_texture().get_image().save_png("%s/tag_%d.png" % [out, shot])
	quit(0)
