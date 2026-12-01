"""CustomIR Manager - see and replace the impulse responses of CUSTOMIR1/2/3 on a ZOOM MS-60B+ (patched firmware).

Pick a WAV (44.1/48/88.2/96/176.4/192 kHz, 16/24/32-bit or float, mono or stereo) or a ready .ZIR, and the tool
converts it the MS-80IR+ way (irconv.py), writes MBCSTIRn.ZIR to the pedal and reads it back to prove it.
Uses the Windows MIDI driver only (no ZOOM driver). Close other programs that use the pedal's MIDI port first.
"""
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cir_core as core          # noqa: E402
import file_session as fs        # noqa: E402
import zoom_midi                 # noqa: E402

APP = 'CustomIR Manager'
VERSION = '1.0'
CHANNELS = {'Left': 'L', 'Right': 'R', 'Mix L+R': 'mix'}


def log_path():
    return os.path.join(os.path.dirname(core.history_path()), 'log.txt')


class Log:
    """Wire log (every SysEx byte) to %APPDATA%\\CustomIR Manager\\log.txt, for diagnosing a failed transfer."""

    def __init__(self):
        p = log_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.exists(p) and os.path.getsize(p) > 2_000_000:
            os.replace(p, p + '.old')
        self.f = open(p, 'a', encoding='utf-8')

    def __call__(self, line):
        self.f.write(time.strftime('%H:%M:%S ') + line + '\n')
        self.f.flush()


