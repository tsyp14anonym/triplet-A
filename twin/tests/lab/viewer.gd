extends SceneTree
const Character := preload("res://lab/character.gd")
const Prop := preload("res://lab/prop.gd")
const Interactions := preload("res://lab/interactions.gd")
## Windowed viewer: cycles through every base animation and every prop interaction, with an on-screen name tag.
## Run a single one with --only <tag>[,<tag>...]; start the full order at a tag with --from <tag> (it then plays that tag and everything after it); list the tags with --list.
##   godot --path godot_project --fixed-fps 60 --disable-vsync --resolution 1280x720 -s res://tests/viewer.gd -- [--only tag,tag | --from tag] [--loop] [--list] [--hold 2.5]
## Esc quits. The window opens on the built-in (laptop) display: the screen with the highest DPI, so an HDMI monitor is never picked.
## Override with --screen <index> (Godot screen index, see the SCREENS line printed at start).

# tag -> [kind, argument, actors]. Tags are the flag values; keep them short and descriptive.
const TAGS := {
	"door-locked": ["scn", "door_locked", ["alex"]],
	"door-open": ["scn", "door_open", ["alex"]],
	"door-close": ["scn", "door_close", ["sam"]],
	"chair-sit": ["scn", "chair", ["sam"]],
	"bed-lie": ["scn", "bed", ["alex"]],
	"drawer-item": ["scn", "drawer", ["sam"]],
	"cup-move": ["scn", "cup", ["alex"]],
	"switch-lamp": ["scn", "switch", ["sam"]],
	"crate-carry": ["scn", "crate", ["alex"]],
	"handover-cup": ["scn", "handover", ["alex", "sam"]],
	"switch-contention": ["scn", "slot_contention", ["alex", "sam"]],
	"lever-pull": ["scn", "lever", ["sam"]],
	"bucket-carry": ["scn", "bucket", ["alex"]],
	"pitcher-pour": ["scn", "pitcher", ["sam"]],
	"book-pull": ["scn", "book", ["alex"]],
	"bench-two-sit": ["scn", "bench", ["alex", "sam"]],
	"picnic-cup": ["scn", "picnic", ["alex"]],
	"bin-trash": ["scn", "bin", ["sam"]],
	"lamp-on": ["scn", "lamp", ["alex"]],
	"fire-light": ["scn", "fire", ["alex"]],
	"water-plants": ["scn", "water", ["sam"]],
	"tap-run": ["scn", "tap", ["alex"]],
	"ball-shoot": ["scn", "ball", ["alex"]],
	"flag-raise": ["scn", "flag", ["alex"]],
	"apple-pick": ["scn", "orchard", ["sam"]],
	"bell-ring": ["scn", "bell", ["sam"]],
	"flower-pick": ["scn", "meadow", ["alex"]],
	"pebble-throw": ["scn", "pond", ["alex"]],
	"feed-birds": ["scn", "birds", ["sam"]],
	"chop-wood": ["scn", "wood", ["alex"]],
	"paint-fence": ["scn", "fence", ["alex"]],
	"sweep-street": ["scn", "sweep", ["alex"]],
	"go-fishing": ["scn", "fishing", ["sam"]],
	"hammer-nails": ["scn", "hammer", ["alex"]],
	"saw-plank": ["scn", "saw", ["alex"]],
	"site-crew": ["scn", "crew", ["alex", "sam"]],
	"anim-idle": ["anim", "idle", ["alex", "sam"]],
	"anim-walk": ["anim", "walk", ["alex", "sam"]],
	"anim-run": ["anim", "run", ["alex", "sam"]],
	"anim-turn": ["anim", "turn", ["alex", "sam"]],
	"anim-reach-mid": ["anim", "reach_mid", ["alex", "sam"]],
	"anim-reach-high": ["anim", "reach_high", ["alex", "sam"]],
	"anim-reach-low": ["anim", "reach_low", ["alex", "sam"]],
	"anim-reach-cup": ["anim", "reach_cup", ["alex", "sam"]],
	"anim-reach-table": ["anim", "reach_table", ["alex", "sam"]],
	"anim-pull-door": ["anim", "pull_door", ["alex", "sam"]],
	"anim-sit": ["anim", "sit", ["alex", "sam"]],
	"anim-bed-sit": ["anim", "bed_sit", ["alex", "sam"]],
	"anim-bed-lie": ["anim", "bed_lie", ["alex", "sam"]],
	"anim-crouch-grip": ["anim", "crouch_grip", ["alex", "sam"]],
	"anim-crouch-deep": ["anim", "crouch_deep", ["alex", "sam"]],
	"anim-crouch-hinge": ["anim", "crouch_hinge", ["alex", "sam"]],
	"anim-carry-crate": ["anim", "carry_crate", ["alex", "sam"]],
	"anim-carry-cup": ["anim", "carry_cup", ["alex", "sam"]],
	"anim-give-cup": ["anim", "give_cup", ["alex", "sam"]],
}
# play order (a Dictionary keeps insertion order, but be explicit)
const ORDER := ["anim-idle", "anim-walk", "anim-run", "anim-turn", "anim-reach-mid", "anim-reach-high", "anim-reach-low", "anim-reach-cup",
	"anim-reach-table", "anim-pull-door", "anim-sit", "anim-bed-sit", "anim-bed-lie", "anim-crouch-grip", "anim-crouch-deep",
	"anim-crouch-hinge", "anim-carry-crate", "anim-carry-cup", "anim-give-cup",
	"door-locked", "door-open", "door-close", "chair-sit", "bed-lie", "drawer-item", "cup-move", "switch-lamp", "crate-carry",
	"handover-cup", "switch-contention", "lever-pull", "bucket-carry", "pitcher-pour", "book-pull",
	"bench-two-sit", "picnic-cup", "bin-trash", "lamp-on", "fire-light", "water-plants", "tap-run", "ball-shoot", "flag-raise", "apple-pick", "bell-ring", "flower-pick", "pebble-throw", "feed-birds", "chop-wood", "paint-fence", "sweep-street", "go-fishing", "hammer-nails", "saw-plank", "site-crew"]
