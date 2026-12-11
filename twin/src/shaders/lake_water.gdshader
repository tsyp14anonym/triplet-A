shader_type spatial;
render_mode blend_mix, depth_draw_never, cull_back, diffuse_burley, specular_schlick_ggx;

// The Lac de Tunis: shallow, pale-bottomed lagoon water. Colour follows the depth of the water under each pixel (green-turquoise over the
// shallows, blue-green where it is deeper), a gentle moving ripple normal, and clear edges where the water meets the shore.

global uniform float city_night_factor;
uniform sampler2D depth_tex : hint_depth_texture, repeat_disable, filter_nearest;
uniform sampler2D ripples : repeat_enable, filter_linear_mipmap;
uniform vec3 shallow_colour : source_color = vec3(0.36, 0.52, 0.50);
uniform vec3 deep_colour : source_color = vec3(0.09, 0.23, 0.29);
uniform float clarity = 0.3;
uniform float ripple_scale = 0.045;
uniform vec3 sky_tint : source_color = vec3(0.70, 0.83, 0.95);
uniform float foam_width = 0.55;

void fragment() {
	vec2 world_xz = (INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).xz;
	vec2 drift = vec2(TIME * 0.012, TIME * 0.007);
	vec3 n1 = texture(ripples, world_xz * ripple_scale + drift).rgb;
	vec3 n2 = texture(ripples, world_xz * ripple_scale * 2.3 - drift * 1.6).rgb;
	NORMAL_MAP = mix(n1, n2, 0.45);
	NORMAL_MAP_DEPTH = 0.35;

	float scene_depth = texture(depth_tex, SCREEN_UV).x;
	vec4 scene_view = INV_PROJECTION_MATRIX * vec4(SCREEN_UV * 2.0 - 1.0, scene_depth, 1.0);
	scene_view.xyz /= scene_view.w;
	float thickness = max(-scene_view.z + VERTEX.z, 0.0);
	float depth_mix = 1.0 - exp(-thickness * clarity);

	vec3 water = mix(shallow_colour, deep_colour, depth_mix);
	// Sky shows in the water at grazing angles, and a thin lace of foam lines the shore where it is shallow.
	float fresnel = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 4.0);
	water = mix(water, sky_tint * (1.0 - city_night_factor * 0.85), fresnel * 0.5);
	float lace = texture(ripples, world_xz * 0.09 + drift * 3.0).r;
	float foam = (1.0 - smoothstep(0.0, foam_width, thickness)) * smoothstep(0.35, 0.75, lace + 0.25);
	ALBEDO = mix(water, vec3(0.95, 0.97, 0.96), foam * 0.6);
	ALPHA = clamp(mix(0.0, 0.94, smoothstep(0.0, 0.7, thickness)) , 0.0, 0.94);
	ROUGHNESS = 0.06;
	SPECULAR = 0.55;
	METALLIC = 0.0;
}
