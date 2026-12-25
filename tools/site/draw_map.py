#!/usr/bin/env python3
"""Draws the website's map: `frontend/landing-v2/img/map/terrain.svg`.

The product page shows a software system as a place: its parts are towns, work travels the roads
between them. This script makes the ground they stand on. It builds a height field (a few hills
plus smooth noise, all from a fixed seed), cuts it into levels with marching squares and writes
one closed shape per level: sea floor, land and hills. The towns, roads and routes are not here;
they are inline SVG in index.html, on the same 1600 x 900 grid, so they are text a reader and a
screen reader can reach.

    python tools/site/draw_map.py            # write the file
    python tools/site/draw_map.py --check    # exit 1 if the file on disk is not what this draws

Needs numpy. Nothing at run time depends on this script.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parents[2] / "frontend" / "landing-v2" / "img" / "map" / "terrain.svg"
W, H, STEP = 1600, 900, 8

#: Hills and hollows: x, y, radius x, radius y, height.
HILLS = [
    (1130, 430, 360, 290, 1.02), (1240, 250, 130, 100, .95), (1010, 560, 150, 95, .70),
    (1400, 520, 120, 150, .78), (880, 330, 110, 90, .42), (1180, 700, 170, 80, .40),
    (1500, 290, 90, 80, .40), (1120, 420, 90, 70, -.42), (1290, 610, 80, 60, -.40),
    (690, 640, 80, 46, .62), (640, 200, 52, 40, .56), (330, 780, 120, 60, .66), (150, 130, 130, 80, .62),
    (1590, 800, 90, 60, .60),
]
#: Cut heights. The first group is sea floor, the rest is land from the shore up.
SEA = [-.02, .08, .18]
LAND = [.30, .42, .54, .66, .78, .90, 1.02, 1.14, 1.26, 1.38, 1.50, 1.62]


def field() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    xs = np.arange(-2 * STEP, W + 3 * STEP, STEP, dtype=float)
    ys = np.arange(-2 * STEP, H + 3 * STEP, STEP, dtype=float)
    X, Y = np.meshgrid(xs, ys)
    Z = np.zeros_like(X)
    for cx, cy, rx, ry, h in HILLS:
        Z += h * np.exp(-(((X - cx) / rx) ** 2 + ((Y - cy) / ry) ** 2))
    rng = np.random.default_rng(14)
    for wave, amp in ((330, .085), (170, .065), (90, .038), (52, .014)):
        for _ in range(7):
            a, p = rng.uniform(0, 2 * np.pi, 2)
            Z += amp / 2.4 * np.sin((X * np.cos(a) + Y * np.sin(a)) * 2 * np.pi / wave + p)
    # Every shape must close inside the frame's margin.
    Z[0, :] = Z[-1, :] = Z[:, 0] = Z[:, -1] = -9
    return xs, ys, Z


def loops(xs, ys, Z, level) -> list[list[tuple[float, float]]]:
    """Marching squares: the closed outlines of `Z > level`."""
    nxt: dict = {}
    rows, cols = Z.shape

    def point(key):
        kind, r, c = key
        r2, c2 = (r, c + 1) if kind == "h" else (r + 1, c)
        a, b = Z[r, c], Z[r2, c2]
        t = float((level - a) / (b - a))
        t = min(max(t, .02), .98)
        return (xs[c] + (xs[c2] - xs[c]) * t, ys[r] + (ys[r2] - ys[r]) * t)

    for r in range(rows - 1):
        for c in range(cols - 1):
            tl, tr, br, bl = (Z[r, c] > level, Z[r, c + 1] > level, Z[r + 1, c + 1] > level, Z[r + 1, c] > level)
            if tl == tr == br == bl:
                continue
            top, right, bottom, left = ("h", r, c), ("v", r, c + 1), ("h", r + 1, c), ("v", r, c)
            # Walk the cell clockwise; land is on the right hand of every segment.
            corners = [(tl, tr, top), (tr, br, right), (br, bl, bottom), (bl, tl, left)]
            ins = [e for a, b, e in corners if not a and b]
            outs = [e for a, b, e in corners if a and not b]
            if len(ins) == 1:
                nxt[outs[0]] = ins[0]
            else:  # a saddle: keep the two corners apart
                for e in outs:
                    i = [x[2] for x in corners].index(e)
                    nxt[e] = corners[(i - 1) % 4][2]
    out = []
    while nxt:
        start, cur = next(iter(nxt.items()))
        path = [start]
        del nxt[start]
        while cur != start and cur in nxt:
            path.append(cur)
            cur = nxt.pop(cur)
        out.append([point(k) for k in path])
    return out


def area(p) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1]))) / 2


def smooth_path(p) -> str:
    """Every second point, joined by quadratic curves through the midpoints."""
    q = p[::2] if len(p) > 14 else p
    mid = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(q, q[1:] + q[:1])]
    px, py = round(mid[-1][0]), round(mid[-1][1])
    s = f"M{px} {py}"
    for c, m in zip(q, mid):
        cx, cy, mx, my = round(c[0]), round(c[1]), round(m[0]), round(m[1])
        s += f"q{cx - px} {cy - py} {mx - px} {my - py}".replace(" -", "-")
        px, py = mx, my
    return s + "z"


def draw() -> str:
    xs, ys, Z = field()

    def shape(level, least):
        return "".join(smooth_path(p) for p in loops(xs, ys, Z, level) if len(p) > 5 and area(p) > least)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">',
        "<title>Terrain</title>",
        "<style>",
        ".w{fill:#a9d8e7}.s0{fill:#b5deeb}.s1{fill:#c1e5ef}.s2{fill:#d0ecf3}",
        ".g{stroke:#13242e;stroke-opacity:.13;fill:none}",
        ".d{fill:#5d3a1c;fill-opacity:.17}.l{stroke:#a8551b;stroke-opacity:.55;stroke-width:1}",
    ]
    ramp = [("#fbfbf2", "#1b3440"), ("#f9f5e3", "#203c48"), ("#f7efd4", "#264550"), ("#f4e7c4", "#2d4e58"),
            ("#f0ddb2", "#355760"), ("#ebd2a0", "#3e6067"), ("#e6c68e", "#486a6e"), ("#e0b97c", "#537475"),
            ("#d9ab6b", "#5f7e7c"), ("#d29d5c", "#6b8883"), ("#ca904f", "#78928a"), ("#c28445", "#859c91")]
    out += [f".h{i}{{fill:{day}}}" for i, (day, _) in enumerate(ramp)]
    out.append("@media(prefers-color-scheme:dark){.w{fill:#0a171e}.s0{fill:#0c1c24}.s1{fill:#0e222b}.s2{fill:#122a34}"
               ".g{stroke:#bfe3ee;stroke-opacity:.10}.d{fill:#000;fill-opacity:.32}.l{stroke:#e3a06b;stroke-opacity:.42}")
    out += [f".h{i}{{fill:{night}}}" for i, (_, night) in enumerate(ramp)]
    out.append("}</style>")
    out.append(f'<path class="w" d="M0 0h{W}v{H}H0z"/>')
    out += [f'<path class="s{i}" d="{shape(v, 900)}"/>' for i, v in enumerate(SEA)]
    grid = "".join(f"M{x} 0v{H}" for x in range(100, W, 200)) + "".join(f"M0 {y}h{W}" for y in range(50, H, 200))
    out.append(f'<path class="g" d="{grid}"/>')
    for i, v in enumerate(LAND):
        d = shape(v, 500)
        if d:
            # The same outline, dropped towards the lower right: each level lies on the one below.
            out.append(f'<path class="d" d="{d}" transform="translate({4 if i else 6} {6 if i else 9})"/>'
                       f'<path class="h{i} l" d="{d}"/>')
    return "\n".join(out) + "\n</svg>\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    svg = draw()
    if args.check:
        same = OUT.is_file() and OUT.read_text(encoding="utf-8") == svg
        print("terrain.svg is current" if same else "terrain.svg is stale: run tools/site/draw_map.py")
        return 0 if same else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(svg, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.name}: {len(svg)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