const ANIM_SPOT := Vector3(-32.0, 0.0, 5.0)

var w
var I: Interactions
var cam: Camera3D
var label: Label
var sub: Label
var actors: Array = []
var cam_focus := Vector3(-30, 1.0, 5)
var hold := 2.5
var fixed_cam := false          # the site crew is far too spread out to follow: a wide fixed shot instead

func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.has("--list"):
		for t in ORDER:
			print("%-20s %s %s" % [t, TAGS[t][0], TAGS[t][1]])
		quit()
		return
	if args.has("--hold"):
		hold = float(args[args.find("--hold") + 1])
	_place_window(int(args[args.find("--screen") + 1]) if args.has("--screen") else -1)
	var queue: Array = ORDER.duplicate()
	if args.has("--only"):
		queue = []
		for t in String(args[args.find("--only") + 1]).split(",", false):
			if not TAGS.has(t):
				printerr("unknown tag '%s' (use --list)" % t)
				quit(2)
				return
			queue.append(t)
	if args.has("--from"):
		var start := String(args[args.find("--from") + 1])
		if not ORDER.has(start):
			printerr("unknown tag '%s' (use --list)" % start)
			quit(2)
			return
		queue = ORDER.slice(ORDER.find(start))
	var loop := args.has("--loop") or not args.has("--only")
	_hud()
	main(queue, loop)

func _place_window(forced: int) -> void:
	var best := 0
	var best_dpi := -1
	for i in DisplayServer.get_screen_count():
		var d := DisplayServer.screen_get_dpi(i)
		if d > best_dpi:
			best_dpi = d
			best = i
	if forced >= 0 and forced < DisplayServer.get_screen_count():
		best = forced
	print("SCREENS using screen %d of %d (primary is %d)" % [best, DisplayServer.get_screen_count(), DisplayServer.get_primary_screen()])
	DisplayServer.window_set_current_screen(best)
	var sp := DisplayServer.screen_get_position(best)
	var ss := DisplayServer.screen_get_size(best)
	var ws := DisplayServer.window_get_size()
	DisplayServer.window_set_position(sp + (ss - ws) / 2)

