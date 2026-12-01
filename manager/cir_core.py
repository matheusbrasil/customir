"""cir_core.py - pedal logic of the CustomIR Manager (no GUI; the GUI and the self-test both use it).

What it touches on the pedal, and nothing else:
  reads   MBCSTIR1/2/3.ZD2 (presence only) and MBCSTIR1/2/3.ZIR (presence + 6,144-byte download)
  writes  MBCSTIR1/2/3.ZIR only, through file_session.verified_upload (upload, close, read back, byte-compare)
The effect list, patches and settings are never read or written. A .ZIR is only written when its CUSTOMIR effect
is installed, so the tool can't put files on a pedal that has no use for them.
"""
import hashlib
import json
import math
import os
import struct
import time

import file_session as fs
import irconv

SLOTS = (1, 2, 3)
ZIR_SIZE = 6144


def zd2_name(n):
    return 'MBCSTIR%d.ZD2' % n


def zir_name(n):
    return 'MBCSTIR%d.ZIR' % n


class Refused(Exception):
    """A check failed before anything was written."""


class UnsafeState(Exception):
    """A transfer failed and the clean close could not be confirmed: the pedal must stay powered."""


def check_zir(data):
    if len(data) != ZIR_SIZE:
        raise Refused('the IR data is %d bytes, expected %d' % (len(data), ZIR_SIZE))
    v = struct.unpack('<1536f', data)
    if not all(math.isfinite(x) and abs(x) < 64 for x in v):
        raise Refused('the IR holds non-finite or absurd values')
    if not any(v):
        raise Refused('the IR is all zeros (it would mute the effect)')


def convert_file(path, channel='L', normalize_db=None):
    """WAV -> (zir bytes, description dict), or a ready .ZIR file -> (bytes, dict). Raises Refused."""
    if path.lower().endswith('.zir'):
        data = open(path, 'rb').read()
        check_zir(data)
        return data, dict(kind='zir')
    try:
        rate, chans = irconv.read_wav(path)
    except irconv.WavError as e:
        raise Refused('%s: %s' % (os.path.basename(path), e))
    except (OSError, struct.error, ValueError) as e:
        raise Refused('%s could not be read: %s' % (os.path.basename(path), e))
    if rate not in irconv.RATES:
        raise Refused('%s is %d Hz; supported rates are %s' %
                      (os.path.basename(path), rate, ', '.join(str(r) for r in irconv.RATES)))
    data, d = irconv.convert(rate, chans, channel, normalize_db)
    check_zir(data)
    d.update(kind='wav', channels=len(chans))
    return data, d


def digest(data):
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ history of uploads (local, per user)

def history_path():
    base = os.environ.get('APPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'CustomIR Manager', 'history.json')


def load_history():
    try:
        return json.load(open(history_path(), encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def remember(data, source):
    h = load_history()
    h[digest(data)] = dict(source=source, date=time.strftime('%Y-%m-%d %H:%M'))
    p = history_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    json.dump(h, open(tmp, 'w', encoding='utf-8'), indent=1)
    os.replace(tmp, p)


def describe(data):
    """Human-readable identity of IR bytes read from the pedal."""
    e = load_history().get(digest(data))
    if e:
        return '%s  (uploaded %s)' % (e['source'], e['date'])
    return 'an IR uploaded elsewhere (source not known on this PC)'


# ------------------------------------------------------------------ pedal operations

class Pedal:
    """One file session on an open transport (zoom_midi.ZoomPort or the mock)."""

    def __init__(self, transport, log=None):
        self.t = transport
        self.sess = fs.FileSession(transport, log=log)

    def __enter__(self):
        if hasattr(self.t, 'drain'):
            self.t.drain()
        self.sess.pcmode_on()
        return self

    def __exit__(self, *exc):
        self.sess.pcmode_off()

    def status(self):
        """[{n, effect, ir (bytes or None)}] for CUSTOMIR1..3. Read-only."""
        out = []
        for n in SLOTS:
            eff = self.sess.file_check(zd2_name(n))
            ir = None
            if self.sess.file_check(zir_name(n)):
                ir = self.sess.download(zir_name(n))
                self.sess.close()
            out.append(dict(n=n, effect=eff, ir=ir))
        return out

    def upload(self, n, data):
        """Write MBCSTIRn.ZIR and prove it. Raises Refused (nothing written), fs.TransferError (failed but the
        session was closed cleanly) or UnsafeState (failed and the close could not be confirmed)."""
        if n not in SLOTS:
            raise Refused('slot must be 1, 2 or 3')
        check_zir(data)
        name = zir_name(n)
        if not self.sess.file_check(zd2_name(n)):
            raise Refused('CUSTOMIR%d (%s) is not installed on this pedal. Install the effect first.'
                          % (n, zd2_name(n)))
        fs.check_upload_space(self.sess, [(name, data)])
        try:
            fs.verified_upload(self.sess, name, data)
        except Exception as e:
            ok = False
            try:
                ok = self.sess.abort()
            except Exception:
                pass
            if not ok:
                raise UnsafeState(str(e))
            raise fs.TransferError('%s (the transfer was closed cleanly; try again)' % e)
