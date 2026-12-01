#!/usr/bin/env python3
"""WAV -> MBCSTIRn.ZIR converter for the planned CUSTOMIR effects on the MS-60B+.

Follows the MS-80IR+ on-pedal import (firmware 1.10, notes/ms80_ir.md section 2) step by step:
  1. PCM 16/24/32-bit or float32, 1-2 channels, read as float (PCM scaled by 2^-31 after left-justifying).
  2. 88.2/96 kHz -> /2 and 176.4/192 kHz -> /4 with Zoom's own 5th-order IIR low-pass (coefficients copied from the
     MS-80IR+ image, tables 0xC02701B0.. and 0xC0270550..), keeping the first sample of every group.
  3. 48 kHz (also 96/192 after step 2) -> 44.1 kHz by linear interpolation, step 48000/44100.
  4. Time reversal: out[i] = ir[N-1-i].
  5. If the IR is longer than N taps: a 128-tap linear fade on the last 128 kept taps.
  6. No normalisation (Zoom does none), unless --normalize is given.
Differences, by design: N = 1,536 taps (MS-80IR+: 2,048) because the MS-60B+ slot buffer holds 1,536 taps plus
history; one mono IR per file (Zoom's mono mode uses the left channel; --channel picks R or a mix instead).
Output: raw 1,536 float32 little-endian = 6,144 bytes, the size the firmware loads for a 0x80-class effect.
The pedal loads MBCSTIRn.ZIR for effect file MBCSTIRn.ZD2 (CUSTOMIR1..3); if the file is missing it substitutes three unit
impulses (1.0 at taps 0, 512 and 1,024 after reversal), so always install a file with the effect.

Usage:
  irconv.py in.wav MBCSTIR1.ZIR [--channel L|R|mix] [--normalize DB] [--strict]
  irconv.py --info file.ZIR
"""
import argparse, math, struct, sys

NTAPS = 1536
FADE = 128
RATES = (44100, 48000, 88200, 96000, 176400, 192000)
ZOOM_MAX_WAV = 160 * 1024          # MS-80IR+ limit (MS-60B+ dormant import: 80 KB)

# (factor, b0..b5, stored a1..a5 used as y[n] = sum b x + sum a y) per input rate [V, c01cfeec]
IIR = {
    88200:  (2, [0.01885642111, 0.09134322405, 0.1798401475, 0.1798401475, 0.09134322405, 0.01885642111],
                [1.440490007, -1.901041985, 1.40070045, -0.7120351791, 0.1918071657]),
    96000:  (2, [0.01286797225, 0.06181468442, 0.121204555, 0.121204555, 0.06181468442, 0.01286797225],
                [1.828740716, -2.365573406, 1.81080246, -0.8847563267, 0.2190122753]),
    176400: (4, [0.0008865544805, 0.003756387858, 0.006943794899, 0.006943794899, 0.003756387858, 0.0008865544805],
                [3.6121943, -5.727616787, 4.889111519, -2.232060432, 0.4351980388]),
    192000: (4, [0.0006182757788, 0.002537103835, 0.004624002147, 0.004624002147, 0.002537103835, 0.0006182757788],
                [3.760460138, -6.102175236, 5.269432068, -2.408724308, 0.4654487669]),
}
WORK = 10240                        # MS-80IR+ work buffer (samples per channel before decimation)


class WavError(Exception):
    pass


def read_wav(path, strict=False):
    data = open(path, 'rb').read()
    if len(data) < 12 or data[:4] != b'RIFF' or data[8:12] != b'WAVE':
        raise WavError('not a RIFF/WAVE file')
    if len(data) > ZOOM_MAX_WAV:
        msg = f'file is {len(data)} bytes; the MS-80IR+ accepts at most {ZOOM_MAX_WAV}'
        if strict: raise WavError(msg)
        print('note:', msg, '(converted anyway)', file=sys.stderr)
    pos, fmt, pcm = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack_from('<I', data, pos + 4)[0]
        body = data[pos + 8:pos + 8 + size]
        if cid == b'fmt ': fmt = body
        elif cid == b'data': pcm = body
        pos += 8 + size + (size & 1)
    if fmt is None or pcm is None:
        raise WavError('missing fmt or data chunk')
    tag, ch, rate, _, align, bits = struct.unpack_from('<HHIIHH', fmt, 0)
    if tag == 0xFFFE and len(fmt) >= 26:   # WAVE_FORMAT_EXTENSIBLE: sub-format GUID starts at 24
        if strict: raise WavError('WAVE_FORMAT_EXTENSIBLE is not accepted by the MS-80IR+')
        tag = struct.unpack_from('<H', fmt, 24)[0]
    if not (tag == 1 and bits in (16, 24, 32)) and not (tag == 3 and bits == 32):
        raise WavError(f'unsupported format {tag}/{bits}-bit (PCM 16/24/32 or float 32 only)')
    if ch not in (1, 2):
        raise WavError(f'{ch} channels (1 or 2 only)')
    if rate not in RATES:
        raise WavError(f'{rate} Hz (44.1/48/88.2/96/176.4/192 kHz only)')
    bps = bits // 8
    frames = len(pcm) // (bps * ch)
    chans = [[0.0] * frames for _ in range(ch)]
    for f in range(frames):
        for c in range(ch):
            o = (f * ch + c) * bps
            if tag == 3:
                v = struct.unpack_from('<f', pcm, o)[0]
            else:
                raw = int.from_bytes(pcm[o:o + bps], 'little', signed=(bps != 1))
                v = (raw << (32 - bits)) * 2.0 ** -31     # left-justify, INTSP, x 2^-31 (c01cfbb4)
            chans[c][f] = v
    return rate, chans


