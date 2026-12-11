#!/usr/bin/env python3
"""Draws the paving of the city (assets/urban/): pavement slabs with joints, wear and grain, and plain kerb concrete.
Seamless, generated here, nothing downloaded. Run once; the PNGs are committed."""

import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

OUT = Path(__file__).resolve().parents[1] / "assets" / "urban"
SIZE = 1024


def tile_noise(size: int, cells: int, seed: int) -> Image.Image:
    rng = random.Random(seed)
    lattice = Image.new("L", (cells, cells))
    lattice.putdata([rng.randrange(256) for _ in range(cells * cells)])
    three = Image.new("L", (cells * 3, cells * 3))
    for ix in range(3):
        for iy in range(3):
            three.paste(lattice, (ix * cells, iy * cells))
    return three.resize((size * 3, size * 3), Image.BICUBIC).crop((size, size, size * 2, size * 2))


def normal_from(height: Image.Image, strength: float) -> Image.Image:
    nx = ImageChops.subtract(ImageChops.offset(height, -1, 0), ImageChops.offset(height, 1, 0), scale=1.0 / strength, offset=128)
    ny = ImageChops.subtract(ImageChops.offset(height, 0, 1), ImageChops.offset(height, 0, -1), scale=1.0 / strength, offset=128)
    return Image.merge("RGB", (nx, ny, Image.new("L", height.size, 220)))


def slabs(count: int, seed: int) -> tuple[Image.Image, Image.Image]:
    """count x count slabs: each its own shade, hairline joints, grain, the odd stain."""
    rng = random.Random(seed)
    cell = SIZE // count
    albedo = Image.new("RGB", (SIZE, SIZE))
    draw = ImageDraw.Draw(albedo)
    for ix in range(count):
        for iy in range(count):
            shade = rng.uniform(0.86, 1.0)
            warm = rng.uniform(-0.02, 0.03)
            colour = (int(176 * shade * (1 + warm)), int(174 * shade), int(168 * shade * (1 - warm)))
            draw.rectangle([ix * cell, iy * cell, (ix + 1) * cell, (iy + 1) * cell], fill=colour)
    grain = tile_noise(SIZE, 256, seed + 1).point(lambda v: 228 + int((v - 128) * 0.12))
    mottle = tile_noise(SIZE, 14, seed + 2).point(lambda v: 232 + int((v - 128) * 0.10))
    shade_map = ImageChops.multiply(grain, mottle).point(lambda v: min(255, int(v * 1.18)))
    albedo = ImageChops.multiply(albedo, Image.merge("RGB", (shade_map, shade_map, shade_map)))
    # Joints: dark, narrow, with a lighter lip.
    joints = Image.new("L", (SIZE, SIZE), 255)
    jd = ImageDraw.Draw(joints)
    for i in range(count):
        jd.line([(i * cell, 0), (i * cell, SIZE)], fill=40, width=5)
        jd.line([(0, i * cell), (SIZE, i * cell)], fill=40, width=5)
    joints = joints.filter(ImageFilter.GaussianBlur(1.4))
    albedo = ImageChops.multiply(albedo, Image.merge("RGB", (joints.point(lambda v: 120 + v // 2),) * 3))
    height = ImageChops.multiply(ImageChops.add(grain, mottle.point(lambda v: v // 4)), joints.point(lambda v: 90 + int(v * 0.64)))
    return albedo, height


def concrete(seed: int) -> tuple[Image.Image, Image.Image]:
    grain = tile_noise(SIZE, 300, seed).point(lambda v: 226 + int((v - 128) * 0.14))
    mottle = tile_noise(SIZE, 9, seed + 1).point(lambda v: 230 + int((v - 128) * 0.12))
    shade = ImageChops.multiply(grain, mottle).point(lambda v: min(255, int(v * 1.18)))
    albedo = Image.merge("RGB", (shade.point(lambda v: int(v * 0.74)), shade.point(lambda v: int(v * 0.73)), shade.point(lambda v: int(v * 0.70))))
    return albedo, grain


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (albedo, height), strength in (("pavement", slabs(4, 5), 1.6), ("concrete", concrete(9), 3.5)):
        albedo.save(OUT / f"{name}_alb.png", optimize=True)
        normal_from(ImageOps.autocontrast(height), strength).save(OUT / f"{name}_nrm.png", optimize=True)
        Image.new("L", (SIZE, SIZE), 215).save(OUT / f"{name}_rough.png", optimize=True)
        print("wrote", name)


if __name__ == "__main__":
    main()
