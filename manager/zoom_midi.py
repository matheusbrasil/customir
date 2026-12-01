"""zoom_midi.py - WinMM SysEx transport for the ZOOM MS Plus pedals (ctypes, no dependencies, no Zoom driver).

Implements the transport interface file_session.FileSession expects:
    send(payload)    payload = SysEx bytes WITHOUT F0/F7
    recv(timeout)    -> next SysEx payload WITHOUT F0/F7, or None after `timeout` seconds (never blocks forever)
The pedal is a USB MIDI class device, so Windows' built-in driver is enough.
"""
import ctypes
import ctypes.wintypes as W
import threading
import time

wm = ctypes.WinDLL('winmm')
MAXPNAMELEN = 32
MIM_LONGDATA = 0x3C4
CALLBACK_FUNCTION = 0x30000
MHDR_DONE = 0x1
PORT_MATCH = ('ZOOM MS',)          # the MS Plus series USB MIDI port name starts with this


class MIDIINCAPS(ctypes.Structure):
    _fields_ = [('wMid', W.WORD), ('wPid', W.WORD), ('vDriverVersion', W.UINT),
                ('szPname', W.WCHAR * MAXPNAMELEN), ('dwSupport', W.DWORD)]


class MIDIOUTCAPS(ctypes.Structure):
    _fields_ = [('wMid', W.WORD), ('wPid', W.WORD), ('vDriverVersion', W.UINT),
                ('szPname', W.WCHAR * MAXPNAMELEN), ('wTechnology', W.WORD), ('wVoices', W.WORD),
                ('wNotes', W.WORD), ('wChannelMask', W.WORD), ('dwSupport', W.DWORD)]


class MIDIHDR(ctypes.Structure):
    pass


MIDIHDR._fields_ = [('lpData', ctypes.c_void_p), ('dwBufferLength', W.DWORD), ('dwBytesRecorded', W.DWORD),
                    ('dwUser', ctypes.c_void_p), ('dwFlags', W.DWORD), ('lpNext', ctypes.c_void_p),
                    ('reserved', ctypes.c_void_p), ('dwOffset', W.DWORD), ('dwReserved', ctypes.c_void_p * 8)]