def decimate(x, rate):
    factor, b, a = IIR[rate]
    s = [0.0] * 5                    # transposed direct form II state
    out = []
    for n, xn in enumerate(x):
        y = b[0] * xn + s[0]
        for k in range(4):
            s[k] = s[k + 1] + b[k + 1] * xn + a[k] * y
        s[4] = b[5] * xn + a[4] * y
        if n % factor == 0:
            out.append(y)
    return out


def to_44k1(x, nout):
    step = 48000 / 44100             # 1.0884354 (0x3F8B51DA)
    out = []
    for i in range(nout):
        p = i * step
        k = int(p)
        if k + 1 >= len(x):
            break
        fr = p - k
        out.append(x[k] + fr * (x[k + 1] - x[k]))
    return out


def convert(rate, chans, channel='L', normalize_db=None, ntaps=NTAPS):
    if len(chans) == 1: x = chans[0]
    elif channel == 'L': x = chans[0]
    elif channel == 'R': x = chans[1]
    else: x = [(l + r) * 0.5 for l, r in zip(*chans)]
    frames = len(x)
    x = x[:WORK]
    r = rate
    if r in IIR:
        x = decimate(x, r)
        r //= IIR[rate][0]
    if r == 48000:
        x = to_44k1(x, ntaps + 1)
    longer = frames * 44100 / rate > ntaps
    ir = (x + [0.0] * ntaps)[:ntaps]
    if longer:
        for i in range(FADE):                       # out[0..127] after reversal = last 128 taps
            ir[ntaps - 1 - i] *= (FADE - i) / FADE
    if normalize_db is not None:
        pk = max(abs(v) for v in ir) or 1.0
        g = 10 ** (normalize_db / 20) / pk
        ir = [v * g for v in ir]
    rev = ir[::-1]
    return struct.pack(f'<{ntaps}f', *rev), dict(frames=frames, rate=rate, truncated=longer,
                                                    used_ms=min(frames * 1000 / rate, ntaps * 1000 / 44100))


def info(path):
    d = open(path, 'rb').read()
    n = len(d) // 4
    v = struct.unpack(f'<{n}f', d[:n * 4])[::-1]    # back to forward time
    pk = max(range(n), key=lambda i: abs(v[i]))
    e = sum(t * t for t in v)
    tail = sum(t * t for t in v[-FADE:])
    print(f'{path}: {len(d)} bytes, {n} taps ({n * 1000 / 44100:.1f} ms at 44.1 kHz)')
    print(f'  peak {v[pk]:+.4f} at tap {pk} ({pk * 1000 / 44100:.2f} ms), energy {e:.4f} '
          f'({10 * math.log10(e) if e > 0 else -999:.1f} dB), last-{FADE}-tap energy share {tail / e if e else 0:.2e}')
    if n == 1536 and all(v[i] == (1.0 if i in (0, 512, 1024) else 0.0) for i in range(n)):
        print('  this is the firmware fallback pattern (three unit impulses)')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('src', nargs='?')
    ap.add_argument('dst', nargs='?')
    ap.add_argument('--channel', choices=('L', 'R', 'mix'), default='L')
    ap.add_argument('--normalize', type=float, metavar='DB', help='scale peak to DB dBFS (Zoom: off)')
    ap.add_argument('--strict', action='store_true', help='refuse files the MS-80IR+ would refuse')
    ap.add_argument('--info', metavar='ZIR')
    a = ap.parse_args()
    if a.info:
        info(a.info); return
    if not (a.src and a.dst):
        ap.error('need src.wav and dst.ZIR')
    try:
        rate, chans = read_wav(a.src, a.strict)
    except WavError as e:
        sys.exit(f'{a.src}: {e}')
    blob, st = convert(rate, chans, a.channel, a.normalize)
    open(a.dst, 'wb').write(blob)
    print(f'{a.src}: {st["rate"]} Hz, {len(chans)} ch, {st["frames"]} frames -> {a.dst} ({len(blob)} B), '
          f'{st["used_ms"]:.1f} ms used{", truncated with 128-tap fade" if st["truncated"] else ""}')
    info(a.dst)


if __name__ == '__main__':
    main()
