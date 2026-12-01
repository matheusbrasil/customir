/* cirprobe.c - CUSTOMIR cycle probe for the ZOOM MS-60B+ (test tool, playground id, never distributed).
 *
 * Runs the CUSTOMIR kernel (customir.c, transformed by make_probe.py into the inline function cir_kernel with
 * the missing-file shortcut removed, so the full 1,536-tap FIR always runs) and times every call with the C674x
 * time-stamp counter TSCL. Instead of audio it outputs two square waves whose PITCH encodes cycles per
 * 16-frame call (same encoding as the Duke DI probe, decoded by duke-di/validation/probe_decode.py):
 *   channel A: running mean      channel B: decaying peak (~20 s hold)      cycles = 7e6 / Hz
 * If the counter is not running, channel A plays a fixed 1 kHz marker and channel B is silent.
 * The FIR reads this slot's own IR buffer (instance[5]) whatever it holds; cost does not depend on the values
 * (C674x float units take denormals as zero). Never save a patch containing it.
 */
#include <stdint.h>
#include "sh_params.h"
#include <c6x.h>

#include "cir_kernel.h"

#define PROBE_K       7.0e6f
#define PROBE_HALF    (44100.0f / (2.0f * PROBE_K))
#define PROBE_AMP     0.25f
#define MARKER_HALF   22.05f

/* probe state words, after the kernel's (S_INIT = 12 is its last) */
#define P_MEAN  13
#define P_PEAK  14
#define P_PHA   15
#define P_PHB   16
#define P_SGA   17
#define P_SGB   18

static inline float clampp(float x, float lo, float hi) { return x < lo ? lo : (x > hi ? hi : x); }

static inline float square(float half, float *ph, float *sg)
{
    float s = *sg;
    if (!(s == 1.0f || s == -1.0f)) s = 1.0f;
    *ph += 1.0f;
    if (*ph >= half) {
        *ph -= half;
        if (*ph >= half) *ph = 0.0f;
        s = -s;
    }
    *sg = s;
    return PROBE_AMP * s;
}

void SH_AUDIO_FN(void **instance, void **ctx)
{
    float *eff = (float *)ctx[1];
    float *st  = (float *)instance[2];
    int i;

    if (((const uint32_t *)instance[2])[SH_STATE_GUARD_WORD] != SH_STATE_GUARD) {
        for (i = 0; i < SH_FRAMES; i++) {
            eff[i] = 0.0f;
            eff[i + SH_CH_B_OFFSET] = 0.0f;
        }
        return;
    }

    unsigned t0 = TSCL;
    unsigned t1 = TSCL;
    unsigned t2 = TSCL;
    cir_kernel(instance, ctx);
    unsigned t3 = TSCL;

    unsigned over = t1 - t0;
    unsigned span = t3 - t2;
    float c = (span > over) ? (float)(span - over) : 0.0f;

    float mean = st[P_MEAN];
    float peak = st[P_PEAK];
    if (!((mean - mean) == 0.0f)) mean = 0.0f;
    if (!((peak - peak) == 0.0f)) peak = 0.0f;
    if (c > 0.0f) {
        mean = (mean == 0.0f) ? c : mean + 0.001f * (c - mean);
        peak = (c > peak) ? c : peak - 0.00002f * peak;
    }
    st[P_MEAN] = mean;
    st[P_PEAK] = peak;

    float ha = (c > 0.0f) ? clampp(mean * PROBE_HALF, 2.0f, 2000.0f) : MARKER_HALF;
    float hb = clampp(peak * PROBE_HALF, 2.0f, 2000.0f);
    for (i = 0; i < SH_FRAMES; i++) {
        eff[i] = square(ha, &st[P_PHA], &st[P_SGA]);
        eff[i + SH_CH_B_OFFSET] = (c > 0.0f) ? square(hb, &st[P_PHB], &st[P_SGB]) : 0.0f;
    }
}
