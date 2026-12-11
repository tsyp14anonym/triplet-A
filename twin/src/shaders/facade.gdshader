shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx, cull_back;

// A modern Mediterranean block, drawn entirely in this shader from the wall's real size in metres: rendered stucco with
// floor bands and a cornice, a plinth and shop glazing at the foot, windows that are set back into the wall (bevelled
// reveals, frames, sills, half-drawn blinds), balconies with railings, and glass that reflects the sky. Office towers
// (style 1) get a curtain wall. At night a share of the windows are lit. One material serves every building; each building
// passes its own size, colours, floors, style and seed.

global uniform float city_night_factor;

// Per building data travels in the vertex attributes, so every building of a chunk can be merged into one draw call:
//   COLOR  = wall colour (rgb) and flags (a: style * 0.5 + seed * 0.49)
//   UV     = (metres along the wall, metres above the foot); on the roof, metres from the corner
//   UV2    = (wall length, building height); on the roof, (width, depth)

uniform float storey = 3.15;
uniform float ground_storey = 4.1;
uniform float bay_target = 3.5;

varying vec2 wall_uv;
varying vec2 wall_dims;
varying vec4 wall_col;
varying vec3 world_pos;
varying vec3 world_normal;

float hash11(float p) {
	return fract(sin(p * 127.1) * 43758.5453);
}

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
	wall_uv = UV;
	wall_dims = UV2;
	wall_col = COLOR;
	world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	world_normal = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
}

// Distance inside a rectangle (positive inside), in metres.
float rect_depth(vec2 p, vec2 lo, vec2 hi) {
	vec2 d = min(p - lo, hi - p);
	return min(d.x, d.y);
}

