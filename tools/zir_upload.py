#!/usr/bin/env python3
"""zir_upload.py - put one CUSTOMIR impulse-response file on the pedal, the StompHacks way.

  zir_upload.py MBCSTIRn.ZIR [--dry-run]

Run it with the StompHacks interpreter from a StompHacks tree (it imports tools-pedal/pedal_diy.py and
file_session.py), e.g.  <stomphacks>/.venv/Scripts/python.exe <this file> MBCSTIR1.ZIR

Safety, mirroring pedal_diy.py:
- Only the names MBCSTIR1.ZIR, MBCSTIR2.ZIR and MBCSTIR3.ZIR are accepted, and only files of exactly 6,144 bytes
  (1,536 finite float32, as written by irconv.py). Zoom's files can never be targeted.
- One connection; autosave forced OFF and confirmed by the pedal's ACK; free-space gate before any write.
- verified_upload: upload, close, read back, byte-compare. Any failure aborts the file session cleanly.
- The effect list (FLST_SEQ.ZT2) is never touched: a .ZIR is not an effect.
After the upload the pedal loads the new IR at the next chain rebuild (select another patch and come back).
"""
import math, os, re, struct, sys

NAME_RE = re.compile(r'^MBCSTIR[123]\.ZIR$')
SIZE = 6144


def check_file(path):
    name = os.path.basename(path).upper()
    if not NAME_RE.match(name):
        sys.exit(f'refused: {name} is not MBCSTIR1/2/3.ZIR')
    data = open(path, 'rb').read()
    if len(data) != SIZE:
        sys.exit(f'refused: {name} is {len(data)} bytes, expected {SIZE}')
    v = struct.unpack('<1536f', data)
    if not all(math.isfinite(x) and abs(x) < 64 for x in v):
        sys.exit(f'refused: {name} holds non-finite or absurd values')
    return name, data


def main(argv):
    if not argv or argv[0].startswith('-'):
        print(__doc__); return 2
    name, data = check_file(argv[0])
    dry = '--dry-run' in argv
    here = os.path.dirname(os.path.abspath(sys.argv[0]))
    shroot = os.environ.get('STOMPHACKS') or os.getcwd()
    sys.path.insert(0, os.path.join(shroot, 'tools-pedal'))
    import pedal_diy
    import file_session as fs
    print(f'{name}: {len(data)} bytes, checks OK')
    if dry:
        print('dry run: nothing sent to the pedal'); return 0
    pedal = pedal_diy._connect()
    sess = fs.FileSession(fs.MidoTransport(pedal.inport, pedal.outport), log=print)
    try:
        pedal_diy._autosave_off(pedal)
        sess.pcmode_on()
        try:
            fs.check_upload_space(sess, [(name, data)])
            fs.verified_upload(sess, name, data)
        except Exception as e:
            print(f'FAILED: {e}')
            try:
                sess.abort()
            except Exception:
                pass
            return 1
        finally:
            sess.pcmode_off()
        print(f'{name} uploaded and read back identical. Select another patch and come back to load it.')
        return 0
    finally:
        if pedal.is_connected():
            pedal.disconnect()


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
