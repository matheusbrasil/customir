#!/usr/bin/env python3
"""Draw the CUSTOMIR1..3 icons with zic.py (ms-plus-zic-icons.md): standard 72x97 + 102x128 frames, light design,
stock furniture (border, dot, four knobs, no footswitch), the name "CUSTOM / IR n" and a speaker-cabinet art.
Writes effect/icons/MBCSTIRn.ZIC plus 1:1 PNGs and 4x previews."""
import os, sys
from PIL import Image, ImageDraw
sys.path.insert(0, os.path.dirname(__file__))
import zic

ROOT = os.path.join(os.path.dirname(__file__), '..')
OUT = os.path.join(ROOT, 'effect', 'icons')
os.makedirs(OUT, exist_ok=True)


def cabinet(img, box, big):
    """Speaker cabinet: outlined box, one big cone with dust cap, two corner screws."""
    x0, y0, x1, y1 = box
    d = ImageDraw.Draw(img)
    w = 2 if big else 1
    d.rectangle((x0, y0, x1, y1), outline=0, width=w)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    r = (y1 - y0) // 2 - (3 if big else 2)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=0, width=w)
    r2 = r * 2 // 3
    d.ellipse((cx - r2, cy - r2, cx + r2, cy + r2), outline=0, width=1)
    rc = max(2, r // 4)
    d.ellipse((cx - rc, cy - rc, cx + rc, cy + rc), fill=0)
    s = 2 if big else 1
    m = 4 if big else 3
    for sx in (x0 + m, x1 - m - s + 1):
        for sy in (y0 + m, y1 - m - s + 1):
            d.rectangle((sx, sy, sx + s - 1, sy + s - 1), fill=0)


def make(n):
    frames = []
    for i, g in enumerate(zic.GEOM["standard"]):
        img = zic.draw_furniture(g, footswitch=False)
        size, top, bottom = zic.draw_name(img, g, f"CUSTOM|IR {n}")
        ax0, _, ax1, ay1 = g["art"]
        fy1 = g["size"][1] - (8 if i == 0 else 11)          # down into the free footswitch area
        y0 = bottom + (3 if i == 0 else 4)
        cw = (fy1 - y0) * 4 // 3                               # cabinet a little wider than tall
        cx = g["size"][0] // 2
        cabinet(img, (cx - cw // 2, y0, cx + cw // 2, fy1), i == 1)
        img = zic.to_1bit(img)
        img.save(os.path.join(OUT, f"MBCSTIR{n}_{i}.png"))
        img.resize((img.size[0] * 4, img.size[1] * 4), Image.NEAREST).save(
            os.path.join(OUT, f"preview_MBCSTIR{n}_{i}.png"))
        frames.append(img)
        print(f"  frame {i}: name size {size}, rows {top}-{bottom}")
    data = zic.encode(frames, 0, 0)
    p = os.path.join(OUT, f"MBCSTIR{n}.ZIC")
    open(p, "wb").write(data)
    print(p, len(data), "bytes", zic.lint(frames, 0, 0))


for n in (1, 2, 3):
    make(n)
