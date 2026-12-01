"""decode_probe.py <wav> [skip_s] - decode the CIR PROBE tones (pure Python, no numpy).
Channel A (left) = running mean, channel B (right) = decaying peak; cycles = 7e6 / Hz."""
import sys, wave, struct

def chans(path):
    w = wave.open(path, 'rb'); n, sw, fr, nf = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
    raw = w.readframes(nf); w.close()
    if sw == 2: v = struct.unpack('<%dh' % (len(raw)//2), raw); s = 32768.0
    elif sw == 3: v = [int.from_bytes(raw[i:i+3], 'little', signed=True) for i in range(0, len(raw), 3)]; s = 8388608.0
    elif sw == 4: v = struct.unpack('<%di' % (len(raw)//4), raw); s = 2147483648.0
    else: raise SystemExit('unsupported sample width %d' % sw)
    return fr, [[x / s for x in v[c::n]] for c in range(n)]

def freqs(x, fr, win=1.0):
    pk = max(abs(a) for a in x) or 1.0; hi, lo = 0.3*pk, -0.3*pk
    st, ups = 0, []
    for i, a in enumerate(x):
        if st <= 0 and a > hi: st = 1; ups.append(i)
        elif st >= 0 and a < lo: st = -1
    out = []; j = 0; n = int(win*fr)
    for t0 in range(0, len(x) - n + 1, n):
        u = [p for p in ups if t0 <= p < t0+n]
        if len(u) > 2: out.append((t0/fr, (len(u)-1) * fr / (u[-1]-u[0])))
    return pk, out

fr, ch = chans(sys.argv[1]); skip = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
print('rate %d Hz, %d ch, %.1f s' % (fr, len(ch), len(ch[0])/fr))
for name, x in zip(('A mean', 'B peak'), ch[:2]):
    x = x[int(skip*fr):]
    pk, f = freqs(x, fr)
    print('\n%s: amplitude %.3f' % (name, pk))
    for t, hz in f: print('  t=%5.1fs  %8.2f Hz  -> %8.0f cycles' % (t+skip, hz, 7e6/hz))
    if f:
        c = sorted(7e6/h for _, h in f); print('  median %.0f cycles = %.1f load units (at 230/unit)' % (c[len(c)//2], c[len(c)//2]/230))
