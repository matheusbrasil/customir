import os, sys, struct, wave
M, S = sys.argv[1], sys.argv[2]
sys.path[:0] = [M, os.path.dirname(os.path.abspath(__file__))]
os.environ['APPDATA'] = os.path.join(S, 'appdata')
import cir_core as core, file_session as fs, mock_pedal as mp
fs.RECV_TIMEOUT = 0.3; fs.ABORT_TIMEOUT = 0.2
def P(m): 
    p = core.Pedal(m); p.sess.recv_timeout = 0.3; return p
ok = lambda c, msg: print(('PASS ' if c else 'FAIL ') + msg) or c
res = []
# a stereo 48 kHz 24-bit WAV IR
wp = os.path.join(S, 't48.wav'); w = wave.open(wp, 'wb'); w.setnchannels(2); w.setsampwidth(3); w.setframerate(48000)
fr = b''.join((int(8e6*0.9**i)).to_bytes(3,'little',signed=True)*2 for i in range(3000)); w.writeframes(fr); w.close()
data, d = core.convert_file(wp, 'L'); res.append(ok(len(data) == 6144 and d['truncated'] and d['rate'] == 48000, 'convert stereo 48k WAV %s' % d))
for bad, why in ((b'RIFF', 'garbage'), (b'\0'*6144, 'zero zir')):
    bp = os.path.join(S, 'bad.zir' if why == 'zero zir' else 'bad.wav'); open(bp, 'wb').write(bad)
    try: core.convert_file(bp); res.append(ok(False, 'refuse ' + why))
    except core.Refused as e: res.append(ok(True, 'refuse %s: %s' % (why, e)))
# status
m = mp.MockPedal(files={'MBCSTIR1.ZD2': b'x'*100, 'MBCSTIR2.ZD2': b'x'*100, 'MBCSTIR1.ZIR': data})
with P(m) as p: st = p.status()
res.append(ok([ (s['effect'], s['ir'] is not None) for s in st] == [(True, True), (True, False), (False, False)], 'status 3 slots'))
res.append(ok(st[0]['ir'] == data, 'status download identical'))
# upload to slot 2 and describe
with P(m) as p: p.upload(2, data)
res.append(ok(m.files.get('MBCSTIR2.ZIR') == data and not m.wedged(), 'upload slot 2 verified'))
core.remember(data, 't48.wav'); res.append(ok(core.describe(data).startswith('t48.wav'), 'history describe'))
# refuse slot 3 (no effect), nothing written
with P(m) as p:
    try: p.upload(3, data); res.append(ok(False, 'refuse slot without effect'))
    except core.Refused: res.append(ok('MBCSTIR3.ZIR' not in m.files, 'refuse slot without effect, nothing written'))
# disk full -> refused before writing
m2 = mp.MockPedal(files={'MBCSTIR1.ZD2': b'x'}, disk_available=50*1024)
with P(m2) as p:
    try: p.upload(1, data); res.append(ok(False, 'disk gate'))
    except fs.TransferError: res.append(ok('MBCSTIR1.ZIR' not in m2.files, 'free-space gate refuses, nothing written'))
# faults
for kind, kw, expect in (('drop', dict(sub=0x23, block=3), 'ok'), ('corrupt_stored', dict(name='MBCSTIR1.ZIR'), 'clean'),
                         ('mute', dict(sub=0x23, block=5), 'any'), ('dead', dict(sub=0x23, block=5), 'unsafe'),
                         ('corrupt_read', dict(), 'clean')):
    m3 = mp.MockPedal(files={'MBCSTIR1.ZD2': b'x'})
    p = P(m3); p.sess.pcmode_on(); m3.fault = mp.Fault(kind, **kw); got = 'ok'
    try: p.upload(1, data)
    except core.UnsafeState: got = 'unsafe'
    except fs.TransferError: got = 'clean'
    good = got == expect or (expect == 'any' and got in ('clean', 'unsafe'))
    res.append(ok(good, 'fault %-15s -> %s (wedged=%s)' % (kind, got, m3.wedged())))
print('\n%d/%d passed' % (sum(res), len(res)))
