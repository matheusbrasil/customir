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
 * The upper 6,160 B of the same buffer hold this kernel's 1,536-float circular input history plus a 4-float mirror
 * of its first 4 samples (hist[1536..1539] = hist[0..3]).
 *
 * v2 FIR (2026-11-30): 4 outputs per pass (4 passes per 16-frame call). Each IR pair load feeds 4 outputs, so loads
 * per multiply drop 4x (fewer L1D bank conflicts) and loop set-ups drop 8x; the loop is bound by the two .M units
 * (16 MPYSP per 8 cycles). The 4 new samples are written before the pass; the 3 old samples they overwrite are
 * still in the windows of the earlier outputs, which a 6-term correction restores exactly. The window start s is
 * kept a multiple of 4 (pos = 2 mod 4 before every pass), so both segments split on whole 4-tap groups and every
 * load is an aligned LDDW. v1 (one output per pass, measured 21,054 cycles/call) is in customir/archive.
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
#ifndef IRBUF_LO               /* overridable for the host test only */
#define IRBUF_LO   0xC0275900u
#endif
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
#define READY_MAGIC 0x43495232u   /* "CIR2": v2 history layout */

/* knob coefficient (knob/max, already range-checked to 0..1) -> integer click 0..max */
#define KNOB(c, max) ((int)((c) * (float)(max) + 0.5f) > (max) ? (max) : (int)((c) * (float)(max) + 0.5f))

/* 4-output FIR dot product, aligned double-word loads only (non-aligned LDNDW would halve the load rate).
 *   o = 0..3:  a_o + b_o += sum_{t < 4q} H[t] * X[t + o]
 * H and X point at 8-byte aligned floats; reads H[0 .. 4q) and X[0 .. 4q + 3]. Per iteration: 4 taps x 4 outputs
 * = 16 MPYSP (8 cycles on the two .M units), 4 LDDW. Products are paired before the accumulate, so each of the
 * eight accumulators a0..a3, b0..b3 (declared by the caller) carries one ADDSP per iteration. */
#define LOF(d) _itof(_lo(d))
#define HIF(d) _itof(_hi(d))
#define DOT4(H, X, q) do { \
    const double *restrict hh_ = (const double *)(H); \
    const double *restrict xx_ = (const double *)(X); \
    unsigned q_ = (q), k_; \
    _nassert(((unsigned)hh_ & 7) == 0); _nassert(((unsigned)xx_ & 7) == 0); \
    double xa_ = xx_[0], xb_ = xx_[1]; \
    for (k_ = 0; k_ < q_; k_++) { \
        double h01 = hh_[0], h23 = hh_[1], xc_ = xx_[2], xd_ = xx_[3]; \
        float H0 = LOF(h01), H1 = HIF(h01), H2 = LOF(h23), H3 = HIF(h23); \
        float X0 = LOF(xa_), X1 = HIF(xa_), X2 = LOF(xb_), X3 = HIF(xb_); \
        float X4 = LOF(xc_), X5 = HIF(xc_), X6 = LOF(xd_); \
        a0 += H0 * X0 + H1 * X1;  b0 += H2 * X2 + H3 * X3; \
        a1 += H0 * X1 + H1 * X2;  b1 += H2 * X3 + H3 * X4; \
        a2 += H0 * X2 + H1 * X3;  b2 += H2 * X4 + H3 * X5; \
        a3 += H0 * X3 + H1 * X4;  b3 += H2 * X5 + H3 * X6; \
        xa_ = xc_; xb_ = xd_; hh_ += 2; xx_ += 2; \
    } \
} while (0)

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
        if (stu[S_READY] != READY_MAGIC || stu[S_BUF] != ba || stu[S_POS] >= NTAPS || (stu[S_POS] & 3u) != 2u) {
            for (i = 0; i < NTAPS + 4; i++) hist[i] = 0.0f;
            stu[S_POS] = NTAPS - 2;          /* newest sample; keeps every pass's window start a multiple of 4 */
            stu[S_BUF] = ba;
            stu[S_READY] = READY_MAGIC;
        }
    }

    float lx1 = st[S_LO_X1], ly1 = st[S_LO_Y1];
    float hx1 = st[S_HI_X1], hx2 = st[S_HI_X2], hy1 = st[S_HI_Y1], hy2 = st[S_HI_Y2];
    unsigned pos = stu[S_POS];              /* valid (< NTAPS, = 2 mod 4) whenever use_fir: checked above */

    /* LO: 1st-order low shelf (designer type 9); HI: peak (type 10) or 1st-order high shelf (type 8) */
#define EQ(x, z) do { \
        float y_ = lb0 * (x) + lb1 * lx1 + lc3 * ly1; \
        lx1 = (x); ly1 = y_; \
        (z) = hb0 * y_ + hb1 * hx1 + hb2 * hx2 + hc3 * hy1 + hc4 * hy2; \
        hx2 = hx1; hx1 = y_; hy2 = hy1; hy1 = (z); \
    } while (0)
    /* gains, bypass crossfade and clamp for frame f with wet signal w */