MidiInProc = ctypes.WINFUNCTYPE(None, W.HANDLE, W.UINT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


class MidiError(Exception):
    pass


def port_names():
    ins, outs = [], []
    for i in range(wm.midiInGetNumDevs()):
        c = MIDIINCAPS()
        wm.midiInGetDevCapsW(i, ctypes.byref(c), ctypes.sizeof(c))
        ins.append(c.szPname)
    for i in range(wm.midiOutGetNumDevs()):
        c = MIDIOUTCAPS()
        wm.midiOutGetDevCapsW(i, ctypes.byref(c), ctypes.sizeof(c))
        outs.append(c.szPname)
    return ins, outs


def _match(name):
    return any(name.upper().startswith(m) for m in PORT_MATCH)


class ZoomPort:
    """One open in/out port pair. Use as a context manager so the ports are always closed."""

    def __init__(self):
        ins, outs = port_names()
        ii = [i for i, n in enumerate(ins) if _match(n)]
        oo = [i for i, n in enumerate(outs) if _match(n)]
        if not ii or not oo:
            raise MidiError('No ZOOM MS pedal found. Connect it with USB and switch it on.')
        if len(ii) > 1 or len(oo) > 1:
            raise MidiError('More than one ZOOM MS pedal is connected. Connect only the MS-60B+.')
        self.name = ins[ii[0]]
        self.hin, self.hout = W.HANDLE(), W.HANDLE()
        self._q, self._cv = [], threading.Condition()
        self._cb = MidiInProc(self._on_in)
        self._bufs = []
        self._open = False
        self._partial = b''
        if wm.midiInOpen(ctypes.byref(self.hin), ii[0], self._cb, 0, CALLBACK_FUNCTION):
            raise MidiError('The pedal\'s MIDI port is busy. Close other programs that use it '
                            '(ZOOM Guitar Lab / Handy Guitar Lab, editors, DAWs) and try again.')
        if wm.midiOutOpen(ctypes.byref(self.hout), oo[0], 0, 0, 0):
            wm.midiInClose(self.hin)
            raise MidiError('The pedal\'s MIDI output port is busy. Close other MIDI programs and try again.')
        self._open = True
        for _ in range(8):
            mem = ctypes.create_string_buffer(65536)
            h = MIDIHDR()
            h.lpData = ctypes.cast(mem, ctypes.c_void_p)
            h.dwBufferLength = 65536
            self._bufs.append((mem, h))
            wm.midiInPrepareHeader(self.hin, ctypes.byref(h), ctypes.sizeof(h))
            wm.midiInAddBuffer(self.hin, ctypes.byref(h), ctypes.sizeof(h))
        wm.midiInStart(self.hin)

    # --- input (WinMM callback thread)
    def _on_in(self, h, msg, inst, p1, p2):
        if msg != MIM_LONGDATA or not self._open:
            return
        hdr = MIDIHDR.from_address(p1)
        data = ctypes.string_at(hdr.lpData, hdr.dwBytesRecorded)
        if data:
            with self._cv:
                self._partial += data
                while True:
                    s = self._partial.find(b'\xf0')
                    if s < 0:
                        self._partial = b''
                        break
                    e = self._partial.find(b'\xf7', s)
                    if e < 0:
                        self._partial = self._partial[s:]
                        break
                    self._q.append(self._partial[s + 1:e])
                    self._partial = self._partial[e + 1:]
                self._cv.notify_all()
            # buffers may not be re-added from inside the callback (WinMM rule)
            threading.Thread(target=self._readd, args=(p1,), daemon=True).start()

    def _readd(self, p1):
        if not self._open:
            return
        for mem, h in self._bufs:
            if ctypes.addressof(h) == p1:
                h.dwBytesRecorded = 0
                wm.midiInAddBuffer(self.hin, ctypes.byref(h), ctypes.sizeof(h))

    # --- FileSession transport interface
    def send(self, payload):
        msg = bytes([0xF0]) + bytes(payload) + bytes([0xF7])
        buf = ctypes.create_string_buffer(msg, len(msg))
        h = MIDIHDR()
        h.lpData = ctypes.cast(buf, ctypes.c_void_p)
        h.dwBufferLength = len(msg)
        wm.midiOutPrepareHeader(self.hout, ctypes.byref(h), ctypes.sizeof(h))
        if wm.midiOutLongMsg(self.hout, ctypes.byref(h), ctypes.sizeof(h)):
            wm.midiOutUnprepareHeader(self.hout, ctypes.byref(h), ctypes.sizeof(h))
            raise MidiError('sending to the pedal failed (was it unplugged?)')
        end = time.monotonic() + 5.0
        while not (h.dwFlags & MHDR_DONE):
            if time.monotonic() > end:
                wm.midiOutReset(self.hout)
                break
            time.sleep(0.001)
        wm.midiOutUnprepareHeader(self.hout, ctypes.byref(h), ctypes.sizeof(h))

    def recv(self, timeout):
        end = time.monotonic() + timeout
        with self._cv:
            while not self._q:
                r = end - time.monotonic()
                if r <= 0:
                    return None
                self._cv.wait(r)
            return self._q.pop(0)

    def drain(self):
        with self._cv:
            self._q.clear()

    def close(self):
        if not self._open:
            return
        self._open = False
        wm.midiInStop(self.hin)
        wm.midiInReset(self.hin)
        for mem, h in self._bufs:
            wm.midiInUnprepareHeader(self.hin, ctypes.byref(h), ctypes.sizeof(h))
        wm.midiInClose(self.hin)
        wm.midiOutReset(self.hout)
        wm.midiOutClose(self.hout)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


if __name__ == '__main__':
    i, o = port_names()
    print('IN ', i)
    print('OUT', o)