func _hud() -> void:
	var layer := CanvasLayer.new()
	root.add_child(layer)
	label = Label.new()
	label.position = Vector2(24, 18)
	label.add_theme_font_size_override("font_size", 34)
	label.add_theme_color_override("font_color", Color(1, 1, 1))
	label.add_theme_color_override("font_outline_color", Color(0, 0, 0))
	label.add_theme_constant_override("outline_size", 8)
	layer.add_child(label)
	sub = Label.new()
	sub.position = Vector2(24, 66)
	sub.add_theme_font_size_override("font_size", 20)
	sub.add_theme_color_override("font_color", Color(0.9, 0.95, 1))
	sub.add_theme_color_override("font_outline_color", Color(0, 0, 0))
	sub.add_theme_constant_override("outline_size", 6)
	layer.add_child(sub)

func _load_world() -> void:
	actors = []
	if w != null:
		w.queue_free()
		await process_frame
	w = load("res://lab/showcase.tscn").instantiate()
	root.add_child(w)
	while not w.ready_done:
		await process_frame
	I = Interactions.new(w)
	if cam == null:
		cam = Camera3D.new()
		cam.fov = 45
		root.add_child(cam)
	cam.make_current()
	for l in w.find_children("*", "Camera3D", true, false):
		if l != cam:
			(l as Camera3D).current = false

func _process(_d: float) -> bool:
	if Input.is_key_pressed(KEY_ESCAPE):
		quit()
	if cam == null or actors.is_empty():
		return false
	if fixed_cam:
		cam.global_position = Vector3(210.0, 4.2, 15.5)
		cam.look_at(Vector3(210.0, 1.0, 0.5))
		return false
	var c := Vector3.ZERO
	for a in actors:
		c += (a as Node3D).global_position
	c /= actors.size()
	cam_focus = cam_focus.lerp(c + Vector3(0, 1.0, 0), 0.06)
	var spread := 0.0
	for a in actors:
		spread = maxf(spread, (a as Node3D).global_position.distance_to(c))
	var back := 3.2 + spread * 1.2
	cam.global_position = cam_focus + Vector3(1.6 + spread * 0.5, 0.7, back)
	cam.look_at(cam_focus + Vector3(0, -0.1, 0))
	var ev := ""
	for a in actors:
		if (a as Character).event_log.size() > 0:
			ev = "%s: %s" % [(a as Character).cname, (a as Character).event_log.back().name]
	if sub != null:
		sub.text = "state: %s    %s" % [(actors[0] as Character).state, ev]
	return false

func main(queue: Array, loop: bool) -> void:
	await _load_world()
	var n := 0
	while true:
		for tag in queue:
			n += 1
			var spec: Array = TAGS[tag]
			actors = []
			for a in spec[2]:
				actors.append(w.alex if a == "alex" else w.sam)
			label.text = "[%s]   %d/%d" % [tag, queue.find(tag) + 1, queue.size()]
			print("VIEW ", tag)
			if spec[0] == "anim":
				await _play_anim(spec[1])
			else:
				await _play_scenario(spec[1])
			await create_timer(1.0).timeout
		if not loop:
			break
		await _load_world()      # fresh world so props are back in their start state
	label.text = "done"
	await create_timer(1.0).timeout
	quit()

func _play_anim(clip: String) -> void:
	var xs := [-0.7, 0.7]
	for i in 2:
		var ch: Character = [w.alex, w.sam][i]
		ch.global_position = ANIM_SPOT + Vector3(xs[i], 0, 0)
		ch.set_yaw(0.0)
		ch.set_state("idle")
	await create_timer(0.6).timeout
	for ch in [w.alex, w.sam]:
		ch.set_state(clip)
	await create_timer(hold + 0.5).timeout
	for ch in [w.alex, w.sam]:
		ch.set_state("idle")

const STATION_OF := {"door_locked": "door", "door_open": "door", "door_close": "door", "chair": "chair", "bed": "bed", "drawer": "drawer", "cup": "cup",
	"switch": "switch", "crate": "crate", "handover": "handover", "slot_contention": "switch", "lever": "lever", "bucket": "bucket", "pitcher": "pitcher",
	"book": "shelf", "bench": "bench", "picnic": "picnic", "bin": "bin", "lamp": "lamp", "fire": "fire", "water": "water", "tap": "tap", "ball": "ball", "flag": "flag", "orchard": "orchard", "bell": "bell", "meadow": "meadow", "pond": "pond", "birds": "birds", "wood": "lumber", "fence": "fence", "sweep": "sweep", "fishing": "fishing", "hammer": "carpentry", "saw": "carpentry", "site": "site", "crew": "site"}

