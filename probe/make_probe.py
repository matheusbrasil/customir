"""make_probe.py <stage dir> - stage the CUSTOMIR cycle probe for zd2_make_effect.py.

Writes into <stage dir>: cir_kernel.h (effect/customir.c turned into an inline function with the missing-file
shortcut removed, so the timed path is always the full FIR), cirprobe.c, tables.bin and manifest.json.
Playground id 0x09001100 / filename XXCIRPRB (StompHacks id scheme: own pedal only, never distributed)."""
import json, os, shutil, sys

here = os.path.dirname(os.path.abspath(__file__))
root = os.path.dirname(here)
out = sys.argv[1]
os.makedirs(out, exist_ok=True)

src = open(os.path.join(root, 'effect', 'customir.c')).read()
head = 'void SH_AUDIO_FN(void **instance, void **ctx)'
assert src.count(head) == 1
src = src.replace(head, 'static inline void cir_kernel(void **instance, void **ctx)')
short = '            use_fir = 0;\n'
assert src.count(short) == 1
src = src.replace(short, '            use_fir = 1;   /* probe: always time the full FIR */\n')
src = src.replace('#include "sh_params.h"\n', '')
open(os.path.join(out, 'cir_kernel.h'), 'w').write(src)

shutil.copy(os.path.join(here, 'cirprobe.c'), out)
shutil.copy(os.path.join(root, 'effect', 'tables.bin'), out)

m = json.load(open(os.path.join(root, 'effect', 'manifest_1.json')))
m.update({
    'name': 'CIRProbe', 'filename': 'XXCIRPRB', 'id': '09001100', 'display': 'CIR PROBE', 'badge': 'PR',
    'description': 'Test tool: runs the CUSTOMIR kernel (full 1,536-tap FIR) and outputs its measured DSP cycles '
                   'per call as tone pitch (A = mean, B = peak; cycles = 7e6 / Hz). Never save a patch with it.',
    'kernel': 'cirprobe.c', 'state_bytes': 80, 'dspload': 100,
})
m.pop('info_word0', None)          # class 0: the firmware leaves this slot's buffer alone
json.dump(m, open(os.path.join(out, 'manifest.json'), 'w'), indent=1)
print('staged probe in', out)
