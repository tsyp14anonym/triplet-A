#!/usr/bin/env python3
"""Build the terrain around the city from real elevation data (NASA SRTM 1 arc-second, tile N36E010).

Writes ``terrain/``:
* ``height.f32.gz``   32-bit float heights (metres) of a 6144 m square centred on the city, 2048 x 2048 samples (3 m apart);
* ``control.u32.gz``  the Terrain3D control map (which ground texture each sample shows), same size;
* ``terrain.json``    the size, the water level and the other numbers the game needs;
* ``<ground>_alb.png`` / ``<ground>_nrm.png``  the four ground textures packed the way Terrain3D wants them
                      (albedo + height in alpha, normal + roughness in alpha), made from the bundled CC0 Poly Haven textures.

The city itself is a flat platform at the world's y = 0 (everything in it, vehicles, citizens and props, stands at a fixed
height): the real ground is blended into that platform over a few hundred metres outside the city, so the land rises to the
Belvedere hill in the north and falls to the shore of the Lac de Tunis in the east exactly as the elevation data says,
relative to the height of the city centre.

Run again to rebuild (needs the SRTM tile: it is downloaded once into the scratch directory given by ``--cache``).
"""

from __future__ import annotations

import argparse
import array
import gzip
import json
import math
from pathlib import Path
import struct
import sys
import urllib.request

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

PROJECT = Path(__file__).resolve().parents[1]
OUT = PROJECT / "terrain"
SRTM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/skadi/N36/N36E010.hgt.gz"
TILE_LAT, TILE_LON = 36, 10
SAMPLES = 3601
EXTENT = 6144.0
GRID = 2048            # computed grid (3 m)
OUTPUT_GRID = 2048
BLEND_DISTANCE = 380.0
PLATFORM_MARGIN = 70.0
# Ground textures (control map ids): dry scrub, bare earth, limestone rock, sand, paving (built-up ground), park grass.
GRASS, EARTH, ROCK, SAND, PAVING, PARK = 0, 1, 2, 3, 4, 5
LANDUSE_FILE = PROJECT / "sumo" / "osm" / "landuse.json"


def utm_inverse(x: float, y: float, zone: int = 32) -> tuple[float, float]:
    """UTM metres to (lat, lon) degrees (Krueger series)."""
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    n = f / (2 - f)
    big_a = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    beta = (n / 2 - 2 * n ** 2 / 3 + 37 * n ** 3 / 96, n ** 2 / 48 + n ** 3 / 15, 17 * n ** 3 / 480)
    delta = (2 * n - 2 * n ** 2 / 3 - 2 * n ** 3, 7 * n ** 2 / 3 - 8 * n ** 3 / 5, 56 * n ** 3 / 15)
    xi = y / (k0 * big_a)
    eta = (x - 500000.0) / (k0 * big_a)
    xi_p, eta_p = xi, eta
    for j, bj in enumerate(beta, 1):
        xi_p -= bj * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= bj * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
    lat = chi + delta[0] * math.sin(2 * chi) + delta[1] * math.sin(4 * chi) + delta[2] * math.sin(6 * chi)
    lon0 = math.radians((zone - 1) * 6 - 180 + 3)
    lon = lon0 + math.atan2(math.sinh(eta_p), math.cos(xi_p))
    return math.degrees(lat), math.degrees(lon)


def load_srtm(cache: Path) -> array.array:
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / "N36E010.hgt.gz"
    if not target.is_file():
        print(f"downloading {SRTM_URL}")
        request = urllib.request.Request(SRTM_URL, headers={"User-Agent": "city-ground-zero-terrain/0.1"})
        with urllib.request.urlopen(request, timeout=120) as response:
            target.write_bytes(response.read())
    raw = gzip.decompress(target.read_bytes())
    tile = array.array("h")
    tile.frombytes(raw)
    if sys.byteorder == "little":
        tile.byteswap()
    if len(tile) != SAMPLES * SAMPLES:
        raise SystemExit(f"unexpected SRTM tile size {len(tile)}")
    return tile


