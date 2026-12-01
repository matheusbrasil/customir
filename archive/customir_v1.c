/* customir.c - CUSTOMIR: a user-IR cabinet for the ZOOM MS-60B+, modelled on the MS-80IR+ IR effect.
 *
 * Signal flow (MS-80IR+ IR effect, firmware 1.10, decoded in zoom firmware/work/notes/ms80_ir.md):
 *   mono = (A + B) / 2 -> LO (1st-order low shelf, 80 Hz) -> HI (3.2 kHz peak cut / 4 kHz high shelf)
 *        -> FIR with the user IR (1,536 taps, direct form)                         = wet
 *   out_ch = VOL * (gIR * wet + gDry * in_ch)     BAL: gIR/gDry crossfade, gIR negated below centre
 *   bus_ch = in_ch + fade * (out_ch - in_ch)      firmware bypass crossfade
 *
 * Where the IR comes from: the manifest sets INFO word0 = 0x80, the class flag of the stock bass amps. At every
 * chain rebuild the firmware then loads "<this effect's file name>.ZIR" (6,144 B = 1,536 float32, stored
 * time-reversed) into the slot's 12,304-B SDRAM buffer, which the instance record publishes as instance[5]
 * (FUN_c01f89d4 -> FUN_c01dbbe4). If the file is missing it writes three unit impulses (1.0 at the end of each
 * 512-float block); this kernel detects that pattern and then plays the dry mono signal as "wet".
 * The upper 6,160 B of the same buffer hold this kernel's 1,536-float circular input history.
 *
 * All knob laws are precomputed into cir_tables (tools/bake_tables.py): the kernel only indexes tables.
 *
 * Rules kept from the StompHacks contract (docs/building-effects.md): guard prologue, coefficients read once
 * into locals and range-checked, silence when anything is not sane, +/-8 output clamp, no calls/divides/libm,
 * no statics. Deviation, documented: the kernel reads instance[5] (the firmware IR buffer), which the stock
 * amp effects use the same way; the pointer is range-checked against the MS-60B+ 1.20 buffer area first.
 */
#include <stdint.h>
#include "sh_params.h"
#include <c6x.h>

extern const float cir_tables[];

#define NTAPS      1536
#define T_LO       0          /* [101][5] b0 b1 b2 c3 c4 */
#define T_HI       505        /* [101][5] */
#define T_BAL      1010       /* [201][2] gIR gDry */
#define T_VOL      1412       /* [511] */

/* MS-60B+ fw 1.20: slot buffers 0xC0275900 + k * 0x3010, k = 0..5 */
#define IRBUF_LO   0xC0275900u
#define IRBUF_HI   (0xC0275900u + 5u * 0x3010u)
#define IRBUF_STEP 0x3010u

/* state layout (floats unless noted); guard word is placed by the scaffold (SH_STATE_GUARD_WORD) */
#define S_LO_X1    0
#define S_LO_Y1    1
#define S_HI_X1    2
#define S_HI_X2    3
#define S_HI_Y1    4
#define S_HI_Y2    5
#define S_VOL      6
#define S_GIR      7
#define S_GDRY     8
#define S_POS      9          /* uint32: index of the newest history sample */
#define S_READY    10         /* uint32: history cleared for this buffer */
#define S_BUF      11         /* uint32: buffer address the history belongs to */
#define S_INIT     12         /* uint32: smoothers primed */
#define READY_MAGIC 0x43495231u   /* "CIR1" */

/* knob coefficient (knob/max, already range-checked to 0..1) -> integer click 0..max */
#define KNOB(c, max) ((int)((c) * (float)(max) + 0.5f) > (max) ? (max) : (int)((c) * (float)(max) + 0.5f))

/* FIR dot products with aligned double-word loads only (LDDW, two per cycle; non-aligned LDNDW issues one per
 * cycle and halves the speed). H and X point at 8-byte aligned floats, c = number of float PAIRS.
 *   DOTA:  sum_j H[2j] X[2j]   + H[2j+1] X[2j+1]     (window start even)
 *   DOTS:  sum_j H[2j] X[2j+1] + H[2j+1] X[2j+2]     (window start odd: X is the aligned pair below the start;
 *          reads one float past the last pair, X[2c])
 * Eight accumulators a0..a7 (declared by the caller) hide the 4-cycle ADDSP latency. */
