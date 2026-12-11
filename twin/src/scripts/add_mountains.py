#!/usr/bin/env python3
"""Raise wild mountain country around the city, on the land side only.

The city stands on a flat platform and the real SRTM ground around it is gentle (the Belvedere hill is 37 m). This script takes
the finished ``terrain/height.f32.gz`` and ``terrain/control.u32.gz`` and, starting a good distance outside the platform and its
blend, lifts broad massifs and ridges out of the land. The lake side is left alone: the rise fades out towards any water, so a
mountain never drops into the lake. Heights are plain smooth noise (a broad massif layer, a ridged layer and a little roughness),
the ground texture follows height and slope (scrub on the foothills, earth on the middle slopes, rock on the steep and high
ground), so it reads as natural country while staying simple.

It changes the files once: ``terrain.json`` records ``"mountains": true`` and a second run does nothing. To start from a fresh
ground, rebuild it with ``build_terrain.py`` first. No network is needed.
usage: add_mountains.py [--force]
"""

from __future__ import annotations

import argparse
import array
import gzip
import json
import math
import random
from pathlib import Path

from PIL import Image, ImageFilter

PROJECT = Path(__file__).resolve().parents[1]
TERRAIN = PROJECT / "terrain"

GRASS, EARTH, ROCK, SAND, PAVING, PARK = 0, 1, 2, 3, 4, 5

LAWN_REACH_BACK = 45.0     # the same, near the avenue
LAWN_REACH = 170.0         # metres beyond the road outline within which the city's own lawns are still part of it
SIDE_MARGIN = 80.0         # metres beyond the outermost streets (their lawns) where the city's sides stand
AVENUE_SLOPE = -0.4021     # the grey avenue behind the city (its fitted centre line: z = slope * x + offset)
AVENUE_OFFSET = -426.2
BANK = 6.0                 # metres of bank at the city's edge
AVENUE_CLEAR = 30.0        # the avenue's paving (about 25 m either side of its centre line) belongs to the wild ground, not the city
CITY_MARGIN = 0.0          # metres around the streets that still belong to the city (its avenue and lawns)
START_DISTANCE = 0.0       # metres beyond the usable city (its paving and lawns) before the ground starts to rise
FULL_DISTANCE = 480.0      # metres beyond the usable city where the mountains reach their full height
PEAK = 300.0               # metres of lift at full strength (the highest crests)
COARSE = 512               # the noise is built on this grid and spread over the full one


