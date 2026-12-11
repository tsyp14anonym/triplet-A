extends SceneTree

## Does the control room get slower the longer it runs? Mean frame time, node/draw/object counts and memory every 30 s for a while.
##     godot --display-driver x11 --path src --script tests/experiment_drift.gd -- minutes=6   (live SUMO bridge on the CITY_SUMO_* ports)

func _init() -> void:
	call_deferred("_run")

func _run() -> void:
	var minutes := 6.0
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("minutes="):
			minutes = float(argument.substr(8))
	var room := (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(room)
	await create_timer(20.0, true, false, true).timeout
	var started := Time.get_ticks_msec()
	var last := Time.get_ticks_usec()
	while Time.get_ticks_msec() - started < minutes * 60000.0:
		var total := 0.0
		var count := 0
		var window_start := Time.get_ticks_msec()
		while Time.get_ticks_msec() - window_start < 30000.0:
			await process_frame
			var now := Time.get_ticks_usec()
			total += float(now - last) / 1000.0
			last = now
			count += 1
		print("DRIFT t=%3.0fs mean=%.1fms fps=%.0f nodes=%d objects=%d draws=%d primitives=%.2fM vram=%.0fMB static_mem=%.0fMB orphans=%d" % [
			(Time.get_ticks_msec() - started) / 1000.0, total / count, 1000.0 * count / total,
			int(Performance.get_monitor(Performance.OBJECT_NODE_COUNT)), int(Performance.get_monitor(Performance.OBJECT_COUNT)),
			int(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME)), Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME) / 1.0e6,
			Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED) / 1048576.0, Performance.get_monitor(Performance.MEMORY_STATIC) / 1048576.0,
			int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))])
	print("DRIFT_DONE")
	quit()
