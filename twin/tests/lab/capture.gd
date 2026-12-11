extends SceneTree
const Character := preload("res://lab/character.gd")
const Interactions := preload("res://lab/interactions.gd")
## Renders labelled phase screenshots (3 cameras, 1280x720) for chosen interactions.
## DISPLAY=:0 godot --path godot_project --fixed-fps 60 --resolution 1280x720 -s res://tests/capture.gd -- <out_dir> door chair ...
var w
var I: Interactions
var out := ""
var vps := {}
var cams := {}
var counter := 0
const KEY := {"door": "door", "door_locked": "door", "door_close": "door", "chair": "chair", "bed": "bed", "drawer": "drawer", "cup": "cup", "switch": "switch", "switch_contention": "switch", "slot_contention": "switch", "switch_off": "switch", "crate": "crate", "handover": "handover", "lever": "lever", "bucket": "bucket", "pitcher": "pitcher", "book": "shelf", "bench": "bench", "picnic": "picnic", "bin": "bin", "lamp": "lamp", "fire": "fire", "water": "water", "tap": "tap", "ball": "ball", "flag": "flag", "orchard": "orchard", "bell": "bell", "meadow": "meadow", "pond": "pond", "birds": "birds", "wood": "lumber", "fence": "fence", "sweep": "sweep", "fishing": "fishing", "hammer": "carpentry", "saw": "carpentry", "site": "site", "crew": "site"}

func _initialize():
	w = load("res://lab/showcase.tscn").instantiate()
	root.add_child(w)
	main()

func make_cam(n: String) -> void:
	var vp := SubViewport.new()
	vp.size = Vector2i(1280, 720)
	vp.render_target_update_mode = SubViewport.UPDATE_DISABLED
	var c := Camera3D.new()
	c.fov = 50
	vp.add_child(c)
	root.add_child(vp)
	vps[n] = vp
	cams[n] = c

func shot(ch: Character, interaction: String, label: String) -> void:
	counter += 1
	var key: String = KEY.get(interaction, "door")
	var prop: Node3D = w.props[key]
	var focus := (prop.global_position + ch.global_position) * 0.5 + Vector3(0, 0.9, 0)
	if interaction == "handover":
		focus = Vector3(w.STATIONS["handover"], 0.9, 2.7)
	var span: float = clampf(prop.global_position.distance_to(ch.global_position), 1.0, 5.0)
	var d := 2.6 + span * 0.7
	if interaction == "crew":
		focus = Vector3(210.0, 1.0, 1.5)
		d = 14.0
	cams["front"].look_at_from_position(focus + Vector3(d * 0.6, 0.7 + d * 0.2, d), focus)
	cams["side"].look_at_from_position(focus + Vector3(d * 1.1, 0.5, 0.2), focus)
	cams["top"].look_at_from_position(focus + Vector3(0, d * 1.5 + 1.0, 0.01), focus, Vector3(0, 0, -1))
	var ht: Vector3 = ch.tip("hand_R")
	print("HANDERR %s %s R=%.3f L=%.3f" % [interaction, label, ch.tip_error("hand_R"), ch.tip_error("hand_L")])
	cams["hand"].look_at_from_position(ht + Vector3(0.35, 0.25, 0.5), ht)
	for n in vps:
		vps[n].render_target_update_mode = SubViewport.UPDATE_ONCE
	for i in 3:
		await process_frame
	await RenderingServer.frame_post_draw
	for n in vps:
		var img: Image = vps[n].get_texture().get_image()
		var dir := "%s/%s" % [out, interaction]
		DirAccess.make_dir_recursive_absolute(dir)
		img.save_png("%s/%02d_%s_%s_%s.png" % [dir, counter, ch.cname, label, n])

