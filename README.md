# CUSTOMIR1..3: user-IR cabinets for the ZOOM MS-60B+

> **Requirement: these effects only work on a pedal running the unofficial community test firmware for the
> MS-60B+ (phase 8D). They do not work on ZOOM's official firmware.** On the official firmware they can be
> installed, but the pedal never loads their IR file, so they play no IR (only the EQ'd dry signal), the amp's own
> cabinet stays on, and the one-CUSTOMIR-per-patch rule is missing. The test firmware is not made or supported by
> ZOOM and is for testing only. It is published separately, as a patcher you apply to ZOOM's own updater:
> [unofficial-zoom-ms60bplus-firmware](https://github.com/matheusbrasil/unofficial-zoom-ms60bplus-firmware).

Three fixed effects built from one kernel, each playing its own IR file, modelled on the MS-80IR+ IR effect.

## About this repository

Shared for testing and for the experience of other ZOOM MS Plus users. It is an independent, unofficial project,
not affiliated with or endorsed by ZOOM Corporation; ZOOM and MS-60B+ are ZOOM's trademarks, named only to say what
this works with. The effect source, the build and conversion tools, the icons and the CustomIR Manager were
written for this project, except the parts credited under [Credits](#credits). Released under the MIT license
(`LICENSE`); the vendored StompHacks files keep their own MIT license (`manager/LICENSE-StompHacks.txt`).

Ready-built files are on the [Releases](https://github.com/matheusbrasil/customir/releases) page:
`CustomIR-v1.0-MS-60B-Plus.zip` holds the three built effects (.ZD2 + .ZIC), `CustomIR Manager.exe` and a short
read-me.

Not included, on purpose:
- ZOOM's firmware, updaters, effects or IR files. The community test firmware is built on your PC from ZOOM's own
  updater by the patcher in the firmware repository linked at the top.
- Any impulse responses. Use your own IRs or ones whose licence lets you use them; the CustomIR Manager converts
  them on your PC.
- Build outputs in git (built effects, the Manager exe): they are on the Releases page, or rebuild them with the
  steps below.

Use at your own risk. Custom effects and firmware can make a pedal misbehave; keep a backup, follow StompHacks'
safety rules (install with Auto Save off, never save a patch with an untested effect), and know how to restore the
stock firmware with ZOOM's own updater.

| Effect | Files | Id | IR file it plays |
|---|---|---|---|
| CUSTOM IR1 | `MBCSTIR1.ZD2` + `.ZIC` | 0x0900A002 | `MBCSTIR1.ZIR` |
| CUSTOM IR2 | `MBCSTIR2.ZD2` + `.ZIC` | 0x0900A003 | `MBCSTIR2.ZIR` |
| CUSTOM IR3 | `MBCSTIR3.ZD2` + `.ZIC` | 0x0900A004 | `MBCSTIR3.ZIR` |

- Group 09 (SFX browser category, next to BPM and LoopRoll). Group 05 (BASS AMP) was dropped because Zoom's stock
  firmware allows only one effect of that group per patch, which would have refused amp + CUSTOMIR.
- Ids come from the `matheusbrasil` range a000-a03f with prefix MB, next to Duke DI (0400A001), and are recorded in
  `ids/effect-authors.local.json`. Test tools (the cycle probe) use StompHacks playground ids, never this range.
- Built with the StompHacks clean-room pipeline (`zd2_make_effect.py`). `tools/build.sh` copies a StompHacks
  checkout to `C:\tmp` and builds there, so the checkout itself is never modified.
- Icons are drawn with `tools/zic.py` (from `ms-plus-zic-icons.md`) by `tools/make_icons.py`.

## Using them

1. Install the community test firmware (8D): build its updater with the patcher in
   [unofficial-zoom-ms60bplus-firmware](https://github.com/matheusbrasil/unofficial-zoom-ms60bplus-firmware) and run
   it. Then install the three effects (StompHacks `pedal_diy.py install`).
2. Load IRs with the **CustomIR Manager** (`manager/`, see its README): pick a WAV, it converts and uploads it
   and reads it back. Then select another patch and come back - the pedal loads the IR when the patch loads.
3. Put one CUSTOMIR after an amp. The firmware then:
   - switches the amp's own cabinet to neutral at the same level (its Cabinet knob does nothing while a CUSTOMIR
     is in the patch), and gives the cabinet back when the CUSTOMIR is removed;
   - refuses a second CUSTOMIR in the same patch.

Live-confirmed on the pedal (2026-11-30): all three effects load their .ZIR, the amp cabinet goes neutral with no
level change, the cabinet returns on removal, and a second CUSTOMIR is refused.
Since 2026-12-01 the installed effects are the v2 kernel at load 68 (see DSP load), confirmed by ear to sound the
same as v1. The CustomIR Manager exe was rebuilt the same day and write-tested on the pedal (an IR loaded into
CUSTOMIR1 and read back identical).

## How it works

- `"info_word0": 128` sets INFO word0 = 0x80, the class flag of the stock bass amps.
  - At every chain rebuild the firmware loads `<file name>.ZIR` (6,144 B, 1,536 float32, time-reversed) into the
    slot's SDRAM buffer, `instance[5]`, the same mechanism the amps use for their cabinet files. Zoom's own files
    are not touched.
  - The 8D firmware lets this happen for the SFX group too, and gives the amp neutral impulses scaled by the
    inverse of its cabinet-path gain.
- The kernel (`effect/customir.c`) follows the MS-80IR+ IR effect:
  - mono input → LO → HI → 1,536-tap direct FIR;
  - BAL crossfades the IR with the dry signal;
  - VOL, then the bypass crossfade.
- All knob laws are precomputed by `tools/bake_tables.py` (`tables.bin`, 1,923 words), using the formulas decoded
  from the firmware: designer types 8/9/10, BAL curve type 2 and the VOL law.
- The input history (1,536 floats) lives in the upper half of the same slot buffer.
- If the .ZIR file is missing, the firmware writes three unit impulses. The kernel detects that pattern and plays
  the EQ'd dry signal instead.

## DSP load

Measured on the pedal with a cycle probe (`probe/`: the kernel with the full FIR forced on, timed with the
C674x time-stamp counter and reported as tone pitch, decoded by `probe/decode_probe.py`):

| | v1 kernel (to 2026-11-30) | v2 kernel (current) |
|---|---|---|
| Mean cycles per 16-frame call | 21,054 | **15,471** |
| Mean load units (~230 cycles/unit) | ~92 | **~67** |
| Peak, typical / max | ~30,000 / 34,500 | ~27,400 / 36,000 |

Declared `dspload` is **68** (25% of the 270 budget); Zoom rates its own 2,048-tap IR effect at 83.

The v2 kernel computes four outputs per pass, so every IR value loaded feeds four multiplies. Its inner loops run at
8 cycles per 16 multiply-adds, the most the C674x's two multipliers allow, so the 12,288 cycles of FIR work are at
the hardware floor. The rest (~3,200) is the EQ, knob smoothing, loop setup and memory traffic. The four new samples
are written into the history before the pass, and a 6-term correction restores the three old samples they
overwrite, because the slot buffer has only 16 spare bytes. On the PC the v2 output matches v1 within float
rounding (-127 to -141 dB), and on the pedal it sounds the same. v1 is kept in `archive/customir_v1.c`.

To measure again: build the probe from the current kernel (`probe/make_probe.py`), install it, put CIR PROBE
alone in an unsaved scratch patch, record the pedal's USB audio, run `probe/decode_probe.py <wav> 3` (left
channel = mean cycles, right = peak), then uninstall the probe.

## Parameters

| Knob | Range on screen | Default | Law (MS-80IR+) |
|---|---|---|---|
| LO | 0..100 | 50 | 1st-order low shelf, 80 Hz, -15..+15 dB |
| HI | 0..100 | 50 | below 50: peak cut, 3.2 kHz, Q 0.6, down to -15 dB; from 50: 1st-order high shelf, 4 kHz, up to +12.5 dB |
| BAL | -100..+100 | +100 | IR/dry crossfade; minus side inverts the IR's polarity |
| VOL | -60.0..6.0 dB | -18.0 | output level, applies to IR and dry |

## Build

```
bash tools/build.sh
```

Needs TI's C6000 code generation tools 8.5.0 and a StompHacks checkout with its Python `.venv`. Set `ZOOM_TI_CGT`
and `STOMPHACKS` to their folders, in the environment or in `tools/local.env` (git-ignored). Builds in a temporary
folder under `C:\tmp` (TI's linker breaks on paths with spaces).

Output goes to `out/` (the upload pairs). Per-effect reports
are in `build/cirN/REPORT.md`, and every check must pass. Replacing an installed effect means uninstalling it
first; its .ZIR survives that.

## IR files

The CustomIR Manager converts WAVs itself. From the command line:

```
python manager/irconv.py my_cab.wav MBCSTIR1.ZIR
```

44.1/48/88.2/96/176.4/192 kHz, 16/24/32-bit or float, mono or stereo (Left by default, `--channel R|mix`).
Resampled to 44.1 kHz, cut to 1,536 taps (34.8 ms) with a 128-tap fade if longer, not normalised (as Zoom does).

## Folders

`effect/` kernel, manifests, icons - `tools/` build, table and icon scripts - `manager/` CustomIR Manager app -
`probe/` DSP-load cycle probe - `ids/` id ledger overlay - `archive/` the v1 kernel. Created by the build (not in
git): `out/` upload pairs, `build/` reports, `effect/tables.bin`, `manager/dist/` exe.

## Open

- Nothing pending. A longer IR (2,048 taps, like Zoom) would need a bigger slot buffer than the firmware gives.

## Related

- [unofficial-zoom-ms60bplus-firmware](https://github.com/matheusbrasil/unofficial-zoom-ms60bplus-firmware): the
  community test firmware these effects need, as a patcher.
- [firmware-ms60bplus-analysis](https://github.com/matheusbrasil/firmware-ms60bplus-analysis): the firmware analysis behind both, covering
  the effect host and ABI, the DSP budget, how .ZIR files are loaded, and guides for safe testing and adding
  features.

## Credits

- [thammer/stomphacks](https://github.com/thammer/stomphacks) (MIT, Thomas Hammer):
  - the effects are built with its clean-room .ZD2 pipeline (`zd2_make_effect.py`) and follow its effect ABI
    contract (`sh_params.h`, docs/building-effects.md);
  - they are installed with its fail-closed `pedal_diy.py`;
  - ids follow its author-ledger scheme, and the cycle probe uses its playground id;
  - the CustomIR Manager vendors its `file_session.py` (pedal file transfers) and `test/mock_pedal.py` unchanged.
- [thammer/zoom-explorer](https://github.com/thammer/zoom-explorer) (MIT): its documentation of the MS Plus SysEx
  protocol (device identity, command list) was used in the firmware analysis behind this project. No zoom-explorer
  code is in this repository.
- Both build on [mungewell/zoom-zt2](https://github.com/mungewell/zoom-zt2).
- `tools/zic.py` (icon drawing, MIT) comes from the same author's Duke DI project.
- The knob laws and filter designs follow ZOOM's MS-80IR+ IR effect, decoded from its firmware. The tables are
  computed by `tools/bake_tables.py`; no ZOOM code or data is copied.
