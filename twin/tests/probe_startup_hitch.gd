extends SceneTree

## Logs every frame slower than 50 ms during the first seconds of the real city, interleaved with the systems' own prints,
## so the hitch after the boot splash can be traced to what ran in it.
## Pass loading_curtain=1 to run with the loading curtain (AppBranding): hitches seen once it has lifted are what the user
## sees as a freeze, and the probe ends with their count.
## godot --display-driver x11 --path src --script ../tests/probe_startup_hitch.gd -- seconds=40 loading_curtain=1

var _start := 0
var _last := 0
var _seconds := 25.0
var _frames := 0
var _lifted_at := 0
var _visible_hitches := 0

func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("seconds="):
			_seconds = float(arg.get_slice("=", 1))
	change_scene_to_file("res://scenes/City.tscn")

func _process(_delta: float) -> bool:
	var now := Time.get_ticks_msec()
	if _start == 0:
		_start = now
		_last = now
		print("HITCH first frame at %d ms since launch" % now)
		return false
	_frames += 1
	var cost := now - _last
	var branding := root.get_node_or_null("AppBranding")
	var curtain := branding != null and bool(branding.get("curtain_up"))
	if not curtain and _lifted_at == 0:
		_lifted_at = now
		print("HITCH curtain down at t=%.2f s" % ((now - _start) / 1000.0))
	if cost >= 50:
		var seen := _lifted_at > 0 and _last >= _lifted_at
		if seen and cost >= 100:
			_visible_hitches += 1
		print("HITCH t=%.2f s frame=%d %d ms%s" % [(now - _start) / 1000.0, _frames, cost, " (visible)" if seen else " (under curtain)"])
	_last = now
	if now - _start > _seconds * 1000.0:
		print("HITCH done frames=%d, frames of 100 ms or more after the curtain: %d" % [_frames, _visible_hitches])
		quit()
	return false