#define LOF(d) _itof(_lo(d))
#define HIF(d) _itof(_hi(d))
#define DOTA(H, X, c) do {                                                                    const double *restrict hh_ = (const double *)(H);                                     const double *restrict xx_ = (const double *)(X);                                     unsigned c_ = (c), q_ = c_ >> 2, k_;                                                  _nassert(((unsigned)hh_ & 7) == 0); _nassert(((unsigned)xx_ & 7) == 0);               for (k_ = 0; k_ < q_; k_++) {                                                             double h0 = hh_[0], h1 = hh_[1], h2 = hh_[2], h3 = hh_[3];                            double x0 = xx_[0], x1 = xx_[1], x2 = xx_[2], x3 = xx_[3];                            a0 += LOF(h0) * LOF(x0); a1 += HIF(h0) * HIF(x0);                                     a2 += LOF(h1) * LOF(x1); a3 += HIF(h1) * HIF(x1);                                     a4 += LOF(h2) * LOF(x2); a5 += HIF(h2) * HIF(x2);                                     a6 += LOF(h3) * LOF(x3); a7 += HIF(h3) * HIF(x3);                                     hh_ += 4; xx_ += 4;                                                               }                                                                                     for (k_ = 0; k_ < (c_ & 3u); k_++) {                                                      double h0 = hh_[k_], x0 = xx_[k_];                                                    a0 += LOF(h0) * LOF(x0); a1 += HIF(h0) * HIF(x0);                                 }                                                                                 } while (0)
#define DOTS(H, X, c) do {                                                                    const double *restrict hh_ = (const double *)(H);                                     const double *restrict xx_ = (const double *)(X);                                     unsigned c_ = (c), q_ = c_ >> 2, k_;                                                  _nassert(((unsigned)hh_ & 7) == 0); _nassert(((unsigned)xx_ & 7) == 0);               double xp = xx_[0];                                                                   for (k_ = 0; k_ < q_; k_++) {                                                             double h0 = hh_[0], h1 = hh_[1], h2 = hh_[2], h3 = hh_[3];                            double x1 = xx_[1], x2 = xx_[2], x3 = xx_[3], x4 = xx_[4];                            a0 += LOF(h0) * HIF(xp); a1 += HIF(h0) * LOF(x1);                                     a2 += LOF(h1) * HIF(x1); a3 += HIF(h1) * LOF(x2);                                     a4 += LOF(h2) * HIF(x2); a5 += HIF(h2) * LOF(x3);                                     a6 += LOF(h3) * HIF(x3); a7 += HIF(h3) * LOF(x4);                                     xp = x4; hh_ += 4; xx_ += 4;                                                      }                                                                                     for (k_ = 0; k_ < (c_ & 3u); k_++) {                                                      double h0 = hh_[k_], xn = xx_[k_ + 1];                                                a0 += LOF(h0) * HIF(xp); a1 += HIF(h0) * LOF(xn);                                     xp = xn;                                                                          }                                                                                 } while (0)