def elevation(tile: array.array, lat: float, lon: float) -> float:
    """Bilinear SRTM height in metres, None where the data has a void."""
    row = (TILE_LAT + 1 - lat) * (SAMPLES - 1)
    column = (lon - TILE_LON) * (SAMPLES - 1)
    r0, c0 = int(row), int(column)
    fr, fc = row - r0, column - c0

    def at(r: int, c: int) -> float | None:
        value = tile[min(max(r, 0), SAMPLES - 1) * SAMPLES + min(max(c, 0), SAMPLES - 1)]
        return None if value <= -1000 else float(value)

    corners = [at(r0, c0), at(r0, c0 + 1), at(r0 + 1, c0), at(r0 + 1, c0 + 1)]
    if any(corner is None for corner in corners):
        return None
    top = corners[0] * (1 - fc) + corners[1] * fc
    bottom = corners[2] * (1 - fc) + corners[3] * fc
    return top * (1 - fr) + bottom * fr


def utm_forward(lat: float, lon: float, zone: int = 32) -> tuple[float, float]:
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    n = f / (2 - f)
    big_a = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    alpha = (n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16, 13 * n ** 2 / 48 - 3 * n ** 3 / 5, 61 * n ** 3 / 240)
    lam = math.radians(lon) - math.radians((zone - 1) * 6 - 180 + 3)
    phi = math.radians(lat)
    e = math.sqrt(f * (2 - f))
    t = math.sinh(math.atanh(math.sin(phi)) - e * math.atanh(e * math.sin(phi)))
    xi = math.atan2(t, math.cos(lam))
    eta = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    x, y = eta, xi
    for j, aj in enumerate(alpha, 1):
        x += aj * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
        y += aj * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
    return 500000.0 + k0 * big_a * x, k0 * big_a * y


