#!/usr/bin/env python3
"""Bake the CUSTOMIR coefficient tables (effect/tables.bin) from the MS-80IR+ IR effect's own laws.

Every knob position is precomputed, so the kernel only indexes tables (no calls, no divides, no libm).
Sources (MS-80IR+ firmware 1.10, see zoom firmware/work/notes/ms80_ir.md section 3):
  LO  c01fe6e8: gain = interp(-15, 0, +15 dB) over 0..100, designer type 9 at 80 Hz.
  HI  c01fe7d8: gain/Q = linear interp of 11-point tables (C026F808 / C026F838) at v/10;
                v < 50: designer type 10 at 3,200 Hz; v >= 50: type 8 at 4,000 Hz.
  BAL c01fe908: x = |v-100|/100, f = curve type 2 (c021a8d6), gIR = f (negated when v < 100), gDry = 1 - f.
  VOL c01fe434: v <= 150: dB = 0.2v - 60, else 0.1v - 45; gain = 10^(dB/20).
Designer (MS-60B+ ctx[35] = c0200d0c -> c02003e0, fs = 44,100; jump table C02954D0) [V, decoded 2026-11-29]:
  K = tan(pi f / fs); output [b0, b1, b2, c3, c4] with y = b0 x + b1 x1 + b2 x2 + c3 y1 + c4 y2.
  type 9  (1st-order low shelf):  Vc = 10^(g/20) if g < 0 else 1; K = tan(pi f/fs / Vc); V = 10^(g/20)
          b0 = (1 + V K)/(1 + K), b1 = (V K - 1)/(1 + K), c3 = (1 - K)/(1 + K), b2 = c4 = 0
  type 8  (1st-order high shelf): Vc = 10^(-g/20) if g < 0 else 1; K = tan(pi f/fs / Vc); W = 10^(-g/20)
          b0 = (1/W + K)/(1 + K), b1 = (K - 1/W)/(1 + K), c3 = (1 - K)/(1 + K), b2 = c4 = 0
  type 10 (peaking, Q):  g > 0: V = 10^(g/20), D = 1 + K/Q + K^2,
                                b0 = (1 + V K/Q + K^2)/D, b2 = (1 - V K/Q + K^2)/D, c4 = -(1 - K/Q + K^2)/D
                         g <= 0: V = 10^(-g/20), D = 1 + V K/Q + K^2,
                                b0 = (1 + K/Q + K^2)/D, b2 = (1 - K/Q + K^2)/D, c4 = -(1 - V K/Q + K^2)/D
                         b1 = 2 (K^2 - 1)/D, c3 = -b1
Layout of tables.bin (float32 LE), offsets in words:
  LO  [101][5] at 0, HI [101][5] at 505, BAL [201][2] (gIR, gDry) at 1010, VOL [511] at 1412; total 1923 words.
"""
import math, struct, sys

FS = 44100.0
HI_G = [-15, -12, -9, -6, -3, 0, 2.5, 5, 7.5, 10, 12.5]
HI_Q = [0.6] * 8 + [0.7, 0.8, 0.9]


def interp(tab, pos):
    i = min(int(pos), len(tab) - 2)
    return tab[i] + (pos - i) * (tab[i + 1] - tab[i])


def design(ftype, f, g, q=1.0):
    if ftype == 9:
        vc = 10 ** (g / 20) if g < 0 else 1.0
        k = math.tan(math.pi * f / FS / vc)
        v = 10 ** (g / 20)
        return [(1 + v * k) / (1 + k), (v * k - 1) / (1 + k), 0.0, (1 - k) / (1 + k), 0.0]
    if ftype == 8:
        vc = 10 ** (-g / 20) if g < 0 else 1.0
        k = math.tan(math.pi * f / FS / vc)
        w = 10 ** (-g / 20)
        return [(1 / w + k) / (1 + k), (k - 1 / w) / (1 + k), 0.0, (1 - k) / (1 + k), 0.0]
    if ftype == 10:
        k = math.tan(math.pi * f / FS)
        kq = k / q
        if g > 0:
            v = 10 ** (g / 20); d = 1 + kq + k * k
            b0, b2, c4 = (1 + v * kq + k * k) / d, (1 - v * kq + k * k) / d, -(1 - kq + k * k) / d
        else:
            v = 10 ** (-g / 20); d = 1 + v * kq + k * k
            b0, b2, c4 = (1 + kq + k * k) / d, (1 - kq + k * k) / d, -(1 - v * kq + k * k) / d
        b1 = 2 * (k * k - 1) / d
        return [b0, b1, b2, -b1, c4]
    raise ValueError(ftype)


def curve2(t):
    return 1.3 * t if t <= 0.5 else 0.65 + 0.7 * (t - 0.5)


def tables():
    lo = [design(9, 80.0, interp([-15.0, 0.0, 15.0], v / 50)) for v in range(101)]
    hi = []
    for v in range(101):
        g, q = interp(HI_G, v / 10), interp(HI_Q, v / 10)
        hi.append(design(10, 3200.0, g, q) if v < 50 else design(8, 4000.0, g))
    bal = []
    for v in range(201):
        f = curve2(abs(v - 100) / 100)
        bal.append([-f if v < 100 else f, 1.0 - f])
    vol = [10 ** (((0.2 * v - 60) if v <= 150 else (0.1 * v - 45)) / 20) for v in range(511)]
    return lo, hi, bal, vol


def vol_label(v):
    db = (0.2 * v - 60) if v <= 150 else (0.1 * v - 45)
    return f"{db:.1f}"


def bal_label(v):
    return str(v - 100)


def main(out):
    lo, hi, bal, vol = tables()
    words = [x for r in lo for x in r] + [x for r in hi for x in r] + [x for r in bal for x in r] + vol
    assert len(words) == 1923
    open(out, 'wb').write(struct.pack(f'<{len(words)}f', *words))
    print(f'{out}: {len(words)} words')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'effect/tables.bin')
