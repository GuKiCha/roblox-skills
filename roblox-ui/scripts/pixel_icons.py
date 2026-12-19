"""Pixel-art icons from ASCII grids, for the pixel UI theme.

    python pixel_icons.py --spec <icons.json> --out <dir> [--scale 8]

Spec: {"name": {"palette": {"K": "#100E18", "g": "#4CC850", ...},
                "grid": ["..KKKK..", ".KggggK.", ...]}}
"." is transparent. Each grid cell becomes a scale x scale block (nearest
neighbour), so the icon stays crisp at any UI size and matches PressStart2P.

WHY (2026-10-13, Chop for Eggs): the user asked for Cash and Chop Power icons in
the pixel HUD. The AI icon route (gen_icons_cf.py + icon_cutout.py) yields
painterly icons that clash with the pixel font, and it needs a GPU/API round
trip. A 16x16 grid is exact, reviewable as text and costs nothing.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image


def hex_rgba(h: str) -> tuple[int, int, int, int]:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16),
            int(h[6:8], 16) if len(h) == 8 else 255)


def render(icon: dict, scale: int) -> Image.Image:
    grid = icon["grid"]
    w = max(len(r) for r in grid)
    if any(len(r) != w for r in grid):
        raise SystemExit("every grid row must be the same width")
    pal = {k: hex_rgba(v) for k, v in icon["palette"].items()}
    img = Image.new("RGBA", (w, len(grid)), (0, 0, 0, 0))
    for y, row in enumerate(grid):
        for x, ch in enumerate(row):
            if ch == ".":
                continue
            if ch not in pal:
                raise SystemExit(f"char {ch!r} not in palette")
            img.putpixel((x, y), pal[ch])
    return img.resize((w * scale, len(grid) * scale), Image.NEAREST)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scale", type=int, default=8)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, icon in json.loads(Path(a.spec).read_text(encoding="utf-8")).items():
        p = out / f"{name}.png"
        render(icon, a.scale).save(p)
        print(f"{p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