void fragment() {
	float style = wall_col.a >= 0.5 ? 1.0 : 0.0;
	float seed = floor(fract(wall_col.a * 2.0) * 200.0) + 1.0;
	vec3 tint_rgb = wall_col.rgb * 0.86; // real plaster is never pure white
	vec3 accent_rgb = style > 0.5 ? vec3(0.36, 0.4, 0.46) : tint_rgb * (0.80 - 0.04 * fract(seed * 0.37));
	vec3 albedo = tint_rgb;
	float rough = 0.9;
	float spec = 0.22;
	float metal = 0.0;
	vec3 emit = vec3(0.0);
	float night = clamp(city_night_factor, 0.0, 1.0);
	float top = wall_dims.y;
	float y = wall_uv.y; // height above the foot, metres
	vec3 bump = vec3(0.0);                  // world-space normal nudge

	if (world_normal.y > 0.5) {
		// Roof: bituminous membrane with a lighter parapet edge and gravel mottling.
		float edge = rect_depth(wall_uv, vec2(0.0), wall_dims);
		float mottle = vnoise(world_pos.xz * 1.3) * 0.5 + vnoise(world_pos.xz * 6.0) * 0.5;
		albedo = mix(vec3(0.33, 0.33, 0.34), vec3(0.5, 0.49, 0.47), mottle);
		albedo = mix(accent_rgb * 1.05, albedo, smoothstep(0.35, 0.5, edge));
		rough = 0.95;
	} else {
		// Wall coordinates: u runs along the wall, v up it, both in metres; the wall length gives whole, symmetric bays.
		float wall_len = wall_dims.x;
		float u = wall_uv.x;
		float bays = max(1.0, floor(wall_len / bay_target + 0.5));
		float bay_w = wall_len / bays;
		float bu = mod(u, bay_w);
		float bay_i = floor(u / bay_w);
		float bay_c = bu - bay_w * 0.5;                 // metres from the bay centre

		bool ground = y < ground_storey;
		float v_up = max(y - ground_storey, 0.0);
		float storey_i = ground ? 0.0 : 1.0 + floor(v_up / storey);
		float sv = ground ? y : mod(v_up, storey);      // metres above this storey's floor
		float win_seed = hash21(vec2(bay_i + seed * 13.0, storey_i + seed * 7.0));
		
		// Stucco with gentle mottling, and dirt that streaks down from sills and the parapet.
		float grain = vnoise(vec2(u, y) * vec2(2.2, 1.4)) * 0.5 + vnoise(vec2(u, y) * 9.0) * 0.5;
		albedo = tint_rgb * (0.93 + 0.1 * grain);
		albedo *= 1.0 - 0.18 * smoothstep(2.5, 0.0, y) * (0.6 + 0.4 * grain);   // splashed foot of the wall
		float streak = vnoise(vec2(u * 5.0, y * 0.18 + seed));
		albedo *= 1.0 - 0.09 * streak * smoothstep(top - 12.0, top, y) * 0.0 - 0.06 * streak;

		// Corner pilasters and the cornice at the top.
		float to_corner = min(u, wall_len - u);
		if (to_corner < 0.32) { albedo = mix(albedo, accent_rgb, 0.9); }
		if (y > top - 0.55) {
			albedo = accent_rgb;
			float lip = smoothstep(top - 0.55, top - 0.45, y);
			albedo *= 0.88 + 0.12 * lip;
		}
		// Floor bands.
		if (!ground && sv < 0.28 && storey_i > 0.0) { albedo = mix(albedo, accent_rgb, 0.85); }

		bool curtain = style > 0.5 && style < 1.5;
		if (ground) {
			// Plinth in stone, and tall shop or lobby glazing above it.
			if (y < 0.85) {
				albedo = mix(vec3(0.46, 0.44, 0.41), vec3(0.58, 0.56, 0.52), vnoise(vec2(u, y) * 6.0));
				rough = 0.8;
			} else if (abs(bay_c) < bay_w * 0.5 - 0.35 && y < ground_storey - 0.55 && to_corner > 0.45) {
				float inset = rect_depth(vec2(bay_c, y), vec2(-bay_w * 0.5 + 0.35, 0.85), vec2(bay_w * 0.5 - 0.35, ground_storey - 0.55));
				float mull = abs(bay_c);
				bool frame = inset < 0.07 || mull < 0.04;
				if (frame) {
					albedo = vec3(0.2, 0.21, 0.22);
					rough = 0.5;
					metal = 0.6;
				} else {
					float fres = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 3.0);
					albedo = vec3(0.04, 0.07, 0.1);
					rough = 0.05;
					spec = 0.9;
					float lit = step(0.55, hash21(vec2(bay_i + seed, 91.0)));
					emit = vec3(1.0, 0.82, 0.55) * night * lit * 0.32 * (1.0 - fres);
				}
				bump = world_normal * 0.0;
			}
		} else if (curtain) {
			// Curtain wall: dark reflective glass in a thin grid of mullions, a spandrel at every floor line.
			bool spandrel = sv < 0.9;
			float mullion = abs(bay_c) < 0.05 || sv < 0.08 || sv > storey - 0.06 ? 1.0 : 0.0;
			if (to_corner > 0.32 && y < top - 0.6) {
				if (spandrel) {
					albedo = accent_rgb * 0.55;
					rough = 0.45;
					metal = 0.5;
				} else if (mullion > 0.5) {
					albedo = vec3(0.7, 0.72, 0.74);
					rough = 0.4;
					metal = 0.7;
				} else {
					albedo = vec3(0.03, 0.06, 0.09);
					rough = 0.04;
					spec = 1.0;
					float lit = step(0.6, hash21(vec2(bay_i, storey_i + seed * 3.0)));
					emit = vec3(1.0, 0.86, 0.6) * night * lit * 0.3;
				}
			}
		} else if (storey_i > 0.0 && y < top - 0.7) {
			// Window openings: 1.5 m wide, 1.5 m tall, sill 0.9 m above the floor; some bays have a balcony door and railing.
			bool balcony = hash21(vec2(bay_i * 0.5 + seed, storey_i * 0.3)) > 0.55 && storey_i >= 2.0 && bay_w > 3.0;
			float half_w = balcony ? 0.95 : 0.92;
			float sill = balcony ? 0.12 : 0.92;
			float head = balcony ? 2.35 : 2.42;
			vec2 lo = vec2(-half_w, sill);
			vec2 hi = vec2(half_w, head);
			float d = rect_depth(vec2(bay_c, sv), lo, hi);
			if (d > 0.0 && to_corner > 0.5) {
				// Reveal: light and shadow on the bevel, then the frame, then glass.
				if (d < 0.1) {
					albedo = accent_rgb * 0.55;
					vec2 toward = normalize(vec2(bay_c, sv - (sill + head) * 0.5) + 0.001);
					bump = vec3(0.0);
					// Rough shadowing of the reveal: top and one side darker.
					float shade = 0.55 + 0.45 * smoothstep(-0.2, 0.9, -toward.y * 0.5 + 0.5);
					albedo *= shade;
				} else if (d < 0.2) {
					albedo = vec3(0.93, 0.93, 0.9);   // painted frame
					rough = 0.55;
				} else {
					// Glass: reflects the sky, with a dim room behind it and a half-drawn blind.
					float blind = hash21(vec2(bay_i + 3.0, storey_i + seed * 5.0));
					float drawn = blind > 0.55 ? mix(0.2, 0.75, hash21(vec2(bay_i, storey_i + 11.0))) : 0.0;
					float rel = (sv - lo.y) / (hi.y - lo.y);
					if (rel > 1.0 - drawn) {
						albedo = vec3(0.86, 0.82, 0.74);
						rough = 0.9;
						spec = 0.2;
						emit = vec3(1.0, 0.86, 0.6) * night * step(0.6, win_seed) * 0.22;
					} else {
						albedo = vec3(0.035, 0.055, 0.08) * (0.8 + 0.5 * hash21(vec2(bay_i, storey_i)));
						rough = 0.04;
						spec = 1.0;
						float lit = step(0.62, win_seed);
						emit = vec3(1.0, 0.84, 0.58) * night * lit * 0.32;
					}
					// Window mullion down the middle of wide openings.
					if (!balcony && abs(bay_c) < 0.025) { albedo = vec3(0.93, 0.93, 0.9); rough = 0.55; emit = vec3(0.0); }
				}
			}
			if (balcony && to_corner > 0.5) {
				// Slab projection below the door, and a railing across the lower half of the opening.
				if (sv < 0.12 && abs(bay_c) < 1.15) { albedo = accent_rgb * 0.8; }
				if (abs(bay_c) < 1.05 && sv > 0.12 && sv < 1.1) {
					float bars = step(0.5, fract(u * 9.0));
					albedo = mix(albedo, vec3(0.16, 0.17, 0.18), bars * 0.85 + 0.1);
					rough = 0.5;
					metal = 0.5 * bars;
				}
			}
			// Sill under plain windows, and a drip streak below it.
			if (!balcony && sv > 0.78 && sv < 0.92 && abs(bay_c) < 1.1 && to_corner > 0.5) { albedo = accent_rgb; }
			if (!balcony && sv < 0.78 && sv > 0.2 && abs(bay_c) < 0.92) { albedo *= 0.9; }
		}
		// Slight shadow under the cornice and each floor band.
		albedo *= 1.0 - 0.1 * smoothstep(0.5, 0.0, (top - y) - 0.55) * float(y < top - 0.55);
		NORMAL = normalize(NORMAL + (VIEW_MATRIX * vec4(bump, 0.0)).xyz * 0.5);
	}
	ALBEDO = albedo;
	ROUGHNESS = rough;
	SPECULAR = spec;
	METALLIC = metal;
	EMISSION = emit;
}
