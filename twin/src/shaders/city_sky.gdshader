shader_type sky;

// The sky of the city: a Mediterranean day gradient that thins to a warm haze at the horizon, a sun with a soft halo, and
// moving cumulus from a seamless noise texture (two samples a pixel). Night darkens it and brings out stars; ``cover`` is
// the share of sky under cloud (the weather sets it). The ground below the horizon fades into the same haze, so the world
// never ends on a dark slab.

global uniform float city_night_factor;

uniform sampler2D cloud_noise : repeat_enable, filter_linear_mipmap;
uniform vec3 zenith_colour : source_color = vec3(0.22, 0.42, 0.72);
uniform vec3 horizon_colour : source_color = vec3(0.68, 0.79, 0.88);
uniform vec3 haze_colour : source_color = vec3(0.86, 0.84, 0.78);
uniform vec3 night_zenith : source_color = vec3(0.012, 0.022, 0.06);
uniform vec3 night_horizon : source_color = vec3(0.05, 0.07, 0.12);
uniform float cover : hint_range(0.0, 1.0) = 0.42;
uniform float cloud_speed = 0.004;
uniform float sun_size = 0.9996;

float hash(vec2 p) {
	return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

void sky() {
	vec3 dir = EYEDIR;
	float height = dir.y;
	float night = clamp(city_night_factor, 0.0, 1.0);
	vec3 sun_dir = LIGHT0_DIRECTION;
	float sun_dot = max(dot(dir, sun_dir), 0.0);
	float sun_height = clamp(sun_dir.y, -0.2, 1.0);

	// Gradient: zenith blue, paler toward the horizon, haze right at it.
	float t = pow(clamp(height, 0.0, 1.0), 0.42);
	vec3 day = mix(horizon_colour, zenith_colour, t);
	day = mix(day, haze_colour, pow(1.0 - clamp(abs(height) * 2.2, 0.0, 1.0), 3.0) * 0.75);
	// Low sun: the sky warms toward the sun's side of the horizon.
	float low_sun = 1.0 - smoothstep(0.1, 0.55, sun_height);
	day = mix(day, vec3(1.0, 0.66, 0.42), low_sun * pow(sun_dot, 3.0) * 0.6 * (1.0 - clamp(height * 1.5, 0.0, 1.0)));
	vec3 base = mix(day, mix(night_horizon, night_zenith, t), night);
	// Below the horizon: the haze carries on, a little darker.
	vec3 below = mix(haze_colour, night_horizon, night) * 0.82;
	base = mix(base, below, smoothstep(0.0, -0.12, height));

	// Sun: disc and halo, only above the horizon and by day.
	float day_light = 1.0 - night;
	vec3 sun_colour = mix(vec3(1.0, 0.95, 0.85), vec3(1.0, 0.6, 0.35), low_sun);
	float disc = smoothstep(sun_size, sun_size + 0.0003, sun_dot);
	float halo = pow(sun_dot, 48.0) * 0.35 + pow(sun_dot, 8.0) * 0.12;
	base += sun_colour * (disc * 6.0 + halo) * day_light * smoothstep(-0.02, 0.06, height);

	// Clouds on a plane overhead; fade out toward the horizon.
	if (height > 0.01) {
		vec2 uv = dir.xz / (height + 0.18) * 0.3 + vec2(TIME * cloud_speed, TIME * cloud_speed * 0.4);
		float n = texture(cloud_noise, uv).r * 0.62 + texture(cloud_noise, uv * 2.7 + 0.31).r * 0.38;
		float body = smoothstep(1.0 - cover, 1.0 - cover + 0.28, n);
		float fade = smoothstep(0.01, 0.22, height);
		vec3 lit = mix(vec3(0.97, 0.97, 0.98), sun_colour, low_sun * 0.7);
		vec3 shade = mix(vec3(0.62, 0.68, 0.78), horizon_colour, 0.3);
		float lighting = clamp(0.55 + 0.45 * dot(normalize(vec3(dir.x, 0.3, dir.z)), sun_dir) + (1.0 - n) * 0.25, 0.0, 1.0);
		vec3 cloud = mix(shade, lit, lighting);
		cloud = mix(cloud, mix(night_horizon, night_zenith, 0.4) * 1.4, night);
		base = mix(base, cloud, body * fade * 0.92);
	}

	// Stars by night.
	if (night > 0.2 && height > 0.0) {
		vec2 cell = floor(dir.xz / (height + 0.3) * 220.0);
		float star = step(0.9965, hash(cell)) * smoothstep(0.0, 0.25, height);
		base += vec3(star) * night * 0.9;
	}
	COLOR = base;
}
