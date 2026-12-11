extends SceneTree

## Builds the stored map (see scripts/startup_cache.gd): opens the control room exactly as the launcher does, with every stored answer
## computed afresh, waits until the city has settled (world sanitizer, job stations, lab sites and bodies, static batching) and
## writes cache/bake_manifest.json. The launcher runs this before the city starts whenever the map or a script that computes part of
## it has changed; run it by hand after changing the map:
##     godot --headless --path src --script ../tools/bake_map.gd

const StartupCache := preload("res://scripts/startup_cache.gd")
const TIMEOUT_MSEC := 600000

var _replay := false

func _initialize() -> void:
	# First every stored answer is computed afresh; then a second, separate process opens the city exactly as a launch does, replaying
	# them: what is worked out from the replayed world (the sanitizer reads where the replayed stations put their props) is stored as
	# a launch will look it up. The replay must be a fresh process: statics left over from the first city change what the second
	# one computes.
	_replay = OS.get_cmdline_user_args().has("replay")
	StartupCache.rebuild = not _replay
	change_scene_to_file("res://scenes/ControlRoom.tscn")
	call_deferred("_run")

func _run() -> void:
	var started := Time.get_ticks_msec()
	if not await _settle(started):
		return
	if not _replay:
		var output: Array = []
		var code := OS.execute(OS.get_executable_path(), ["--headless", "--path", ProjectSettings.globalize_path("res://"), "--script", ProjectSettings.globalize_path("res://../tools/bake_map.gd"), "--", "replay"], output, true)
		print("BAKE replay pass finished (%d)" % code)
		if code != 0:
			printerr("BAKE the replay pass failed")
			quit(1)
			return
		StartupCache.write_manifest()
		print("BAKE stored map built in %d ms from %d map files and %d scripts" % [Time.get_ticks_msec() - started, StartupCache.map_files().size(), StartupCache.sources.size()])
	quit(0)

func _settle(started: int) -> bool:
	## Waits until the open city has done all its start-up work.
	var batcher: Node = null
	var npc: Node = null
	while Time.get_ticks_msec() - started < TIMEOUT_MSEC:
		await process_frame
		if batcher == null or not is_instance_valid(batcher):
			batcher = get_first_node_in_group(&"static_mesh_batcher")
		if npc == null or not is_instance_valid(npc):
			npc = null
			for node in root.find_children("NpcAi", "", true, false):
				npc = node
		var lab: Node = npc.get("_lab") if npc != null else null
		if batcher != null and bool(batcher.get("done")) and (lab == null or bool(lab.get("ready_to_perform"))):
			for unused in 30:
				await process_frame
			return true
	printerr("BAKE the city did not settle within %d s" % (TIMEOUT_MSEC / 1000))
	quit(1)
	return false
