# CustomIR Manager

A small Windows app for the CUSTOMIR1/2/3 effects on a ZOOM MS-60B+ running the patched firmware (phase 8D or later).

> **Only useful with the unofficial community test firmware (phase 8D) for the MS-60B+**
> ([unofficial-zoom-ms60bplus-firmware](https://github.com/matheusbrasil/unofficial-zoom-ms60bplus-firmware)). On ZOOM's official
> firmware the app can still upload IR files, but the CUSTOMIR effects never play them. Not made or supported by ZOOM.

- Shows, for each CUSTOMIR, whether the effect is installed and whether an IR is loaded (and which one, when it was
  loaded from this PC).
- **Load IR...** takes a WAV (44.1/48/88.2/96/176.4/192 kHz, 16/24/32-bit or float, mono or stereo) or a ready
  `.ZIR`, converts it the MS-80IR+ way (`irconv.py`: resample to 44.1 kHz, 1,536 taps, fade if longer, no
  normalisation), writes `MBCSTIRn.ZIR` to the pedal and reads it back to prove it.
- For a stereo WAV, choose which channel to use: Left (default, as the MS-80IR+ does), Right, or a mix of both.
- The dot next to each slot: green = IR loaded, orange = no IR (the effect plays a flat response), red = damaged
  IR file, grey = effect not installed (its **Load IR...** button stays disabled).
- After a load, select another patch on the pedal and come back: the pedal loads the IR when the patch loads.

Run: `CustomIR Manager.exe` from the [Releases](https://github.com/matheusbrasil/customir/releases) page, or
`dist/CustomIR Manager.exe` once built (single file, no Python needed; copy it anywhere). It is not code-signed,
so Windows SmartScreen may warn before the first run; check its SHA-256 against the release notes. Or, with Python, the
`cir_manager.pyw` (Python 3.8+ with tkinter, nothing else). No ZOOM driver: it uses the Windows
MIDI driver. Close other programs that use the pedal's MIDI port first.

## Safety
- Writes only `MBCSTIR1/2/3.ZIR`, and only when the matching CUSTOMIR effect is installed. Never touches the effect
  list, patches or settings.
- Transfers go through StompHacks' `file_session.py` (MIT, see `LICENSE-StompHacks.txt`): every reply has a
  timeout, a free-space check runs before writing, every upload is read back and compared, and a failure closes the
  file session cleanly. If that close can't be confirmed, the app says **don't switch the pedal off** - leave it
  powered and load again.
- Wire log: `%APPDATA%\CustomIR Manager\log.txt`. Upload history: `history.json` in the same folder (it only
  names IRs on screen; the pedal never needs it). The Microsoft Store Python redirects `%APPDATA%` into its own
  `LocalCache` folder, so running `cir_manager.pyw` with it keeps a separate history from the exe.

## Status
- 2026-11-30: uploads confirmed live (CUSTOMIR2 = SL_Sunn_215_C, CUSTOMIR3 = SL_Ampeg_115-410_C, each heard on
  the pedal and its buffer checked).
- 2026-12-01: exe rebuilt from the same source (sha256 `6b6c8346...`); self-test 14/14; write-tested on the pedal
  (Hartke45XL IR loaded into CUSTOMIR1 through the GUI, read back identical).

## Files
`cir_manager.pyw` GUI - `cir_core.py` pedal logic - `zoom_midi.py` WinMM SysEx transport (ctypes) -
`file_session.py` StompHacks transfer engine (unchanged) - `irconv.py` WAV -> .ZIR converter -
`test/selftest.py` checks against StompHacks' `mock_pedal.py`, including dead/silent pedals mid-transfer
(`python -I test/selftest.py <manager dir> <temp dir>`).

## Building the exe
`python -m venv C:\tmp\cirm-venv`, `pip install pyinstaller` (6.22.3 used), then from this folder:
`pyinstaller --onefile --windowed --name "CustomIR Manager" --noconfirm --clean --add-data "<abs path>\LICENSE-StompHacks.txt;." --workpath C:\tmp\cirm-work --specpath C:\tmp\cirm-work --distpath dist cir_manager.pyw`

Then copy `README.md` into `dist/`.

## Credits
`file_session.py` and `test/mock_pedal.py` are [StompHacks](https://github.com/thammer/stomphacks) files (MIT,
Thomas Hammer), vendored unchanged. The MS Plus SysEx protocol is documented by StompHacks and by
[zoom-explorer](https://github.com/thammer/zoom-explorer) (MIT), both built on
[zoom-zt2](https://github.com/mungewell/zoom-zt2).
