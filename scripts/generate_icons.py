#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate Football Pulse PWA icons (SVG + PNG) — run once, outputs into ./icons."""
import math
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "icons"
ICONS.mkdir(exist_ok=True)

SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <radialGradient id="bg" cx="78%" cy="12%" r="95%">
      <stop offset="0%" stop-color="#3a1c0c"/>
      <stop offset="55%" stop-color="#181d21"/>
      <stop offset="100%" stop-color="#111518"/>
    </radialGradient>
    <linearGradient id="pulse" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#FF7A18"/>
      <stop offset="100%" stop-color="#FFB347"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="112" fill="url(#bg)"/>
  <circle cx="256" cy="256" r="176" fill="none" stroke="url(#pulse)" stroke-width="26"/>
  <path d="M118 272h70l34-84 52 168 38-104 26 46h62" fill="none" stroke="#f4f1ec" stroke-width="26" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def radial_bg(size):
    img = Image.new("RGB", (size, size), (17, 21, 24))
    px = img.load()
    cx, cy = size * 0.78, size * 0.12
    maxd = math.hypot(size * 0.95, size * 0.95)
    c0, c1, c2 = (58, 28, 12), (24, 29, 33), (17, 21, 24)
    for y in range(size):
        for x in range(size):
            t = min(1.0, math.hypot(x - cx, y - cy) / maxd)
            if t < 0.55:
                col = lerp(c0, c1, t / 0.55)
            else:
                col = lerp(c1, c2, (t - 0.55) / 0.45)
            px[x, y] = col
    return img


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return m


def make_icon(size: int, path: Path):
    s = 4  # supersample
    S = size * s
    img = radial_bg(S).convert("RGBA")

    # gradient ring (drawn as many small arcs interpolating colour)
    ring = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    R = int(S * 0.344)          # radius of the circle
    W = int(S * 0.051)          # stroke width
    cx = cy = S // 2
    steps = 90
    for i in range(steps):
        a0 = -90 + 360 * i / steps
        a1 = -90 + 360 * (i + 1) / steps + 1
        t = i / (steps - 1)
        col = lerp((255, 122, 24), (255, 179, 71), t)
        rd.arc((cx - R, cy - R, cx + R, cy + R), a0, a1, fill=col + (255,), width=W)

    # pulse polyline (white)
    pts = [(0.231, 0.531), (0.368, 0.531), (0.434, 0.367), (0.536, 0.695),
           (0.610, 0.492), (0.661, 0.582), (0.782, 0.582)]
    pts = [(x * S, y * S) for x, y in pts]
    pulse = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pulse)
    lw = int(S * 0.051)
    pd.line(pts, fill=(244, 241, 236, 255), width=lw, joint="curve")
    for x, y in pts:
        pd.ellipse((x - lw / 2, y - lw / 2, x + lw / 2, y + lw / 2), fill=(244, 241, 236, 255))

    img = Image.alpha_composite(img, ring)
    img = Image.alpha_composite(img, pulse)

    mask = rounded_mask(S, int(S * 0.219))
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    out = out.resize((size, size), Image.LANCZOS)
    out.save(path, "PNG", optimize=True)


if __name__ == "__main__":
    (ICONS / "icon.svg").write_text(SVG, encoding="utf-8")
    make_icon(192, ICONS / "icon-192.png")
    make_icon(512, ICONS / "icon-512.png")
    make_icon(180, ICONS / "apple-touch-icon.png")
    print("icons written to", ICONS)
