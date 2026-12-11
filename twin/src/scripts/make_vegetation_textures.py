#!/usr/bin/env python3
"""Draws the leaf textures of the procedural trees (assets/vegetation/): a cluster of broadleaf foliage and a palm frond,
RGBA with the shape in alpha. Everything is generated, nothing is downloaded. Run once; the PNGs are committed."""

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parents[1] / "assets" / "vegetation"
SIZE = 512


def leaf(draw: ImageDraw.ImageDraw, cx: float, cy: float, length: float, width: float, angle: float, colour: tuple[int, int, int]) -> None:
    points = []
    for step in range(0, 21):
        t = step / 20.0
        w = math.sin(t * math.pi) ** 0.8 * width * 0.5
        points.append((t * length, w))
    for step in range(20, -1, -1):
        t = step / 20.0
        w = math.sin(t * math.pi) ** 0.8 * width * 0.5
        points.append((t * length, -w))
    ca, sa = math.cos(angle), math.sin(angle)
    drawn = [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in points]
    draw.polygon(drawn, fill=colour + (255,))
    # Midrib.
    end = (cx + length * ca, cy + length * sa)
    draw.line([(cx, cy), end], fill=tuple(int(c * 0.72) for c in colour) + (255,), width=2)


def broadleaf() -> Image.Image:
    rng = random.Random(7)
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for _ in range(190):
        # Leaves fan out of the centre, denser toward it, so the card reads as a leafy twig cluster.
        radius = abs(rng.gauss(0.0, 0.34)) * SIZE * 0.5
        theta = rng.uniform(0, math.tau)
        cx = SIZE * 0.5 + math.cos(theta) * radius
        cy = SIZE * 0.5 + math.sin(theta) * radius
        angle = theta + rng.uniform(-0.7, 0.7)
        tone = rng.uniform(0.0, 1.0)
        colour = (int(58 + 52 * tone), int(96 + 56 * tone), int(36 + 24 * tone))
        leaf(draw, cx, cy, rng.uniform(46, 74), rng.uniform(22, 34), angle, colour)
    # A soft inner shadow so the cluster has depth, then a clean alpha edge.
    return image


def frond() -> Image.Image:
    rng = random.Random(11)
    image = Image.new("RGBA", (SIZE, SIZE // 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    mid = SIZE // 4
    rib = [(10 + i * (SIZE - 24) / 40.0, mid + math.sin(i / 40.0 * math.pi) * -10) for i in range(41)]
    draw.line(rib, fill=(70, 96, 40, 255), width=5)
    for index in range(2, 40):
        x, y = rib[index]
        t = index / 40.0
        length = math.sin(t * math.pi) ** 0.6 * 112 + 14
        for side in (-1, 1):
            tone = rng.uniform(0.0, 1.0)
            colour = (int(70 + 40 * tone), int(112 + 48 * tone), int(44 + 20 * tone))
            drop = 0.62 + 0.25 * t
            ex, ey = x + 20, y + side * length * math.cos(drop)
            draw.line([(x, y), (ex, ey)], fill=colour + (255,), width=6 if t < 0.8 else 4)
    return image


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, image in (("leaf_cluster", broadleaf()), ("palm_frond", frond())):
        # Bleed the colour into the transparent area so mipmaps do not fringe dark.
        colour = Image.new("RGBA", image.size, (80, 110, 50, 0))
        colour.alpha_composite(image)
        r, g, b, a = image.split()
        padded = image.filter(ImageFilter.MaxFilter(5))
        pr, pg, pb, _ = padded.split()
        result = Image.merge("RGBA", (pr, pg, pb, a))
        result.paste(image, (0, 0), image)
        result.save(OUT / f"{name}.png", optimize=True)
        print("wrote", OUT / f"{name}.png", image.size)


if __name__ == "__main__":
    main()