class App:
    def __init__(self, root):
        self.root = root
        self.log = Log()
        self.q = queue.Queue()
        self.busy = False
        root.title('%s %s - ZOOM MS-60B+' % (APP, VERSION))
        root.resizable(False, False)
        pad = dict(padx=10, pady=6)

        top = ttk.Frame(root)
        top.pack(fill='x', **pad)
        self.conn = ttk.Label(top, text='Not connected yet', width=60)
        self.conn.pack(side='left')
        self.refresh_btn = ttk.Button(top, text='Refresh', command=self.refresh)
        self.refresh_btn.pack(side='right')

        self.rows = {}
        for n in core.SLOTS:
            f = ttk.LabelFrame(root, text=' CUSTOMIR%d ' % n)
            f.pack(fill='x', **pad)
            dot = tk.Label(f, text='●', fg='grey', font=('Segoe UI', 14))
            dot.grid(row=0, column=0, rowspan=2, padx=(8, 4))
            state = ttk.Label(f, text='-', font=('Segoe UI', 10, 'bold'), width=48)
            state.grid(row=0, column=1, sticky='w')
            detail = ttk.Label(f, text='', width=60, foreground='#555')
            detail.grid(row=1, column=1, sticky='w')
            btn = ttk.Button(f, text='Load IR...', command=lambda n=n: self.choose(n), state='disabled')
            btn.grid(row=0, column=2, rowspan=2, padx=8, pady=6)
            self.rows[n] = dict(dot=dot, state=state, detail=detail, btn=btn, effect=False)

        opt = ttk.Frame(root)
        opt.pack(fill='x', **pad)
        ttk.Label(opt, text='Stereo WAV: use').pack(side='left')
        self.channel = tk.StringVar(value='Left')
        ttk.Combobox(opt, textvariable=self.channel, values=list(CHANNELS), width=9,
                     state='readonly').pack(side='left', padx=6)
        ttk.Label(opt, text='channel (the MS-80IR+ uses Left)').pack(side='left')

        self.msg = ttk.Label(root, text='', foreground='#333', wraplength=560, justify='left')
        self.msg.pack(fill='x', padx=10, pady=(0, 10))

        root.after(50, self.poll)
        root.after(200, self.refresh)

    # ------------------------------------------------------------------ worker plumbing
    def run(self, label, fn, done):
        """Run fn(pedal) on a worker thread with one connection; done(result, error) on the GUI thread."""
        if self.busy:
            return
        self.set_busy(True, label)

        def work():
            try:
                with zoom_midi.ZoomPort() as port:
                    self.log('--- %s (port %s)' % (label, port.name))
                    with core.Pedal(port, log=self.log) as p:
                        r = fn(p)
                self.q.put((done, r, None))
            except Exception as e:     # reported in the GUI; nothing is swallowed silently
                self.log('ERROR %s: %r' % (label, e))
                self.q.put((done, None, e))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            while True:
                done, r, e = self.q.get_nowait()
                self.set_busy(False)
                done(r, e)
        except queue.Empty:
            pass
        self.root.after(50, self.poll)

    def set_busy(self, on, label=''):
        self.busy = on
        self.refresh_btn.config(state='disabled' if on else 'normal')
        for row in self.rows.values():
            row['btn'].config(state='normal' if (not on and row['effect']) else 'disabled')
        self.root.config(cursor='watch' if on else '')
        if on:
            self.msg.config(text=label + '...')

    # ------------------------------------------------------------------ status
    def refresh(self):
        self.run('Reading the pedal', lambda p: p.status(), self.show_status)

    def show_status(self, st, err):
        if err:
            self.conn.config(text='Pedal not available')
            for row in self.rows.values():
                row['effect'] = False
                row['btn'].config(state='disabled')
            self.msg.config(text=str(err))
            return
        self.conn.config(text='Connected: ZOOM MS Plus Series')
        for s in st:
            row = self.rows[s['n']]
            row['effect'] = s['effect']
            row['btn'].config(state='normal' if s['effect'] else 'disabled')
            if not s['effect']:
                row['dot'].config(fg='grey')
                row['state'].config(text='Effect not installed')
                row['detail'].config(text='Install %s (with the patched firmware) to use this slot.'
                                     % core.zd2_name(s['n']))
            elif s['ir'] is None:
                row['dot'].config(fg='#d08000')
                row['state'].config(text='No IR loaded')
                row['detail'].config(text='The effect plays a neutral (flat) response until an IR is loaded.')
            elif len(s['ir']) != core.ZIR_SIZE:
                row['dot'].config(fg='#c00000')
                row['state'].config(text='IR file damaged (%d bytes)' % len(s['ir']))
                row['detail'].config(text='Load an IR again to replace it.')
            else:
                row['dot'].config(fg='#109030')
                row['state'].config(text='IR loaded')
                row['detail'].config(text=core.describe(s['ir']))
        self.msg.config(text='Pedal read at %s.' % time.strftime('%H:%M:%S'))

    # ------------------------------------------------------------------ upload
    def choose(self, n):
        path = filedialog.askopenfilename(
            title='Choose an IR for CUSTOMIR%d' % n,
            filetypes=[('Impulse responses', '*.wav *.zir'), ('WAV files', '*.wav'), ('ZIR files', '*.zir')])
        if not path:
            return
        try:
            data, d = core.convert_file(path, CHANNELS[self.channel.get()])
        except core.Refused as e:
            messagebox.showerror(APP, str(e))
            return
        src = os.path.basename(path)
        if d['kind'] == 'wav':
            info = '%d Hz, %s, %.0f ms used%s.' % (
                d['rate'], 'mono' if d['channels'] == 1 else 'stereo (%s channel)' % self.channel.get().lower(),
                d['used_ms'], ' (longer IR: the end is faded out at 34.8 ms)' if d['truncated'] else '')
        else:
            info = 'Ready-made .ZIR file.'
        if not messagebox.askyesno(APP, 'Load %s into CUSTOMIR%d?\n\n%s\n\nThis replaces the IR that CUSTOMIR%d has '
                                        'now. Keep the pedal connected until it finishes.' % (src, n, info, n)):
            return
        self.run('Writing %s to CUSTOMIR%d' % (src, n), lambda p: p.upload(n, data),
                 lambda r, e: self.uploaded(n, src, data, e))

    def uploaded(self, n, src, data, err):
        if err is None:
            core.remember(data, src)
            messagebox.showinfo(APP, '%s is now in CUSTOMIR%d (written and read back identical).\n\n'
                                     'The pedal loads it when the patch loads: select another patch and come '
                                     'back to hear it.' % (src, n))
        elif isinstance(err, core.UnsafeState):
            messagebox.showerror(APP, 'The transfer failed and the pedal did not confirm the file session was '
                                      'closed.\n\nDO NOT SWITCH THE PEDAL OFF OR UNPLUG ITS POWER.\n\n'
                                      'Leave it powered, close and reopen this program, press Refresh, and load '
                                      'the IR again. Only switch the pedal off after a load succeeds.\n\n'
                                      'Details: %s\nLog: %s' % (err, log_path()))
        elif isinstance(err, (core.Refused, fs.TransferError, zoom_midi.MidiError)):
            messagebox.showerror(APP, '%s\n\nLog: %s' % (err, log_path()))
        else:
            messagebox.showerror(APP, 'Unexpected error: %r\n\nLog: %s' % (err, log_path()))
        self.refresh()


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)      # sharp text on scaled displays
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