def smoothstep(edge0: float, edge1: float, value: float) -> float:
    t = min(1.0, max(0.0, (value - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def lattice_noise(size: int, cell: int, seed: int) -> Image.Image:
    """Smooth 0..1 noise as a float image: random values on a coarse lattice, spread by bicubic resampling."""
    rng = random.Random(seed)
    cells = max(2, size // cell) + 2
    lattice = Image.new("F", (cells, cells))
    lattice.putdata([rng.random() for _ in range(cells * cells)])
    spread = lattice.resize((cells * cell, cells * cell), Image.BICUBIC)
    return spread.crop((0, 0, size, size))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="apply again even if the terrain already has its mountains")
    arguments = parser.parse_args()

    meta = json.loads((TERRAIN / "terrain.json").read_text())
    if meta.get("mountains") and not arguments.force:
        print("terrain already has its mountains; rebuild the ground first to change them")
        return
    samples = int(meta["samples"])
    extent = float(meta["extent"])
    spacing = extent / samples
    water_level = float(meta["water_level"])
    half_x, half_z = (float(value) for value in meta["platform_half"])

    heights = array.array("f")
    heights.frombytes(gzip.open(TERRAIN / "height.f32.gz").read())
    control = array.array("I")
    control.frombytes(gzip.open(TERRAIN / "control.u32.gz").read())
    assert len(heights) == samples * samples == len(control)

    # Ponds and marsh scattered over the plain are filled in, so the hills do not stand round holes (steep banks); only the one big
    # lake stays. Water is found on a coarse grid, the largest connected body is the lake, every other body is raised to dry ground.
    pond_step = 4
    pond_size = samples // pond_step
    wet = [[heights[(r * pond_step) * samples + c * pond_step] < water_level + 0.3 for c in range(pond_size)] for r in range(pond_size)]
    label = [[0] * pond_size for _ in range(pond_size)]
    sizes = {}
    next_label = 0
    for r0 in range(pond_size):
        for c0 in range(pond_size):
            if wet[r0][c0] and not label[r0][c0]:
                next_label += 1
                stack = [(r0, c0)]
                label[r0][c0] = next_label
                count = 0
                while stack:
                    r, c = stack.pop()
                    count += 1
                    for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        rr, cc = r + dr, c + dc
                        if 0 <= rr < pond_size and 0 <= cc < pond_size and wet[rr][cc] and not label[rr][cc]:
                            label[rr][cc] = next_label
                            stack.append((rr, cc))
                sizes[next_label] = count
    lake = max(sizes, key=sizes.get)
    filled = [[label[r][c] not in (0, lake) for c in range(pond_size)] for r in range(pond_size)]
    grown_fill = [[any(filled[rr][cc] for rr in range(max(0, r - 1), min(pond_size, r + 2)) for cc in range(max(0, c - 1), min(pond_size, c + 2))) for c in range(pond_size)] for r in range(pond_size)]
    for row in range(samples):
        pond_row = grown_fill[min(row // pond_step, pond_size - 1)]
        base = row * samples
        for column in range(samples):
            if pond_row[min(column // pond_step, pond_size - 1)]:
                index = base + column
                heights[index] = max(heights[index], water_level + 1.4)

    # How inland each sample is: the share of dry land around it, blurred over a few hundred metres, so the mountains fade out
    # well before any shore.
    land = Image.new("F", (samples, samples))
    land.putdata([1.0 if value > water_level + 1.0 else 0.0 for value in heights])
    coarse_land = land.resize((128, 128), Image.BOX).resize((32, 32), Image.BOX).resize((samples, samples), Image.BICUBIC)
    inland = list(coarse_land.get_flattened_data())

    def field(cell: int, seed: int) -> list[float]:
        return list(lattice_noise(COARSE, cell, seed).resize((samples, samples), Image.BICUBIC).get_flattened_data())

    # Natural relief: fractal noise (each octave half the size and half the weight of the one before) for the mass of the hills, a
    # ridged version of the middle octaves for crests and spurs, and a slow warp of the distance from the city so the foot of the
    # hills wanders instead of following the straight sides of the city.
    octaves = [field(cell, 200 + cell) for cell in (96, 48, 24, 12, 6)]
    weights = [1.0, 0.55, 0.30, 0.16, 0.08]
    total_weight = sum(weights)
    wander = field(36, 301)
    wander_fine = field(14, 302)

    # The usable city is the lawns and streets on the city side of the long grey avenue behind it. Its back is that avenue, its sides
    # are the green lawns; everything beyond (the airfield, the lawn behind the avenue, the plain) is outside, and the mountains
    # start right at its edge. The avenue's centre line was fitted to its paving: z = AVENUE_SLOPE * x + AVENUE_OFFSET.
    city_map = json.loads((PROJECT / "sumo" / "city_map.json").read_text())
    half_map_x, half_map_y = (float(value) for value in city_map["half"])
    coarse = 512
    step = samples // coarse
    cell = spacing * step
    seeds = [[False] * coarse for _ in range(coarse)]
    along_x, along_z = 1.0 / math.hypot(1.0, AVENUE_SLOPE), AVENUE_SLOPE / math.hypot(1.0, AVENUE_SLOPE)
    along_min, along_max = 1e9, -1e9
    street_points: list[tuple[float, float]] = []
    for edge in city_map["edges"].values():
        shape = edge["shape"]
        for (x1, y1), (x2, y2) in zip(shape, shape[1:]):
            length = math.hypot(x2 - x1, y2 - y1)
            pieces = max(1, int(length / 8.0))
            for piece in range(pieces + 1):
                t = piece / pieces
                world_x = x1 + (x2 - x1) * t - half_map_x
                world_z = y1 + (y2 - y1) * t - half_map_y
                along = world_x * along_x + world_z * along_z
                along_min, along_max = min(along_min, along), max(along_max, along)
                street_points.append((along, (world_z - (AVENUE_SLOPE * world_x + AVENUE_OFFSET)) / math.hypot(AVENUE_SLOPE, 1.0)))
                column = int((world_x / spacing + samples * 0.5) / step)
                row = int((world_z / spacing + samples * 0.5) / step)
                if 0 <= column < coarse and 0 <= row < coarse:
                    seeds[row][column] = True

    def chamfer(mask: list[list[bool]]) -> list[list[float]]:
        infinity = 1e9
        field = [[0.0 if mask[r][c] else infinity for c in range(coarse)] for r in range(coarse)]
        diagonal = cell * 1.4142
        for r in range(coarse):
            for c in range(coarse):
                best = field[r][c]
                if r > 0:
                    best = min(best, field[r - 1][c] + cell)
                    if c > 0:
                        best = min(best, field[r - 1][c - 1] + diagonal)
                    if c < coarse - 1:
                        best = min(best, field[r - 1][c + 1] + diagonal)
                if c > 0:
                    best = min(best, field[r][c - 1] + cell)
                field[r][c] = best
        for r in range(coarse - 1, -1, -1):
            for c in range(coarse - 1, -1, -1):
                best = field[r][c]
                if r < coarse - 1:
                    best = min(best, field[r + 1][c] + cell)
                    if c > 0:
                        best = min(best, field[r + 1][c - 1] + diagonal)
                    if c < coarse - 1:
                        best = min(best, field[r + 1][c + 1] + diagonal)
                if c < coarse - 1:
                    best = min(best, field[r][c + 1] + cell)
                field[r][c] = best
        return field

    # The city's back is the avenue; its sides follow the outermost streets: for every band of ground running away from the avenue
    # the outermost street on the west and on the east is found, the two edges are smoothed along the roads and pushed outward by
    # SIDE_MARGIN, so the outline leans and bends the way the road network does; the lake closes it in front.
    norm = math.hypot(AVENUE_SLOPE, 1.0)
    band = 40.0
    bands: dict[int, list[float]] = {}
    for along, away in street_points:
        entry = bands.setdefault(int(math.floor(away / band)), [1e9, -1e9])
        entry[0], entry[1] = min(entry[0], along), max(entry[1], along)
    first, last = min(bands), max(bands)
    west: dict[int, float] = {}
    east: dict[int, float] = {}
    for key in range(first, last + 1):
        if key in bands:
            west[key], east[key] = bands[key]
    # Bands without a street take their neighbours' edge.
    for table in (west, east):
        known = sorted(table)
        for key in range(first, last + 1):
            if key not in table:
                lower = [k for k in known if k < key]
                upper = [k for k in known if k > key]
                if lower and upper:
                    lo, hi = lower[-1], upper[0]
                    table[key] = table[lo] + (table[hi] - table[lo]) * (key - lo) / (hi - lo)
                else:
                    table[key] = table[lower[-1]] if lower else table[upper[0]]
    window = 4   # bands each side: the edge is smoothed over about 360 m of the road network
    def smoothed(table: dict[int, float], key: int) -> float:
        values = [table[k] for k in range(max(first, key - window), min(last, key + window) + 1)]
        return sum(values) / len(values)
    west_edge = {key: smoothed(west, key) - SIDE_MARGIN for key in range(first, last + 1)}
    east_edge = {key: smoothed(east, key) + SIDE_MARGIN for key in range(first, last + 1)}
    footprint = [[False] * coarse for _ in range(coarse)]
    for row in range(coarse):
        z = (row * step + step * 0.5 - samples * 0.5) * spacing
        for column in range(coarse):
            x = (column * step + step * 0.5 - samples * 0.5) * spacing
            away = (z - (AVENUE_SLOPE * x + AVENUE_OFFSET)) / norm      # positive on the city side of the avenue
            if away <= AVENUE_CLEAR:
                continue
            key = min(last, max(first, int(math.floor(away / band))))
            along = x * along_x + z * along_z
            footprint[row][column] = west_edge[key] <= along <= east_edge[key] and heights[(row * step) * samples + column * step] > water_level - 0.5
    # The lawns that belong to the city (the original park ground on its side of the avenue, within a short reach of the road outline)
    # stay inside, so the outline never bites a corner off a lawn.
    near_outline = chamfer(footprint)
    for row in range(coarse):
        z = (row * step + step * 0.5 - samples * 0.5) * spacing
        for column in range(coarse):
            if footprint[row][column]:
                continue
            x = (column * step + step * 0.5 - samples * 0.5) * spacing
            away = (z - (AVENUE_SLOPE * x + AVENUE_OFFSET)) / norm
            # Towards the lake the lawns run out wider; near the avenue (the back corners) the hills start just beyond the buildings.
            if near_outline[row][column] > LAWN_REACH_BACK + (LAWN_REACH - LAWN_REACH_BACK) * smoothstep(350.0, 850.0, away):
                continue
            if away > AVENUE_CLEAR and (control[(row * step) * samples + column * step] >> 27) & 31 == PARK \
                    and heights[(row * step) * samples + column * step] > water_level - 0.5:
                footprint[row][column] = True
    mask_image = Image.new("L", (coarse, coarse))
    mask_image.putdata([255 if value else 0 for line in footprint for value in line])
    # The outline is smoothed (blurred and cut again) so its sides run as clean lines, not as a staircase of grid cells.
    smooth = mask_image.filter(ImageFilter.GaussianBlur(5)).point(lambda value: 255 if value >= 128 else 0)
    flat = list(smooth.get_flattened_data())
    for row in range(coarse):
        for column in range(coarse):
            footprint[row][column] = flat[row * coarse + column] > 0
    smooth.save(TERRAIN / "city_footprint.png")
    distance = chamfer(footprint)
    distance_image = Image.new("F", (coarse, coarse))
    distance_image.putdata([min(value, 6000.0) for row in distance for value in row])
    from_city = list(distance_image.resize((samples, samples), Image.BICUBIC).get_flattened_data())

    lift = array.array("f", [0.0]) * (samples * samples)
    for row in range(samples):
        for column in range(samples):
            index = row * samples + column
            if from_city[index] <= 1.0:
                continue          # inside the city nothing rises, whatever the noise says
            # The foot of the hills wanders, but only with distance from the city: right at its edge the ground starts exactly there.
            drift = (300.0 * (wander[index] - 0.5) + 90.0 * (wander_fine[index] - 0.5)) * smoothstep(0.0, 250.0, from_city[index])
            beyond = from_city[index] + drift - CITY_MARGIN
            if beyond <= START_DISTANCE:
                continue
            reach = smoothstep(START_DISTANCE, FULL_DISTANCE, beyond)
            shore = smoothstep(0.40, 0.80, inland[index])
            if reach <= 0.0 or shore <= 0.0:
                continue
            mass = sum(weight * octave[index] for weight, octave in zip(weights, octaves)) / total_weight
            mass = smoothstep(0.20, 0.88, mass)
            crest = 1.0 - abs(2.0 * octaves[1][index] - 1.0)
            crest2 = 1.0 - abs(2.0 * octaves[2][index] - 1.0)
            shape = 0.82 * mass + 0.10 * mass * (0.6 * crest + 0.4 * crest2) + 0.10 * (octaves[3][index] - 0.5) * mass
            # The land climbs steadily with distance (foothills), the mass of the hills rides on top of that.
            foothill = 0.16 * smoothstep(0.0, 1.0, reach)
            # A low bank right at the city's edge buries the avenue's paving and the foot of anything left standing there.
            bank = BANK * smoothstep(0.0, 50.0, from_city[index])
            lift[index] = (PEAK * (foothill + shape * (reach ** 1.1)) + bank) * shore
    for index in range(samples * samples):
        heights[index] += lift[index]

    # The ground follows height and slope, always through a gradual blend (never a hard patch edge): scrub on the foothills turning
    # to bare earth with height, and to rock where it is steep. The lawn does not end in a straight cut: it fades into scrub.
    top = 0
    for row in range(1, samples - 1):
        base = row * samples
        for column in range(1, samples - 1):
            index = base + column
            rise = lift[index]
            value = control[index]
            outside = from_city[index]
            if rise < 1.5:
                ground = (value >> 27) & 31
                if ground == PAVING and outside > 0.0:
                    control[index] = (GRASS << 27) | (EARTH << 22) | (60 << 14) | (value & 0x3FFF)
                elif ground == PARK and outside > 0.0:
                    if outside > 70.0:
                        control[index] = (GRASS << 27) | (EARTH << 22) | (60 << 14) | (value & 0x3FFF)
                    else:
                        fade = int(255 * smoothstep(0.0, 70.0, outside))
                        control[index] = (ground << 27) | (GRASS << 22) | (fade << 14) | (value & 0x3FFF)
                continue
            slope = math.hypot(heights[index + 1] - heights[index - 1], heights[index + samples] - heights[index - samples]) / (2.0 * spacing)
            rocky = smoothstep(0.55, 1.15, slope) + 0.5 * smoothstep(200.0, 300.0, rise)
            if rocky > 0.03:
                ground, other, blend = EARTH, ROCK, min(1.0, rocky)
            else:
                ground, other, blend = GRASS, EARTH, smoothstep(10.0, 140.0, rise) * 0.9 + 0.1 * smoothstep(0.1, 0.5, slope)
            control[index] = (ground << 27) | (other << 22) | (int(blend * 255) << 14) | (value & 0x3FFF)
            top = max(top, int(rise))
    meta["mountains"] = True
    meta["max_height"] = round(max(heights), 2)
    (TERRAIN / "terrain.json").write_text(json.dumps(meta, indent=2))
    with gzip.open(TERRAIN / "height.f32.gz", "wb", compresslevel=9) as handle:
        handle.write(heights.tobytes())
    with gzip.open(TERRAIN / "control.u32.gz", "wb", compresslevel=9) as handle:
        handle.write(control.tobytes())
    print(f"mountains raised: highest lift {top} m, terrain max {meta['max_height']} m")


if __name__ == "__main__":
    main()
