#!/usr/bin/env python3
"""zic.py - read, write and draw Zoom MS+ effect icons (.ZIC files).

Needs Python 3.8+ and Pillow 10.1+ (pip install pillow). MIT license.

  zic.py template PREFIX [--geom standard|amp|wide80] [--name "TEXT"|"TWO|LINES"]
                  [--dark] [--gap] [--font FILE.ttf] [--no-footswitch] [--no-dot]
                  [--layout N]            -> PREFIX_0.png, PREFIX_1.png, PREFIX.ZIC
  zic.py encode  OUT.ZIC SMALL.png LARGE.png [--dark] [--layout N] [--lift Y0-Y1]
                  [--force]
  zic.py darken  PREFIX SMALL.png LARGE.png [--gap]  -> dark-bodied PREFIX_0/1.png
  zic.py decode  ICON.ZIC PREFIX [--scale N]         -> PREFIX_0.png, PREFIX_1.png
  zic.py check   ICON.ZIC [...]                      -> header, size and style checks
  zic.py roundtrip DIR               -> decode+encode every *.ZIC, must be identical

PNG convention everywhere: black pixel = ink = a SET bit in the file,
white = paper = a clear bit. PNGs are written and read exactly as the
pedal shows them (no polarity flip is ever applied).
"""
import glob
import os
import struct
import sys

from PIL import Image, ImageDraw, ImageFont

MAGIC = b"ZBMP"
TABLE_LEN = 0x18          # every stock two-frame icon: 6 slots of 4 bytes

# ----------------------------------------------------------------- format

def decode(data):
    """bytes -> (frames, invert, layout, table_len). frames: list of
    Pillow '1' images in stored (= displayed) polarity."""
    if data[:4] != MAGIC:
        raise ValueError("not a ZIC: magic is %r" % data[:4])
    (tlen,) = struct.unpack_from("<I", data, 4)
    sizes, off = [], 8
    while off + 4 <= 8 + tlen:
        w, h = struct.unpack_from("<HH", data, off)
        if w == 0 or h == 0:      # the flag word's slot: its 2nd u16 is always 0
            break
        sizes.append((w, h))
        off += 4
    flag_off = 8 + 4 * len(sizes)
    word = struct.unpack_from("<H", data, flag_off)[0] if flag_off + 2 <= 8 + tlen else 0
    pos, frames = 8 + tlen, []
    for w, h in sizes:
        stripes = (h + 7) // 8
        n = w * stripes
        chunk = data[pos:pos + n]
        if len(chunk) != n:
            raise ValueError("truncated pixel data for %dx%d frame" % (w, h))
        img = Image.new("1", (w, h), 1)
        px = img.load()
        for s in range(stripes):
            for x in range(w):
                byte = chunk[s * w + x]
                for k in range(8):
                    y = s * 8 + k
                    if y < h and (byte >> k) & 1:
                        px[x, y] = 0
        frames.append(img)
        pos += n
    if pos != len(data):
        raise ValueError("file is %d bytes, frames end at %d" % (len(data), pos))
    return frames, word & 0xFF, word >> 8, tlen


def _grey(img):
    """Any Pillow image -> 'L'. Transparent pixels become white paper."""
    if img.mode == "P":
        img = img.convert("RGBA")
    if img.mode in ("RGBA", "LA"):
        rgba = img.convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", rgba.size, (255, 255, 255, 255)), rgba)
    return img.convert("L")


def to_1bit(img):
    """Any Pillow image -> '1' with a hard 50 % threshold, no dithering."""
    if img.mode == "1":
        return img
    return _grey(img).point(lambda v: 255 if v >= 128 else 0).convert("1")


def grey_count(img):
    """How many pixels are neither pure black nor pure white."""
    return 0 if img.mode == "1" else sum(_grey(img).histogram()[1:255])


