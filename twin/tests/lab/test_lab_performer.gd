extends SceneTree
## A city avatar (the FBX the citizens use) does a lab job through the performer: swapped for its lab body, walks the path,
## does the job at the site, walks back and is swapped in again.
##     godot --headless --fixed-fps 60 --path src --script ../tests/lab/test_lab_performer.gd

const LabPerformer := preload("res://lab/lab_performer.gd")

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var holder := Node3D.new()
	root.add_child(holder)
	var floor_body := StaticBody3D.new()
	holder.add_child(floor_body)
	var person := (load("res://assets/rocketbox/Construction_Male_01/Export/Construction_Male_01.fbx") as PackedScene).instantiate() as Node3D
	holder.add_child(person)
	person.global_position = Vector3(-14.0, 0.16, 12.0)
	var performer := LabPerformer.new()
	holder.add_child(performer)
	var site := {"type": "wood_yard", "origin": Vector3(0, 0, 0), "lane": Vector3(0, 0, 5.2), "curb": Vector3(-14, 0, 12), "ground": 0.0}
	performer.setup_with(holder, {"wood_yard_1": site})
	var failures := 0
	var started := Time.get_ticks_msec()
	var frames := Engine.get_process_frames()
	var phases: Array = []
	performer.world.hook = func(_ch, _label, step: String) -> void: phases.append(step)
	await performer.perform(person, "chop_wood", "wood_yard_1")
	print("job took %.1f simulated seconds, phases: %s" % [float(Engine.get_process_frames() - frames) / 60.0, ", ".join(PackedStringArray(phases))])
	if Engine.get_process_frames() - frames < 600 or not ("effect_end" in phases):
		failures += 1
		print("FAIL: the job did not run to the end")
	print("performed in %d ms; person visible=%s at %s" % [Time.get_ticks_msec() - started, person.visible, person.global_position])
	if not person.visible:
		failures += 1
		print("FAIL: citizen body not restored")
	var back := Vector2(person.global_position.x, person.global_position.z).distance_to(Vector2(-14, 12))
	if back > 1.0:
		failures += 1
		print("FAIL: citizen not back at the pavement spot (", back, " m)")
	var prop: Node3D = performer.world.props["wood_yard_1:lumber"]
	print("prop renewed: ", is_instance_valid(prop))
	print("LAB PERFORMER TEST ", "PASSED" if failures == 0 else "FAILED")
	quit(1 if failures > 0 else 0)
