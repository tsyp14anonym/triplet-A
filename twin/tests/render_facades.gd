extends SceneTree

## A row of procedural buildings (shaders/facade.gdshader) in daylight and at night, to judge the facade look in isolation.
## godot --display-driver x11 --path src --script ../tests/render_facades.gd

func _init() -> void:
	call_deferred("_run")

func _make_env() -> Environment:
	var noise := FastNoiseLite.new()
	noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	noise.frequency = 0.012
	noise.fractal_octaves = 4
	var texture := NoiseTexture2D.new()
	texture.noise = noise
	texture.width = 512
	texture.height = 512
	texture.seamless = true
	var sky_material := ShaderMaterial.new()
	sky_material.shader = load("res://shaders/city_sky.gdshader") as Shader
	sky_material.set_shader_parameter("cloud_noise", texture)
	var sky := Sky.new()
	sky.sky_material = sky_material
	var env := Environment.new()
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	env.tonemap_mode = Environment.TONE_MAPPER_ACES
	env.ssao_enabled = true
	env.ssao_radius = 2.0
	env.ssao_intensity = 1.4
	env.adjustment_enabled = true
	env.adjustment_saturation = 1.04
	return env

func _run() -> void:
	root.size = Vector2i(1700, 800)
	var night := 0.0
	var args := OS.get_cmdline_user_args()
	if args.size() > 0:
		night = float(args[0])
	RenderingServer.global_shader_parameter_set(&"city_night_factor", night)
	var world := Node3D.new()
	root.add_child(world)
	var we := WorldEnvironment.new()
	we.environment = _make_env()
	world.add_child(we)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-48.0, -35.0, 0.0)
	sun.light_color = Color(1.0, 0.96, 0.9)
	sun.light_energy = 1.25 * (1.0 - night)
	sun.shadow_enabled = true
	world.add_child(sun)
	var ground := MeshInstance3D.new()
	var plane := PlaneMesh.new()
	plane.size = Vector2(400, 400)
	ground.mesh = plane
	var gm := StandardMaterial3D.new()
	gm.albedo_color = Color(0.5, 0.55, 0.4)
	ground.material_override = gm
	world.add_child(ground)
	var material := ShaderMaterial.new()
	material.shader = load("res://shaders/facade.gdshader") as Shader
	var box := BoxMesh.new()
	box.size = Vector3.ONE
	var specs := [
		# width, depth, floors, style, tint, accent, seed
		[15.0, 13.0, 4, 0, Color(0.95, 0.93, 0.88), Color(0.78, 0.74, 0.68), 1.0],
		[18.0, 14.0, 6, 0, Color(0.9, 0.84, 0.72), Color(0.96, 0.95, 0.92), 2.0],
		[16.0, 16.0, 8, 1, Color(0.82, 0.86, 0.9), Color(0.35, 0.4, 0.46), 3.0],
		[20.0, 13.0, 5, 0, Color(0.96, 0.95, 0.93), Color(0.62, 0.7, 0.78), 4.0],
		[14.0, 12.0, 3, 0, Color(0.93, 0.86, 0.76), Color(0.7, 0.55, 0.42), 5.0],
	]
	var x := -48.0
	for spec in specs:
		var floors := int(spec[2])
		var height := 4.1 + 3.15 * float(floors - 1) + 0.5
		var node := MeshInstance3D.new()
		node.mesh = box
		node.material_override = material
		world.add_child(node)
		node.position = Vector3(x, height * 0.5, 0.0)
		node.scale = Vector3(float(spec[0]), height, float(spec[1]))
		node.set_instance_shader_parameter("tint", spec[4])
		node.set_instance_shader_parameter("accent", spec[5])
		node.set_instance_shader_parameter("size", Vector3(float(spec[0]), height, float(spec[1])))
		node.set_instance_shader_parameter("floors", float(floors))
		node.set_instance_shader_parameter("style", float(spec[3]))
		node.set_instance_shader_parameter("seed", float(spec[6]))
		x += float(spec[0]) + 9.0
	var camera := Camera3D.new()
	camera.fov = 50.0
	camera.far = 3000.0
	world.add_child(camera)
	camera.current = true
	for unused in 10:
		await process_frame
	camera.look_at_from_position(Vector3(-5.0, 14.0, 62.0), Vector3(-2.0, 11.0, 0.0), Vector3.UP)
	for unused in 10:
		await process_frame
	root.get_texture().get_image().save_png("/tmp/city_map/facades_%s.png" % ("night" if night > 0.5 else "day"))
	camera.look_at_from_position(Vector3(-24.0, 3.0, 30.0), Vector3(-22.0, 6.0, 0.0), Vector3.UP)
	for unused in 8:
		await process_frame
	root.get_texture().get_image().save_png("/tmp/city_map/facades_close_%s.png" % ("night" if night > 0.5 else "day"))
	quit()