def encode(frames, invert=0, layout=0, table_len=TABLE_LEN):
    """frames (any Pillow images, black = ink) -> ZIC bytes."""
    if not 4 * len(frames) + 2 <= table_len:
        raise ValueError("frame table too small for %d frames" % len(frames))
    head = bytearray(MAGIC + struct.pack("<I", table_len))
    table = bytearray(table_len)
    for i, f in enumerate(frames):
        struct.pack_into("<HH", table, 4 * i, f.size[0], f.size[1])
    struct.pack_into("<H", table, 4 * len(frames), (layout << 8) | (invert & 0xFF))
    body = bytearray()
    for f in frames:
        f = to_1bit(f)
        w, h = f.size
        px = f.load()
        for s in range((h + 7) // 8):
            for x in range(w):
                byte = 0
                for k in range(8):
                    y = s * 8 + k
                    if y < h and px[x, y] == 0:
                        byte |= 1 << k
                body.append(byte)
    return bytes(head + table + body)

# --------------------------------------------------------------- geometry
# Measured from the 636 stock icons. Coordinates are pixels, (0,0) top left.
# All furniture is drawn with fixed glyphs and integer maths, so it comes
# out the same on every Pillow version. Only the name text depends on the
# font and the Pillow version.

# The knob is this tool's own drawing: a filled disc with a light pointer
# slot at 12 o'clock (light polarity; a dark icon stores the exact negative).
# It is one pixel smaller all round than the knob in stock icons (13 and 19
# pixels across, against 15 and 21), so the four knobs stay apart.
def _knob(n, r2, slot_w, slot_top):
    c = n // 2
    rows = []
    for y in range(n):
        row = ""
        for x in range(n):
            dx, dy = x - c, y - c
            slot = abs(dx) <= slot_w and slot_top <= y <= c
            row += "#" if dx * dx + dy * dy <= r2 and not slot else "."
        rows.append(row)
    return tuple(rows)


KNOB_S = _knob(15, 40, 0, 3)    # small frames: 15x15 grid, centre at (7,7)
KNOB_L = _knob(21, 90, 1, 4)    # large frames: 21x21 grid, centre at (10,10)
DOT_S = ("..#####..", ".#######.", "#########", "#########", "#########",
         "#########", "#########", ".#######.", "..#####..")
DOT_L = ("...####...", ".########.", ".########.", "##########", "##########",
         "##########", "##########", ".########.", ".########.", "...####...")
DOT_A = (".#####.", "#######", "#######", "#######", "#######", "#######", ".#####.")


def _g(size, border, dot, knob_y, knob_xs, fsw, name, art):
    return dict(size=size, border=border, dot=dot, knob_y=knob_y,
                knob_xs=knob_xs, fsw=fsw, name=name, art=art)

# dot: (x, y, glyph) with x, y the glyph's top-left pixel, or None.
# fsw: footswitch centre in HALF pixels (2*x, 2*y), or None.
# name / art: suggested boxes (x0, y0, x1, y1), inclusive.
GEOM = {
    # 72x97 + 102x128: every effect on MS-50G+/60B+/70CDR+/200D+, and the
    # non-amp effects on the MS-80IR+
    "standard": (
        _g((72, 97), 2, (31, 5, DOT_S), 25, (11, 27, 43, 59), (71, 170),
           (6, 35, 65, 49), (6, 51, 65, 76)),
        _g((102, 128), 3, (46, 7, DOT_L), 33, (16, 39, 62, 85), (104, 224),
           (8, 46, 93, 69), (8, 71, 93, 98)),
    ),
    # 97x97 + 128x128: preamp/amp effects (effect-id group 4) on MS-50G+/200D+
    "amp": (
        _g((97, 97), 2, (45, 3, DOT_A), 26, (18, 38, 58, 78), (96, 170),
           (6, 36, 90, 50), (6, 52, 90, 76)),
        _g((128, 128), 3, (59, 5, DOT_L), 33, (25, 51, 77, 103), (128, 222),
           (8, 46, 119, 69), (8, 71, 119, 97)),
    ),
    # 102x97 + 134x128: amp effects on the MS-80IR+ (layout byte 3). Stock
    # draws an amp cabinet here: no dot, no footswitch.
    "wide80": (
        _g((102, 97), 2, None, 22, (20, 40, 60, 80), None,
           (6, 32, 95, 46), (6, 48, 95, 90)),
        _g((134, 128), 3, None, 30, (29, 54, 79, 104), None,
           (8, 43, 125, 66), (8, 68, 125, 119)),
    ),
}
KNOWN_SIZES = {tuple(g["size"] for g in v): k for k, v in GEOM.items()}

# Border corners (mirrored into all four corners): pixels left as paper
# outside the rounded corner, and one extra ink pixel inside it.
CORNER_CLEAR = {2: [(0, 0), (1, 0), (0, 1)],
                3: [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (0, 2)]}
CORNER_INNER = {2: [(2, 2)], 3: [(3, 3)]}
# Footswitch: two rings, as (min, max) of 4*d^2 from the centre.
FSW_RINGS = {2: [(132, 182), (46, 77)], 3: [(361, 520), (125, 219)]}


def _mirror(w, h, pts):
    out = set()
    for x, y in pts:
        out |= {(x, y), (w - 1 - x, y), (x, h - 1 - y), (w - 1 - x, h - 1 - y)}
    return out


def _border_w(h):
    return 2 if h < 100 else 3


def edge_sets(w, h, b):
    """(outside, border): the paper corners and the border-ring pixels."""
    outside = _mirror(w, h, CORNER_CLEAR[b])
    border = {(x, y) for x in range(w) for y in range(h)
              if min(x, y, w - 1 - x, h - 1 - y) < b}
    border = (border - outside) | _mirror(w, h, CORNER_INNER[b])
    return outside, border


def _stamp(px, glyph, x0, y0):
    for dy, row in enumerate(glyph):
        for dx, ch in enumerate(row):
            px[x0 + dx, y0 + dy] = 0 if ch == "#" else 255


def draw_furniture(g, footswitch=True, dot=True):
    """A light (black ink on white) 'L' frame with the stock furniture."""
    w, h = g["size"]
    b = g["border"]
    img = Image.new("L", (w, h), 255)
    px = img.load()
    for x, y in edge_sets(w, h, b)[1]:
        px[x, y] = 0
    if dot and g["dot"]:
        _stamp(px, g["dot"][2], g["dot"][0], g["dot"][1])
    knob = KNOB_S if b == 2 else KNOB_L
    r = len(knob) // 2
    for cx in g["knob_xs"]:
        _stamp(px, knob, cx - r, g["knob_y"] - r)
    if footswitch and g["fsw"]:
        cx2, cy2 = g["fsw"]
        for y in range(h):
            for x in range(w):
                d = (2 * x - cx2) ** 2 + (2 * y - cy2) ** 2
                if any(lo <= d <= hi for lo, hi in FSW_RINGS[b]):
                    px[x, y] = 0
    return img


def _font(font_file, size):
    if font_file:
        return ImageFont.truetype(font_file, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        raise ValueError("this Pillow is too old for the built-in scalable font: "
                         "upgrade to Pillow 10.1+ or pass --font FILE.ttf")


def _line(text, font, strikes, track):
    """One line of 1-bit text as a tight 'L' mask (255 = ink)."""
    scratch = Image.new("L", (40 * len(text) + 80, 120), 0)
    d = ImageDraw.Draw(scratch)
    d.fontmode = "1"                      # never anti-alias: see the guide
    x = 20
    for ch in text:
        for k in range(strikes):
            d.text((x + k, 20), ch, font=font, fill=255)
        x += int(round(d.textlength(ch, font=font))) + strikes - 1 + track
    box = scratch.getbbox()
    return scratch.crop(box) if box else None


def draw_name(img, g, text, font_file=None, max_size=None):
    """Letter the name: 1-bit, centred, the largest size that fits.
    - "A|B" makes two lines; extra lines run down into the art box.
    - Strokes are thickened by re-drawing each letter 1 px to the right
      (2 strikes in the small frame, 3 in the large frame; fewer when the
      text gets small, so letters do not fill in).
    - Letters get 1 px of extra spacing while that still fits.
    Returns (font size, top row, bottom row) of the drawn text."""
    lines = [t for t in text.split("|") if t.strip()]
    x0, y0, x1, y1 = g["name"]
    if len(lines) > 1:
        y1 = g["art"][3]
    small = g["border"] == 2
    gap = 2 if small else 3
    for size in range(max_size or (20 if small else 28), 6, -1):
        font = _font(font_file, size)
        strikes = max(1, min(2 if small else 3, size // 5))
        for track in (1, 0):
            masks = [_line(t, font, strikes, track) for t in lines]
            if any(m is None for m in masks):
                raise ValueError("name %r has nothing to draw" % text)
            tw = max(m.size[0] for m in masks)
            th = sum(m.size[1] for m in masks) + gap * (len(masks) - 1)
            if tw > x1 - x0 + 1 or th > y1 - y0 + 1:
                continue
            y = top = y0 + ((y1 - y0 + 1 - th) // 2 if len(masks) == 1 else 0)
            for m in masks:
                img.paste(0, (x0 + (x1 - x0 + 1 - m.size[0]) // 2, y), m)
                y += m.size[1] + gap
            return size, top, y - gap - 1
    raise ValueError("name %r does not fit %s: shorten it or split it with |"
                     % (text, (x0, y0, x1, y1)))


def make_dark(light, gap=False):
    """Dark-bodied version of a light frame, the way stock stores it: the
    border ring stays ink, the corners outside it stay paper, everything
    inside the border is inverted. gap=True leaves a 1 px paper line just
    inside the border (the other stock dark style). Border width follows
    the frame height: 2 px for the 97-high frame, 3 px for the 128-high."""
    w, h = light.size
    b = _border_w(h)
    outside, border = edge_sets(w, h, b)
    gapset = _mirror(w, h, [(b + 1, b + 1)]) if gap else set()
    src = to_1bit(light).load()
    out = Image.new("1", (w, h), 1)
    px = out.load()
    for x in range(w):
        for y in range(h):
            if (x, y) in outside:
                px[x, y] = 1
            elif (x, y) in border:
                px[x, y] = 0
            elif gap and (min(x, y, w - 1 - x, h - 1 - y) == b or (x, y) in gapset):
                px[x, y] = 1
            else:
                px[x, y] = 0 if src[x, y] else 1
    return out


def lift(img, y0, y1):
    """Move rows y0..y1 up by one pixel; the row they cover (y0-1) moves
    to y1, so nothing is lost. Used for narrow art in the MS-80IR+ amp slot."""
    img = to_1bit(img)
    out = img.copy()
    out.paste(img.crop((0, y0, img.size[0], y1 + 1)), (0, y0 - 1))
    out.paste(img.crop((0, y0 - 1, img.size[0], y0)), (0, y1))
    return out


def lint(frames, invert, layout):
    """Style warnings (a list of strings). None of them makes a file invalid."""
    notes = []
    kind = KNOWN_SIZES.get(tuple(f.size for f in frames))
    if kind is None:
        notes.append("unusual frame sizes %s: not one of the three stock pairs"
                     % [f.size for f in frames])
        return notes
    if kind == "wide80" and layout == 0:
        notes.append("wide MS-80IR+ frames with layout 0: the live knobs will sit "
                     "left of the painted ones; use layout 3")
    if kind != "wide80" and layout not in (0, 4):
        notes.append("layout %d on %s frames: expected 0 (or 4 for the MS-80IR+ amp slot)"
                     % (layout, kind))
    for i, f in enumerate(frames):
        w, h = f.size
        px = to_1bit(f).load()
        ink = sum(px[x, y] == 0 for x in range(w) for y in range(h)) / float(w * h)
        if ink > 0.6 and not invert:
            notes.append("frame %d is mostly ink but invert=0: a dark design needs --dark" % i)
        if ink < 0.4 and invert:
            notes.append("frame %d is mostly paper but invert=1: is this a light design?" % i)
        if kind == "wide80":
            continue
        ring = [(x, y) for x in range(12, w - 12) for y in (0, h - 1)]
        ring += [(x, y) for y in range(12, h - 12) for x in (0, w - 1)]
        if sum(px[p] == 0 for p in ring) < 0.9 * len(ring):
            notes.append("frame %d: the outer border is not dark all round" % i)
        if all(px[p] == 0 for p in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]):
            notes.append("frame %d: the four corner pixels are ink (stock leaves them paper)" % i)
    return notes

# -------------------------------------------------------------------- CLI

def _arg(argv, flag, default=None):
    if flag in argv:
        i = argv.index(flag)
        val = argv[i + 1]
        del argv[i:i + 2]
        return val
    return default


def _flag(argv, flag):
    if flag in argv:
        argv.remove(flag)
        return True
    return False


def _report(frames, invert, layout):
    for note in lint(frames, invert, layout):
        print("  note: " + note)


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, argv = argv[0], list(argv[1:])
    if cmd == "decode":
        scale = int(_arg(argv, "--scale", "1"))
        frames, inv, lay, tlen = decode(open(argv[0], "rb").read())
        print("%s: %s invert=%d layout=%d" % (argv[0], [f.size for f in frames], inv, lay))
        for i, f in enumerate(frames):
            if scale > 1:
                f = f.resize((f.size[0] * scale, f.size[1] * scale), Image.NEAREST)
            f.save("%s_%d.png" % (argv[1], i))
        if scale > 1:
            print("  scaled previews are for looking at only: encode needs 1:1 PNGs")
        return 0
    if cmd == "encode":
        dark, force = _flag(argv, "--dark"), _flag(argv, "--force")
        layout, rows = int(_arg(argv, "--layout", "0")), _arg(argv, "--lift")
        out, pngs = argv[0], argv[1:]
        if not out.upper().endswith(".ZIC") or not pngs:
            raise ValueError("usage: encode OUT.ZIC SMALL.png LARGE.png")
        frames = [Image.open(p) for p in pngs]
        sizes = tuple(f.size for f in frames)
        if sizes not in KNOWN_SIZES and not force:
            raise ValueError(
                "frame sizes %s are not a stock pair (small first: 72x97+102x128, "
                "97x97+128x128 or 102x97+134x128). Scaled preview? Wrong order? "
                "--force writes it anyway." % (list(sizes),))
        for p, f in zip(pngs, frames):
            n = grey_count(f)
            if n:
                print("  note: %s has %d grey pixels; they are cut at 50 %%. "
                      "Draw in pure black and white." % (p, n))
        if rows:
            y0, y1 = (int(v) for v in rows.split("-"))
            frames[-1] = lift(frames[-1], y0, y1)
        elif layout == 4:
            print("  note: layout 4 without --lift 22-44: a sliver of each painted "
                  "knob will show under the live knobs")
        data = encode(frames, 1 if dark else 0, layout)
        open(out, "wb").write(data)
        print("%s: %d bytes, invert=%d layout=%d" % (out, len(data), dark, layout))
        _report(frames, 1 if dark else 0, layout)
        return 0
    if cmd == "template":
        geom = _arg(argv, "--geom", "standard")
        name, font = _arg(argv, "--name"), _arg(argv, "--font")
        dark, gap = _flag(argv, "--dark"), _flag(argv, "--gap")
        nofsw, nodot = _flag(argv, "--no-footswitch"), _flag(argv, "--no-dot")
        layout = int(_arg(argv, "--layout", "3" if geom == "wide80" else "0"))
        if geom not in GEOM:
            raise ValueError("--geom must be one of %s" % ", ".join(GEOM))
        prefix, frames = argv[0], []
        for i, g in enumerate(GEOM[geom]):
            img = draw_furniture(g, footswitch=not nofsw, dot=not nodot)
            if not name and i == 0:
                print("no --name: the pedal draws no name, so letter one into both PNGs")
            if name:
                size, top, bottom = draw_name(img, g, name, font)
                print("frame %d: name at font size %d, rows %d-%d; art is free from row %d"
                      % (i, size, top, bottom, max(bottom + 2, g["art"][1])))
                if i == 0 and size < 10:
                    print("  note: under size 10 the name is hard to read in the "
                          "browser; shorten it or split it with |")
            img = make_dark(img, gap) if dark else to_1bit(img)
            img.save("%s_%d.png" % (prefix, i))
            frames.append(img)
        open(prefix + ".ZIC", "wb").write(encode(frames, 1 if dark else 0, layout))
        print("%s.ZIC + %d PNGs, invert=%d layout=%d" % (prefix, len(frames), dark, layout))
        return 0
    if cmd == "darken":
        gap = _flag(argv, "--gap")
        prefix, pngs = argv[0], argv[1:]
        if not pngs:
            raise ValueError("usage: darken PREFIX SMALL.png LARGE.png")
        for i, p in enumerate(pngs):
            make_dark(Image.open(p), gap).save("%s_%d.png" % (prefix, i))
        print("%s_0..%d.png written; next: encode ... --dark" % (prefix, len(pngs) - 1))
        return 0
    if cmd == "check":
        bad = 0
        for p in argv:
            try:
                frames, inv, lay, tlen = decode(open(p, "rb").read())
                print("OK   %s %s invert=%d layout=%d" % (p, [f.size for f in frames], inv, lay))
                _report(frames, inv, lay)
            except Exception as e:                       # noqa: BLE001
                print("BAD  %s: %s" % (p, e))
                bad += 1
        return 1 if bad else 0
    if cmd == "roundtrip":
        n = bad = 0
        for p in sorted(glob.glob(os.path.join(argv[0], "*.ZIC"))):
            data = open(p, "rb").read()
            frames, inv, lay, tlen = decode(data)
            n += 1
            if encode(frames, inv, lay, tlen) != data:
                print("DIFF", p)
                bad += 1
        print("%d files, %d differ" % (n, bad))
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except IndexError:
        print("error: missing argument\n" + __doc__)
        sys.exit(2)
    except (ValueError, OSError) as e:
        print("error: %s" % e)
        sys.exit(2)