#define OUT(f, wet) do { \
        const float ia_ = eff[(f)], ib_ = eff[(f) + SH_CH_B_OFFSET]; \
        sVol  += 0.002f * (tVol  - sVol); \
        sGir  += 0.002f * (tGir  - sGir); \
        sGdry += 0.002f * (tGdry - sGdry); \
        const float w_ = sGir * (wet); \
        float oa_ = sVol * (w_ + sGdry * ia_); \
        float ob_ = sVol * (w_ + sGdry * ib_); \
        oa_ = ia_ + fade * (oa_ - ia_); \
        ob_ = ib_ + fade * (ob_ - ib_); \
        if (!(oa_ > -8.0f && oa_ < 8.0f)) oa_ = 0.0f; \
        if (!(ob_ > -8.0f && ob_ < 8.0f)) ob_ = 0.0f; \
        eff[(f)] = oa_; \
        eff[(f) + SH_CH_B_OFFSET] = ob_; \
    } while (0)

    for (i = 0; i < SH_FRAMES; i += 4) {
        float z0, z1, z2, z3;
        EQ(0.5f * (eff[i]     + eff[i     + SH_CH_B_OFFSET]), z0);
        EQ(0.5f * (eff[i + 1] + eff[i + 1 + SH_CH_B_OFFSET]), z1);
        EQ(0.5f * (eff[i + 2] + eff[i + 2 + SH_CH_B_OFFSET]), z2);
        EQ(0.5f * (eff[i + 3] + eff[i + 3 + SH_CH_B_OFFSET]), z3);

        float w0 = z0, w1 = z1, w2 = z2, w3 = z3;
        if (use_fir) {
            /* the 4 new samples go to q0..q3 = pos+1 .. pos+4 (mod N); output o's window (oldest first) starts
             * at q_o + 1, so s = q1 is output 0's start and a multiple of 4 */
            unsigned q0 = pos + 1u;          /* pos <= N-2, so q0 <= N-1 */
            unsigned q1 = (q0 == NTAPS - 1) ? 0u : q0 + 1u;
            unsigned q2 = q1 + 1u, q3 = q1 + 2u;     /* q1 = 0 mod 4 and <= N-4 */
            const float d1 = hist[q1] - z1, d2 = hist[q2] - z2, d3 = hist[q3] - z3;   /* old - new */
            hist[q0] = z0; hist[q1] = z1; hist[q2] = z2; hist[q3] = z3;
            hist[NTAPS] = hist[0]; hist[NTAPS + 1] = hist[1];          /* mirror, read past the end of */
            hist[NTAPS + 2] = hist[2]; hist[NTAPS + 3] = hist[3];      /* the first segment */
            pos = q3;
            const unsigned s4 = q1;
            float a0 = 0.0f, a1 = 0.0f, a2 = 0.0f, a3 = 0.0f, b0 = 0.0f, b1 = 0.0f, b2 = 0.0f, b3 = 0.0f;
            DOT4(hr, hist + s4, (NTAPS - s4) >> 2);        /* taps [0, N-s)  x hist[s+o ..]     */
            DOT4(hr + (NTAPS - s4), hist, s4 >> 2);         /* taps [N-s, N)  x hist[o ..]       */
            /* the windows of outputs 0..2 should still hold the old values at q1..q3 (taps 0..2, oldest) */
            const float h0 = hr[0], h1 = hr[1], h2 = hr[2];
            w0 = (a0 + b0) + (h0 * d1 + h1 * d2 + h2 * d3);
            w1 = (a1 + b1) + (h0 * d2 + h1 * d3);
            w2 = (a2 + b2) + h0 * d3;
            w3 = a3 + b3;
        }
        OUT(i, w0);
        OUT(i + 1, w1);
        OUT(i + 2, w2);
        OUT(i + 3, w3);
    }
#undef EQ
#undef OUT

    /* scrub filter state so a NaN can never latch */
    if (!(ly1 > -64.0f && ly1 < 64.0f)) { lx1 = 0.0f; ly1 = 0.0f; }
    if (!(hy1 > -64.0f && hy1 < 64.0f && hy2 > -64.0f && hy2 < 64.0f)) { hx1 = hx2 = hy1 = hy2 = 0.0f; }
    st[S_LO_X1] = lx1; st[S_LO_Y1] = ly1;
    st[S_HI_X1] = hx1; st[S_HI_X2] = hx2; st[S_HI_Y1] = hy1; st[S_HI_Y2] = hy2;
    st[S_VOL] = sVol; st[S_GIR] = sGir; st[S_GDRY] = sGdry;
    stu[S_POS] = pos;
}