## start both people a few metres from the prop, so running one tag alone does not wait for a walk across the whole world
func _start_near(name: String) -> void:
	var x: float = w.STATIONS[STATION_OF[name]]
	for i in 2:
		var ch: Character = [w.alex, w.sam][i]
		if absf(ch.global_position.x - x) > 12.0:
			ch.global_position = Vector3(x - 3.0 + i * 1.2, 0, w.LANE_Z + i * 1.0)
			ch.set_yaw(PI)
			ch.set_state("idle")

func _play_scenario(name: String) -> void:
	_start_near(name)
	var door: Prop = w.props["door"]
	match name:
		"door_locked":
			door.state.set_v("locked", true)
			await I.door_try(w.alex, door, false)
			door.state.set_v("locked", false)
		"door_open": await I.door_try(w.alex, door, true)
		"door_close":
			if door.state.get_v("door_angle") == 0.0:       # nothing to close when this tag runs alone: open it first, unseen
				door.state.set_v("door_angle", 90.0)
			await I.door_close(w.sam, door)
		"chair": await I.chair(w.sam, w.props["chair"])
		"bed": await I.bed(w.alex, w.props["bed"])
		"drawer": await I.drawer(w.sam, w.props["drawer"])
		"cup": await I.cup(w.alex, w.props["cup"])
		"switch": await I.light_switch(w.sam, w.props["switch"], true)
		"crate": await I.crate(w.alex, w.props["crate"])
		"handover": await I.handover(w.alex, w.sam, w.props["handover"])
		"slot_contention":
			var p: Prop = w.props["switch"]
			await I.par([
				func(): await I.light_switch(w.alex, p, false, "slot_contention"),
				func():
					await w.sam.wait(1.2)
					await I.light_switch(w.sam, p, true, "slot_contention")])
		"lever": await I.lever(w.sam, w.props["lever"])
		"bucket": await I.bucket(w.alex, w.props["bucket"])
		"pitcher": await I.pitcher(w.sam, w.props["pitcher"])
		"book": await I.book(w.alex, w.props["shelf"])
		"bench":
			await I.par([
				func(): await I.bench_sit(w.alex, w.props["bench"], "L", "bench"),
				func():
					await w.sam.wait(1.5)
					await I.bench_sit(w.sam, w.props["bench"], "R", "bench")])
		"picnic": await I.cup(w.alex, w.props["picnic"], "picnic")
		"bin": await I.bin_trash(w.sam, w.props["bin"])
		"lamp": await I.light_switch(w.alex, w.props["lamp"], true, "lamp")
		"fire": await I.fire_light(w.alex, w.props["fire"])
		"water": await I.water_plants(w.sam, w.props["water"])
		"tap": await I.tap_run(w.alex, w.props["tap"])
		"ball": await I.ball_shoot(w.alex, w.props["ball"])
		"flag": await I.flagpole(w.alex, w.props["flag"])
		"orchard": await I.orchard(w.sam, w.props["orchard"])
		"bell": await I.bell_ring(w.sam, w.props["bell"])
		"meadow": await I.meadow_flower(w.alex, w.props["meadow"])
		"pond": await I.pond_pebble(w.alex, w.props["pond"])
		"birds": await I.feed_birds(w.sam, w.props["birds"])
		"wood": await I.chop_wood(w.alex, w.props["lumber"])
		"fence": await I.paint_fence(w.alex, w.props["fence"])
		"sweep": await I.sweep_street(w.alex, w.props["sweep"])
		"fishing": await I.fish_pond(w.sam, w.props["fishing"])
		"hammer": await I.hammer_nails(w.alex, w.props["carpentry"])
		"saw": await I.saw_plank(w.alex, w.props["carpentry"])
		"crew":
			await I.site_crew_setup()
			actors = w.all_chars()
			fixed_cam = true
			await I.site_crew()
			fixed_cam = false
