extends SceneTree
const Interactions := preload("res://lab/interactions.gd")
# godot --headless --fixed-fps 60 --path godot_project -s res://tests/run_one.gd -- door
var w
var I: Interactions
func _initialize():
	w = load("res://lab/showcase.tscn").instantiate()
	root.add_child(w)
	main()
func main():
	while not w.ready_done: await process_frame
	I = Interactions.new(w)
	var which = OS.get_cmdline_user_args()[0]
	var t0 = Time.get_ticks_msec()
	match which:
		"door_locked":
			w.props["door"].state.set_v("locked", true)
			var ok = await I.door_try(w.alex, w.props["door"], false)
			print("RESULT door_locked ok=", ok)
		"door":
			var ok = await I.door_try(w.alex, w.props["door"], true)
			print("RESULT door open ok=", ok, " state ", w.props["door"].state.values)
			await I.door_close(w.sam, w.props["door"])
			print("RESULT door closed ", w.props["door"].state.values)
		"chair": await I.chair(w.sam, w.props["chair"]); print("RESULT chair ", w.props["chair"].state.values)
		"bed": await I.bed(w.alex, w.props["bed"]); print("RESULT bed ", w.props["bed"].state.values)
		"drawer": await I.drawer(w.sam, w.props["drawer"]); print("RESULT drawer ", w.props["drawer"].state.values)
		"cup": await I.cup(w.alex, w.props["cup"]); print("RESULT cup ", w.props["cup"].state.values, " pos ", w.props["cup"].parts["Cup"].global_position)
		"switch": await I.light_switch(w.sam, w.props["switch"]); print("RESULT switch ", w.props["switch"].state.values)
		"crate": await I.crate(w.alex, w.props["crate"]); print("RESULT crate ", w.props["crate"].state.values, " pos ", w.props["crate"].parts["Crate"].global_position)
		"handover": await I.handover(w.alex, w.sam, w.props["handover"]); print("RESULT handover ", w.props["handover"].state.values)
	print("sim ms ", Time.get_ticks_msec() - t0)
	for ch in [w.alex, w.sam]:
		print("EVENTS ", ch.cname, " ", ch.event_log.map(func(e): return "%s@%.1f" % [e.name, e.t]))
	quit()