void SH_AUDIO_FN(void **instance, void **ctx)
{
    const float *coef = (const float *)instance[1];
    float *eff        = (float *)ctx[1];
    float *st         = (float *)instance[2];
    uint32_t *stu     = (uint32_t *)instance[2];
    int i;

    /* ---- guard prologue ------------------------------------------------------------------------------- */
    unsigned ok = 1;
#ifdef SH_STATE_GUARD
    if (stu[SH_STATE_GUARD_WORD] != SH_STATE_GUARD)
        ok = 0;
#endif
    const float fade = coef[SH_COEFF_BYPASS];
    const float kLo  = coef[SH_PARAM_LO];
    const float kHi  = coef[SH_PARAM_HI];
    const float kBal = coef[SH_PARAM_BAL];
    const float kVol = coef[SH_PARAM_VOL];
    if (!(fade >= 0.0f && fade <= 1.0f)) ok = 0;
    if (!(kLo  >= 0.0f && kLo  <= 1.0f)) ok = 0;
    if (!(kHi  >= 0.0f && kHi  <= 1.0f)) ok = 0;
    if (!(kBal >= 0.0f && kBal <= 1.0f)) ok = 0;
    if (!(kVol >= 0.0f && kVol <= 1.0f)) ok = 0;

    uint32_t ba = (uint32_t)instance[5];
    unsigned have_buf = 0;               /* must be exactly one of the six slot buffers (no divide: compare) */
    {
        uint32_t cand = IRBUF_LO;
        for (i = 0; i < 6; i++, cand += IRBUF_STEP)
            if (ba == cand) have_buf = 1;
    }

    if (!ok) {
        for (i = 0; i < SH_FRAMES; i++) {
            eff[i] = 0.0f;
            eff[i + SH_CH_B_OFFSET] = 0.0f;
        }
        return;
    }

    /* ---- knob tables ---------------------------------------------------------------------------------- */
    const float *lo  = &cir_tables[T_LO + 5 * KNOB(kLo, 100)];
    const float *hi  = &cir_tables[T_HI + 5 * KNOB(kHi, 100)];
    const float *bal = &cir_tables[T_BAL + 2 * KNOB(kBal, 200)];
    const float tVol  = cir_tables[T_VOL + KNOB(kVol, 510)];
    const float tGir  = bal[0];
    const float tGdry = bal[1];
    const float lb0 = lo[0], lb1 = lo[1], lc3 = lo[3];
    const float hb0 = hi[0], hb1 = hi[1], hb2 = hi[2], hc3 = hi[3], hc4 = hi[4];

    float sVol = st[S_VOL], sGir = st[S_GIR], sGdry = st[S_GDRY];
    if (stu[S_INIT] != READY_MAGIC) {          /* first block after init: start at the targets, no fade-in */
        sVol = tVol; sGir = tGir; sGdry = tGdry;
        stu[S_INIT] = READY_MAGIC;
    }

    /* ---- IR buffer and history ------------------------------------------------------------------------ */
    const float *hr = (const float *)ba;       /* time-reversed IR, 1,536 taps */
    float *hist     = (float *)(ba + NTAPS * 4u);
    unsigned use_fir = have_buf;
    if (have_buf) {
        /* firmware fallback (file missing): 1.0 at the end of each 512-float block, zero elsewhere */
        if (hr[511] == 1.0f && hr[1023] == 1.0f && hr[1535] == 1.0f && hr[0] == 0.0f && hr[510] == 0.0f)
            use_fir = 0;
        if (stu[S_READY] != READY_MAGIC || stu[S_BUF] != ba) {
            for (i = 0; i < NTAPS; i++) hist[i] = 0.0f;
            stu[S_POS] = NTAPS - 1;
            stu[S_BUF] = ba;
            stu[S_READY] = READY_MAGIC;
        }
    }

    float lx1 = st[S_LO_X1], ly1 = st[S_LO_Y1];
    float hx1 = st[S_HI_X1], hx2 = st[S_HI_X2], hy1 = st[S_HI_Y1], hy2 = st[S_HI_Y2];
    unsigned pos = stu[S_POS];
    if (pos >= NTAPS) pos = NTAPS - 1;

    for (i = 0; i < SH_FRAMES; i++) {
        const float a = eff[i];
        const float b = eff[i + SH_CH_B_OFFSET];
        const float x = 0.5f * (a + b);

        /* LO: 1st-order low shelf (designer type 9) */
        float y = lb0 * x + lb1 * lx1 + lc3 * ly1;
        lx1 = x; ly1 = y;
        /* HI: peak (type 10) or 1st-order high shelf (type 8) */
        float z = hb0 * y + hb1 * hx1 + hb2 * hx2 + hc3 * hy1 + hc4 * hy2;
        hx2 = hx1; hx1 = y; hy2 = hy1; hy1 = z;

        float wet;
        if (use_fir) {
            /* newest sample at pos; window = the last 1,536 samples, oldest first, starting at pos + 1 */
            pos = (pos == NTAPS - 1) ? 0 : pos + 1;
            hist[pos] = z;
            if (pos == 0) hist[NTAPS] = z;     /* mirror of hist[0] in the buffer's 16 spare bytes, for DOTS */
            unsigned s = (pos == NTAPS - 1) ? 0 : pos + 1;   /* window start: hist[s], oldest */
            float a0 = 0.0f, a1 = 0.0f, a2 = 0.0f, a3 = 0.0f, a4 = 0.0f, a5 = 0.0f, a6 = 0.0f, a7 = 0.0f;
            if ((s & 1u) == 0) {
                DOTA(hr, hist + s, (NTAPS - s) >> 1);              /* hr[0 .. N-s)  x hist[s .. N) */
                DOTA(hr + (NTAPS - s), hist, s >> 1);               /* hr[N-s .. N)  x hist[0 .. s) */
            } else {
                unsigned se = s - 1;                                 /* even pair start below s */
                DOTS(hr, hist + se, (NTAPS - se) >> 1);            /* uses hist[N] = hist[0] at the wrap */
                DOTS(hr + (NTAPS - se), hist, se >> 1);
            }
            float acc0 = (a0 + a1) + (a2 + a3), acc1 = (a4 + a5) + (a6 + a7);
            wet = acc0 + acc1;
        } else {
            wet = z;
        }

        sVol  += 0.002f * (tVol  - sVol);
        sGir  += 0.002f * (tGir  - sGir);
        sGdry += 0.002f * (tGdry - sGdry);
        const float w = sGir * wet;
        float oa = sVol * (w + sGdry * a);
        float ob = sVol * (w + sGdry * b);
        oa = a + fade * (oa - a);
        ob = b + fade * (ob - b);
        if (!(oa > -8.0f && oa < 8.0f)) oa = 0.0f;
        if (!(ob > -8.0f && ob < 8.0f)) ob = 0.0f;
        eff[i] = oa;
        eff[i + SH_CH_B_OFFSET] = ob;
    }

    /* scrub filter state so a NaN can never latch */
    if (!(ly1 > -64.0f && ly1 < 64.0f)) { lx1 = 0.0f; ly1 = 0.0f; }
    if (!(hy1 > -64.0f && hy1 < 64.0f && hy2 > -64.0f && hy2 < 64.0f)) { hx1 = hx2 = hy1 = hy2 = 0.0f; }
    st[S_LO_X1] = lx1; st[S_LO_Y1] = ly1;
    st[S_HI_X1] = hx1; st[S_HI_X2] = hx2; st[S_HI_Y1] = hy1; st[S_HI_Y2] = hy2;
    st[S_VOL] = sVol; st[S_GIR] = sGir; st[S_GDRY] = sGdry;
    stu[S_POS] = pos;
}