def join_rings(ways: list[list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    """Join the member ways of a multipolygon into closed rings (matching end points)."""
    rings: list[list[tuple[float, float]]] = []
    pool = [list(way) for way in ways if len(way) >= 2]
    while pool:
        ring = pool.pop(0)
        progress = True
        while progress and ring[0] != ring[-1]:
            progress = False
            for index, way in enumerate(pool):
                if way[0] == ring[-1]:
                    ring.extend(way[1:])
                elif way[-1] == ring[-1]:
                    ring.extend(reversed(way[:-1]))
                elif way[-1] == ring[0]:
                    ring = way[:-1] + ring
                elif way[0] == ring[0]:
                    ring = list(reversed(way[1:])) + ring
                else:
                    continue
                pool.pop(index)
                progress = True
                break
        if len(ring) >= 4:
            rings.append(ring)
    return rings


ROAD_WIDTH = {"motorway": 30.0, "motorway_link": 12.0, "trunk": 26.0, "trunk_link": 12.0, "primary": 16.0, "primary_link": 10.0}
AERO_WIDTH = {"runway": 60.0, "taxiway": 24.0}
BARE_LANDUSE = ("brownfield", "greenfield", "construction", "farmland", "farmyard", "quarry")
BUILT_LANDUSE = ("residential", "commercial", "industrial", "retail", "depot", "military", "cemetery")
PARK_LEISURE = ("park", "garden", "nature_reserve", "golf_course")
PARK_LANDUSE = ("village_green", "greenery", "recreation_ground")
MASK_NAMES = ("water", "wet", "park", "bare", "built", "pitch", "paved", "islet")


def rasterize_landuse(to_grid) -> dict[str, Image.Image]:
    """Masks (L images, 255 inside) of the real land cover on the terrain grid: water, wetland, parks, bare ground, built-up
    ground, sports pitches and paved ground (runways, taxiways, aprons, motorways)."""
    masks = {name: Image.new("L", (OUTPUT_GRID, OUTPUT_GRID), 0) for name in MASK_NAMES}
    draws = {name: ImageDraw.Draw(image) for name, image in masks.items()}
    data = json.loads(LANDUSE_FILE.read_text(encoding="utf-8"))

    def points(geometry) -> list[tuple[float, float]]:
        return [to_grid(point["lat"], point["lon"]) for point in geometry]

    for element in data["elements"]:
        tags = element.get("tags", {})
        highway, aeroway = tags.get("highway"), tags.get("aeroway")
        line_width = ROAD_WIDTH.get(highway) or AERO_WIDTH.get(aeroway)
        if line_width and element["type"] == "way" and "geometry" in element:
            draws["paved"].line(points(element["geometry"]), fill=255, width=max(2, int(round(line_width / (EXTENT / OUTPUT_GRID)))), joint="curve")
            continue
        if tags.get("natural") == "water":
            kind = "water"
        elif tags.get("natural") == "wetland":
            kind = "wet"
        elif tags.get("leisure") in PARK_LEISURE or tags.get("landuse") in PARK_LANDUSE or tags.get("natural") in ("wood", "scrub"):
            kind = "park"
        elif tags.get("leisure") == "pitch":
            kind = "pitch"
        elif aeroway in ("apron", "terminal"):
            kind = "paved"
        elif tags.get("landuse") in BARE_LANDUSE:
            kind = "bare"
        elif tags.get("landuse") in BUILT_LANDUSE:
            kind = "built"
        else:
            continue
        if element["type"] == "way" and "geometry" in element:
            polygon = points(element["geometry"])
            if len(polygon) >= 3:
                draws[kind].polygon(polygon, fill=255)
        elif element["type"] == "relation":
            outers = [[(p["lat"], p["lon"]) for p in member["geometry"]] for member in element.get("members", []) if member.get("role") == "outer" and member.get("geometry")]
            inners = [[(p["lat"], p["lon"]) for p in member["geometry"]] for member in element.get("members", []) if member.get("role") == "inner" and member.get("geometry")]
            for ring in join_rings(outers):
                draws[kind].polygon([to_grid(lat, lon) for lat, lon in ring], fill=255)
            for ring in join_rings(inners):
                draws[kind].polygon([to_grid(lat, lon) for lat, lon in ring], fill=0)
                if kind == "water":
                    draws["islet"].polygon([to_grid(lat, lon) for lat, lon in ring], fill=255)
    return masks


def fill_voids(grid: list[list[float | None]]) -> None:
    """Fill voids of the elevation data from their neighbours (repeated averaging outward from the valid cells)."""
    size = len(grid)
    for _ in range(400):
        pending = [(j, i) for j in range(size) for i in range(size) if grid[j][i] is None]
        if not pending:
            return
        updates = []
        for j, i in pending:
            neighbours = [grid[nj][ni] for nj, ni in ((j - 1, i), (j + 1, i), (j, i - 1), (j, i + 1)) if 0 <= nj < size and 0 <= ni < size and grid[nj][ni] is not None]
            if neighbours:
                updates.append((j, i, sum(neighbours) / len(neighbours)))
        for j, i, value in updates:
            grid[j][i] = value
        if not updates:
            break
    for row in grid:
        for i, value in enumerate(row):
            if value is None:
                row[i] = 0.0


def smooth_grid(grid: list[list[float]], passes: int) -> list[list[float]]:
    size = len(grid)
    for _ in range(passes):
        grid = [[(grid[j][i] * 4 + grid[max(j - 1, 0)][i] + grid[min(j + 1, size - 1)][i] + grid[j][max(i - 1, 0)] + grid[j][min(i + 1, size - 1)]) / 8.0 for i in range(size)] for j in range(size)]
    return grid


def value_noise(size: int, cell: int, seed: int) -> list[list[float]]:
    """Smooth 0..1 noise: random values on a coarse lattice, interpolated."""
    import random

    rng = random.Random(seed)
    lattice = [[rng.random() for _ in range(size // cell + 2)] for _ in range(size // cell + 2)]
    result = []
    for j in range(size):
        fj, gj = divmod(j / cell, 1.0)
        row = []
        for i in range(size):
            fi, gi = divmod(i / cell, 1.0)
            a, b = lattice[int(fj)][int(fi)], lattice[int(fj)][int(fi) + 1]
            c, d = lattice[int(fj) + 1][int(fi)], lattice[int(fj) + 1][int(fi) + 1]
            ti, tj = gi * gi * (3 - 2 * gi), gj * gj * (3 - 2 * gj)
            row.append((a * (1 - ti) + b * ti) * (1 - tj) + (c * (1 - ti) + d * ti) * tj)
        result.append(row)
    return result


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = min(max((x - edge0) / (edge1 - edge0), 0.0), 1.0)
    return t * t * (3 - 2 * t)


def tile_noise(size: int, cells: int, seed: int) -> Image.Image:
    """Seamlessly tiling smooth noise (L image): random values on a wrapping lattice, bicubic-spread."""
    import random

    rng = random.Random(seed)
    lattice = Image.new("L", (cells, cells))
    lattice.putdata([rng.randrange(256) for _ in range(cells * cells)])
    three = Image.new("L", (cells * 3, cells * 3))
    for ix in range(3):
        for iy in range(3):
            three.paste(lattice, (ix * cells, iy * cells))
    big = three.resize((size * 3, size * 3), Image.BICUBIC)
    return big.crop((size, size, size * 2, size * 2))


def lerp_image(dark: tuple[int, int, int], light: tuple[int, int, int], mask: Image.Image) -> Image.Image:
    return Image.composite(Image.new("RGB", mask.size, light), Image.new("RGB", mask.size, dark), mask)


def procedural_ground(size: int, seed: int, dark, light, hue, hue_share: float, contrast: float, fine_share: float) -> tuple[Image.Image, Image.Image, Image.Image]:
    """One ground texture made from noise: colour (two tones, a hue drift and a fine speckle), a height and a normal map.
    Returns (albedo RGB, height L, normal RGB). Everything tiles seamlessly."""
    macro = tile_noise(size, 5, seed)
    mid = tile_noise(size, 36, seed + 1)
    fine = tile_noise(size, 70, seed + 2)
    mix = ImageChops.add(ImageChops.add(macro.point(lambda v: v * 0.16), mid.point(lambda v: v * 0.5)), fine.point(lambda v: v * (fine_share * 0.45 + 0.1)))
    mix = ImageOps.autocontrast(mix, cutoff=1).point(lambda v: min(255, max(0, int(128 + (v - 128) * contrast))))
    albedo = lerp_image(dark, light, mix)
    drift = tile_noise(size, 14, seed + 3).point(lambda v: int(max(0, v - 100) * hue_share * 1.1))
    albedo = Image.composite(Image.new("RGB", (size, size), hue), albedo, drift)
    height = ImageOps.autocontrast(ImageChops.add(mid.point(lambda v: v * 0.6), fine.point(lambda v: v * 0.12)))
    nx = ImageChops.subtract(ImageChops.offset(height, -1, 0), ImageChops.offset(height, 1, 0), scale=0.5, offset=128)
    ny = ImageChops.subtract(ImageChops.offset(height, 0, 1), ImageChops.offset(height, 0, -1), scale=0.5, offset=128)
    normal = Image.merge("RGB", (nx, ny, Image.new("L", (size, size), 215)))
    return albedo, height, normal


def pack_textures() -> None:
    """Terrain3D textures: albedo with height in alpha, normal with roughness in alpha. Made from noise, so no ground
    carries the chip-bark look of a photographed texture stretched over a lawn."""
    size = 1024
    grounds = {
        #  seed, dark, light, hue drift colour, hue share, contrast, fine speckle share, roughness
        "scrub": (11, (122, 112, 84), (172, 160, 124), (140, 134, 92), 0.4, 0.8, 0.12, 0.95),
        "earth": (21, (126, 114, 96), (192, 181, 156), (176, 160, 134), 0.4, 0.8, 0.12, 1.0),
        "rock": (31, (118, 114, 106), (176, 170, 158), (146, 140, 128), 0.35, 0.85, 0.12, 0.9),
        "sand": (41, (172, 156, 124), (234, 222, 192), (220, 200, 160), 0.3, 1.0, 0.25, 1.0),
        "paving": (51, (88, 88, 88), (172, 170, 164), (130, 128, 122), 0.3, 1.1, 0.55, 0.85),
        "park": (61, (50, 62, 38), (98, 112, 62), (128, 122, 78), 0.3, 1.15, 0.5, 0.95),
    }
    for name, (seed, dark, light, hue, share, contrast, fine, rough) in grounds.items():
        albedo, height, normal = procedural_ground(size, seed, dark, light, hue, share, contrast, fine)
        albedo.putalpha(height)
        normal.putalpha(Image.new("L", (size, size), int(255 * rough)))
        albedo.save(OUT / f"{name}_alb.png", optimize=True)
        normal.save(OUT / f"{name}_nrm.png", optimize=True)


RELIEF = 1.7          # the real relief is shown a little stronger than it is, so the hills read as hills
URBAN_FLATTEN = 0.8  # built-up ground is flatter than open ground


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache", type=Path, default=Path("/tmp/cgz_srtm"))
    args = parser.parse_args()
    city = json.loads((PROJECT / "sumo" / "city_map.json").read_text(encoding="utf-8"))
    geo = json.loads((PROJECT / "sumo" / "city_geo.json").read_text(encoding="utf-8"))
    half_x, half_z = city["half"]
    offset_x, offset_y = geo["projection"]["offset"]
    tile = load_srtm(args.cache)
    OUT.mkdir(exist_ok=True)
    half = EXTENT / 2.0
    step = EXTENT / GRID

    def world_to_latlon(x: float, z: float) -> tuple[float, float]:
        # world = SUMO - half; SUMO x = UTM x + offset_x, SUMO y = -UTM y + offset_y.
        return utm_inverse(x + half_x - offset_x, -((z + half_z) - offset_y))

    def to_grid(lat: float, lon: float) -> tuple[float, float]:
        ux, uy = utm_forward(lat, lon)
        x, z = ux + offset_x - half_x, -uy + offset_y - half_z
        return (x + half) / step, (z + half) / step

    corners = {key: world_to_latlon(*xz) for key, xz in {"nw": (-half, -half), "ne": (half, -half), "sw": (-half, half), "se": (half, half)}.items()}

    def latlon(u: float, v: float) -> tuple[float, float]:
        lat = (corners["nw"][0] * (1 - u) + corners["ne"][0] * u) * (1 - v) + (corners["sw"][0] * (1 - u) + corners["se"][0] * u) * v
        lon = (corners["nw"][1] * (1 - u) + corners["ne"][1] * u) * (1 - v) + (corners["sw"][1] * (1 - u) + corners["se"][1] * u) * v
        return lat, lon

    coarse = GRID // 8
    real_coarse = [[elevation(tile, *latlon((i + 0.5) / coarse, (j + 0.5) / coarse)) for i in range(coarse)] for j in range(coarse)]
    fill_voids(real_coarse)
    # The elevation data has 30 m cells: sample it coarsely and spread it smoothly so shores and slopes carry no terraces.
    surface = Image.new("F", (coarse, coarse))
    surface.putdata([value for row in real_coarse for value in row])
    surface = surface.resize((GRID, GRID), Image.BICUBIC)
    flat = list(surface.getdata())
    real = [flat[j * GRID:(j + 1) * GRID] for j in range(GRID)]
    city_sum, city_count = 0.0, 0
    for j in range(GRID):
        for i in range(GRID):
            x, z = (i + 0.5) * step - half, (j + 0.5) * step - half
            if abs(x) < half_x and abs(z) < half_z:
                city_sum += real[j][i]
                city_count += 1
    reference = city_sum / max(city_count, 1)
    sea = 0.0 - reference
    print(f"city reference elevation {reference:.1f} m; sea level at y = {sea:.1f} m")

    ratio = OUTPUT_GRID / GRID
    masks = rasterize_landuse(lambda lat, lon: tuple(value * ratio for value in to_grid(lat, lon)))
    # The streets of the city stand on land: where a pier or a causeway road runs into the lake the water is taken away under
    # it (the lake polygon is a coarse outline of a shore that is in places built out on piers).
    street_mask = Image.new("L", (OUTPUT_GRID, OUTPUT_GRID), 0)
    street_draw = ImageDraw.Draw(street_mask)
    scale_out = OUTPUT_GRID / EXTENT
    for edge in city["edges"].values() if "edges" in city else []:
        points = [((x - half_x + half) * scale_out, (y - half_z + half) * scale_out) for x, y in edge["shape"]]
        if len(points) >= 2:
            street_draw.line(points, fill=255, width=max(3, int(round(26.0 * scale_out))), joint="curve")
    masks["water"] = ImageChops.subtract(masks["water"], street_mask)
    low = {name: image.resize((GRID, GRID), Image.BOX) for name, image in masks.items()}
    water_mask = low["water"]
    wet_mask = low["wet"]
    # Banks: outside the built quay the lake's edge shelves into the water over about 60 m.
    bank = water_mask.filter(ImageFilter.GaussianBlur(10)).load()
    water_px, wet_px = water_mask.load(), wet_mask.load()
    islet = masks["islet"]
    islet_fat = islet.filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MaxFilter(9))
    causeway = ImageChops.subtract(islet, islet_fat)
    causeway_px = causeway.resize((GRID, GRID), Image.BOX).load()
    built_px = ImageChops.lighter(ImageChops.lighter(low["built"], low["paved"]), low["pitch"]).load()
    park_px = low["park"].load()
    detail = [value_noise(GRID, cell, seed) for cell, seed in ((64, 11), (22, 12), (8, 13))]

    heights = Image.new("F", (GRID, GRID))
    pixels = heights.load()
    water_cells = 0
    for j in range(GRID):
        for i in range(GRID):
            x, z = (i + 0.5) * step - half, (j + 0.5) * step - half
            dx = max(abs(x) - (half_x + PLATFORM_MARGIN), 0.0)
            dz = max(abs(z) - (half_z + PLATFORM_MARGIN), 0.0)
            distance = math.hypot(dx, dz)
            weight = smoothstep(0.0, BLEND_DISTANCE, distance)
            relative = (real[j][i] - reference) * RELIEF
            is_water = water_px[i, j] > 127
            bank_level = bank[i, j] / 255.0
            built = built_px[i, j] > 127
            if built:
                relative *= URBAN_FLATTEN
            elif not is_water:
                relative += (detail[0][j][i] * 1.8 + detail[1][j][i] * 0.8 + detail[2][j][i] * 0.3 - 1.45) * 0.35
            if not is_water:
                relative = max(relative, sea + 0.5)
            if causeway_px[i, j] > 100 and not is_water:
                relative = sea + 1.1
            if wet_px[i, j] > 127 and not is_water:
                relative = sea + 0.25
            if is_water:
                # Lake bed: a steep drop at the quay, a gentle shelf elsewhere, deeper towards the middle.
                depth = 0.8 + 3.2 * min(bank_level * 1.6, 1.0)
                relative = sea - depth
                water_cells += 1
            elif bank_level > 0.04 and distance > 0.0:
                relative = relative * (1.0 - bank_level) + (sea + 0.2) * bank_level
            height = relative if is_water else relative * weight
            if weight == 0.0 and not is_water:
                height = -0.15
            pixels[i, j] = height
    heights = heights.resize((OUTPUT_GRID, OUTPUT_GRID), Image.BICUBIC)
    with gzip.open(OUT / "height.f32.gz", "wb", compresslevel=9) as handle:
        handle.write(heights.tobytes())

    # Ground textures from the real land cover, at the full 3 m resolution.
    def smooth_mask(mask: Image.Image, blur: float) -> Image.Image:
        return mask.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: 255 if v > 127 else 0)

    water = smooth_mask(masks["water"], 3.0)
    shore = ImageChops.subtract(water.filter(ImageFilter.MaxFilter(9)), water)
    quay = ImageChops.subtract(water.filter(ImageFilter.MaxFilter(7)), water)
    platform = Image.new("L", (OUTPUT_GRID, OUTPUT_GRID), 0)
    scale = OUTPUT_GRID / EXTENT
    ImageDraw.Draw(platform).rectangle([(half - half_x - PLATFORM_MARGIN) * scale, (half - half_z - PLATFORM_MARGIN) * scale, (half + half_x + PLATFORM_MARGIN) * scale, (half + half_z + PLATFORM_MARGIN) * scale], fill=255)
    ground = Image.new("L", (OUTPUT_GRID, OUTPUT_GRID), GRASS)
    ground.paste(EARTH, mask=smooth_mask(masks["bare"], 1.0))
    ground.paste(PARK, mask=smooth_mask(ImageChops.lighter(masks["park"], masks["pitch"]), 1.0))
    built = smooth_mask(masks["built"], 1.0)
    ground.paste(EARTH, mask=built)
    # Inside the district the developed plots are lawns and gardens; the bare plots (brownfield, construction) stay bare earth.
    ground.paste(PARK, mask=ImageChops.multiply(built, ImageChops.subtract(platform, smooth_mask(masks["bare"], 1.0))))
    ground.paste(PAVING, mask=smooth_mask(masks["paved"], 0.8))
    ground.paste(SAND, mask=smooth_mask(masks["wet"], 1.5))
    ground.paste(SAND, mask=water)
    ground.paste(PAVING, mask=smooth_mask(causeway, 1.0))
    ground.paste(SAND, mask=shore)
    ground.paste(PAVING, mask=ImageChops.multiply(quay, platform))
    # Natural mottling: every ground blends a little into its neighbour ground, driven by smooth noise, so no flat patches.
    mottle = Image.new("L", (512, 512))
    field = value_noise(512, 16, 21)
    fine = value_noise(512, 14, 22)
    mottle.putdata([int(min(max((a * 0.85 + b * 0.15 - 0.35) * 1.7, 0.0), 0.7) * 255) for ra, rb in zip(field, fine) for a, b in zip(ra, rb)])
    mottle = mottle.resize((OUTPUT_GRID, OUTPUT_GRID), Image.BICUBIC)
    overlay_of = {GRASS: EARTH, EARTH: GRASS, PARK: GRASS, SAND: EARTH, ROCK: EARTH, PAVING: PAVING}
    base_bytes, blend_bytes = ground.tobytes(), mottle.tobytes()
    packed = array.array("I", (b << 27 | overlay_of[b] << 22 | (blend if b in (GRASS, EARTH, PARK) else 0) << 14 for b, blend in zip(base_bytes, blend_bytes)))
    with gzip.open(OUT / "control.u32.gz", "wb", compresslevel=9) as handle:
        handle.write(packed.tobytes())
    lo = min(pixels[i, j] for j in range(0, GRID, 4) for i in range(0, GRID, 4))
    hi = max(pixels[i, j] for j in range(0, GRID, 4) for i in range(0, GRID, 4))
    meta = {
        "source": "NASA SRTM 1 arc-second (tile N36E010) via the Mapzen/AWS terrain tiles; OpenStreetMap contributors (ODbL) for water and land use; Poly Haven CC0 textures",
        "extent": EXTENT, "samples": OUTPUT_GRID, "spacing": EXTENT / OUTPUT_GRID,
        "reference_elevation": round(reference, 2), "water_level": round(sea + 0.1, 2),
        "min_height": round(lo, 2), "max_height": round(hi, 2), "water_share": round(water_cells / (GRID * GRID), 4),
        "platform_half": [half_x + PLATFORM_MARGIN, half_z + PLATFORM_MARGIN],
        "grounds": ["scrub", "earth", "rock", "sand", "paving", "park"],
    }
    (OUT / "terrain.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    pack_textures()
    print(f"terrain written to {OUT}: heights {lo:.1f} .. {hi:.1f} m, water {meta['water_share'] * 100:.1f}% of the area")


if __name__ == "__main__":
    main()