func main():
	var args := OS.get_cmdline_user_args()
	out = args[0]
	while not w.ready_done:
		await process_frame
	for n in ["front", "side", "top", "hand"]:
		make_cam(n)
	I = Interactions.new(w)
	var timeline := args.has("--timeline")
	w.hook = (func(_a, _b, _c): pass) if timeline else shot
	for name in args.slice(1):
		if name == "--timeline":
			continue
		counter = 0
		if timeline:
			running = true
			_tl(name)
		match name:
			"door_locked":
				w.props["door"].state.set_v("locked", true)
				await I.door_try(w.alex, w.props["door"], false)
				w.props["door"].state.set_v("locked", false)
			"door":
				await I.door_try(w.alex, w.props["door"], true)
				await I.door_close(w.sam, w.props["door"])
			"chair": await I.chair(w.sam, w.props["chair"])
			"bed": await I.bed(w.alex, w.props["bed"])
			"drawer": await I.drawer(w.sam, w.props["drawer"])
			"cup": await I.cup(w.alex, w.props["cup"])
			"switch": await I.light_switch(w.sam, w.props["switch"])
			"crate": await I.crate(w.alex, w.props["crate"])
			"handover": await I.handover(w.alex, w.sam, w.props["handover"])
			"lever": await I.lever(w.sam, w.props["lever"])
			"bucket": await I.bucket(w.alex, w.props["bucket"])
			"pitcher": await I.pitcher(w.sam, w.props["pitcher"])
			"book": await I.book(w.alex, w.props["shelf"])
			"bench":
				near("bench")
				await I.par([
					func(): await I.bench_sit(w.alex, w.props["bench"], "L", "bench"),
					func():
						await w.sam.wait(1.5)
						await I.bench_sit(w.sam, w.props["bench"], "R", "bench")])
			"picnic": near("picnic"); await I.cup(w.alex, w.props["picnic"], "picnic")
			"bin": near("bin"); await I.bin_trash(w.sam, w.props["bin"])
			"lamp": near("lamp"); await I.light_switch(w.alex, w.props["lamp"], true, "lamp")
			"fire": near("fire"); await I.fire_light(w.alex, w.props["fire"])
			"water": near("water"); await I.water_plants(w.sam, w.props["water"])
			"tap": near("tap"); await I.tap_run(w.alex, w.props["tap"])
			"ball": near("ball"); await I.ball_shoot(w.alex, w.props["ball"])
			"flag": near("flag"); await I.flagpole(w.alex, w.props["flag"])
			"orchard": near("orchard"); await I.orchard(w.sam, w.props["orchard"])
			"bell": near("bell"); await I.bell_ring(w.sam, w.props["bell"])
			"meadow": near("meadow"); await I.meadow_flower(w.alex, w.props["meadow"])
			"pond": near("pond"); await I.pond_pebble(w.alex, w.props["pond"])
			"birds": near("birds"); await I.feed_birds(w.sam, w.props["birds"])
			"wood": near("lumber"); await I.chop_wood(w.alex, w.props["lumber"])
			"fence": near("fence"); await I.paint_fence(w.alex, w.props["fence"])
			"sweep": near("sweep"); await I.sweep_street(w.alex, w.props["sweep"])
			"fishing": near("fishing"); await I.fish_pond(w.sam, w.props["fishing"])
			"hammer": near("carpentry"); await I.hammer_nails(w.alex, w.props["carpentry"])
			"saw": near("carpentry"); await I.saw_plank(w.alex, w.props["carpentry"])
			"crew": await I.site_crew()
			"slot_contention":
				await I.par([
					func(): await I.light_switch(w.alex, w.props["switch"], false, "slot_contention"),
					func():
						await w.sam.wait(1.2)
						await I.light_switch(w.sam, w.props["switch"], true, "slot_contention")])
	running = false
	quit()

var running := false
## --timeline: a still every 0.75 s of the run instead of the phase stills
func _tl(name: String) -> void:
	var who: Character = w.sam if name in ["fishing", "birds", "orchard", "bell", "pitcher", "bin", "water", "drawer", "chair", "lever", "switch"] else w.alex
	while running:
		for i in 45:
			await process_frame
		if running:
			await shot(who, name, "t")

func near(key: String) -> void:
	var x: float = w.STATIONS[key]
	for i in 2:
		var ch: Character = [w.alex, w.sam][i]
		ch.global_position = Vector3(x - 3.0 + i * 1.2, 0, w.LANE_Z + i)
		ch.set_yaw(PI)
		ch.set_state("idle")
