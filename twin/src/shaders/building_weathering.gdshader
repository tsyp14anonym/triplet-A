shader_type spatial;
render_mode blend_mul, unshaded, cull_back, depth_draw_never;

// A second pass over the building models that multiplies their flat paint with what weather does to a wall: dirt and damp at
// the foot, soft streaks running down from ledges, and slow blotches of fading and soiling. It only ever darkens, a little,
// so the models keep their own colours; it makes them look lived-in instead of freshly rendered.

varying vec3 world_pos;

float hash21(vec2 p) {
	return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

float vnoise(vec2 p) {
	vec2 i = floor(p);
	vec2 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(hash21(i), hash21(i + vec2(1, 0)), f.x), mix(hash21(i + vec2(0, 1)), hash21(i + vec2(1, 1)), f.x), f.y);
}

void vertex() {
	world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	float along = world_pos.x * 0.7 + world_pos.z * 0.7;
	float foot = 1.0 - smoothstep(0.0, 2.8, world_pos.y);
	float streak = vnoise(vec2(along * 1.8, world_pos.y * 0.09));
	float fine = vnoise(vec2(along * 7.0, world_pos.y * 7.0));
	float blotch = vnoise(world_pos.xz * 0.06 + world_pos.y * 0.04);
	float dirt = foot * (0.16 + 0.12 * fine) + streak * 0.07 + (1.0 - blotch) * 0.05;
	ALBEDO = vec3(1.0 - dirt, 1.0 - dirt * 1.02, 1.0 - dirt * 1.1);
	ALPHA = 1.0;
}
