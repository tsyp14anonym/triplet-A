extends SceneTree
## A walk cycle as a filmstrip: the character walks along a lane and a side camera records 12 frames, a tenth of a second apart.
##     godot --display-driver x11 --fixed-fps 60 --resolution 1280x720 --path src --script ../tests/lab/render_walk.gd -- <out_dir> [avatar]
const Character := preload("res://lab/character.gd")

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var args := OS.get_cmdline_user_args()
	var out: String = args[0] if args.size() > 0 else "/tmp/walk"
	DirAccess.make_dir_recursive_absolute(out)
	var w = load("res://lab/showcase.tscn").instantiate()
	root.add_child(w)
	while not w.ready_done:
		await process_frame
	var ch: Character = w.alex
	if args.size() > 1:
		ch.queue_free()
		ch = Character.new()
		ch.cname = args[1]
		w.add_child(ch)
		for i in 4:
			await process_frame
	ch.global_position = Vector3(-10.0, 0.0, 6.0)
	ch.set_yaw(PI / 2)
	var camera := Camera3D.new()
	camera.fov = 40.0
	root.add_child(camera)
	camera.make_current()
	var walker := func() -> void: await ch.walk_to(Vector3(40.0, 0.0, 6.0))
	walker.call()
	await ch.wait(2.0)
	for frame in 12:
		var at := ch.global_position + Vector3(0, 0.95, 0)
		camera.look_at_from_position(at + Vector3(0.0, 0.2, 4.2), at)
		await process_frame
		await RenderingServer.frame_post_draw
		root.get_viewport().get_texture().get_image().save_png("%s/walk_%02d.png" % [out, frame])
		await ch.wait(0.1)
	print("WALK speed anim_scale=", ch.tree.get("parameters/TS/scale"), " natural=", ch.walk_natural)
	quit()
