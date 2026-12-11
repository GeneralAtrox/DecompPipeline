/* xb_d3d_tex.h, a draw's shader constants from the device (one translation unit with xb_d3d.c, for its state; here for the 400-line cap) */

/* Its shader constants the same way: the game writes most of them into the device inline (+16 * (120 + n) vertex, +16 * (376 + n) pixel,
 * where SetVertexShaderConstantF stores them), so each draw takes all 512 from there; with only the setters' few, text and meshes drew black.
 *
 * XB_CONST_FAST (on by default; =0 the old loop): a register is decoded again only when its 16 guest bytes differ from the ones it was last
 * decoded from (one SSE compare a register), and xb_gpu_set_constants copies only what differs and uploads only then (xb_gpu_draw.h). The
 * old loop read and swapped all 2048 words and copied all 512 registers each draw: 7.2 ms of every 123 ms gameplay frame on MAGNUS
 * (2026-11-14). Both copies are this thread's, as s_fetch_dev is: the worker and the render thread each keep their own.
 * XB_CONST_CHECK=1: each draw also runs the old loop and counts words and registers that differ from it (logged every 100 frames) */
static int const_fast(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_CONST_FAST"); on = !(e && e[0] == '0'); }
    return on;
}

static int const_check_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_CONST_CHECK"); on = e && e[0] == '1'; }
    return on;
}

/* XB_CONST_DIRTY (on by default; =0 as XB_CONST_FAST alone): four registers are compared at once, and only the span of registers that changed is
 * handed to xb_gpu_set_constants, which compared and copied all 256 of each kind again every draw. The span alone is enough only while the host's
 * registers are this thread's last ones: xb_gpu_const_epoch counts every write of them, and a draw that finds another's write (a recorded copy's
 * registers, SetVertexShaderConstantF, another thread) hands over all 256, as before. One thread draws at a time (the host context's rule), so
 * nothing writes between this thread's write and its reading of the count. XB_CONST_CHECK=1 checks every host register against the device as
 * before (none differing is the proof) */
static int const_dirty_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_CONST_DIRTY"); on = !(e && e[0] == '0'); }
    return on;
}

#include "xb_d3d_cuse.h"   /* XB_CONST_USE: only the registers the draw's shaders read; XB_CONST_USE_CHECK */

static LONG64 s_cc_draws, s_cc_words, s_cc_regs;   /* XB_CONST_CHECK: draws checked, decoded words and host registers that differ from the old loop */

static void const_check(const float (*v)[256 * 4])
{
    static unsigned said_frame = ~0u;
    unsigned p, k, j;
    for (p = 0; p < 2; p++) {
        const float *gpu = xb_gpu_constants((int)p);
        for (k = 0; k < 256 * 4; k++) {
            u32 w = rd32(s_fetch_dev + XB_D3D_FLOAT_OFFSET + 0x1000u * p + 4u * k), x;
            if (!cuse_reads(p, k >> 2)) continue;   /* XB_CONST_USE: a register no shader of the draw reads */
            memcpy(&x, &v[p][k], 4);
            if (x != w) s_cc_words++;
        }
        for (k = 0; k < 256; k++) {   /* the host's register as the old loop sets it: all of them, or a recorded copy's own */
            unsigned bad = 0;
            if (s_snap_mask && !(s_snap_mask[(p * 256 + k) >> 3] >> ((p * 256 + k) & 7) & 1)) continue;
            if (!cuse_reads(p, k)) continue;
            for (j = 0; j < 4; j++) {
                u32 y;
                memcpy(&y, &gpu[4 * k + j], 4);
                bad |= y != rd32(s_fetch_dev + XB_D3D_FLOAT_OFFSET + 0x1000u * p + 4u * (4 * k + j));
            }
            s_cc_regs += bad;
        }
    }
    s_cc_draws++;
    if (s_frame % 100u == 0u && said_frame != s_frame) {
        said_frame = s_frame;
        port_log("const check (XB_CONST_CHECK) at frame %u: %lld draws, %lld words and %lld host registers differ from the old loop\n", s_frame, s_cc_draws, s_cc_words, s_cc_regs);
    }
}

static void constants_from_device(void)
{
    static __declspec(thread) float v[2][256 * 4];
    static __declspec(thread) __declspec(align(16)) u8 raw[2][256 * 16];   /* XB_CONST_FAST: the guest bytes each register of v was decoded from */
    static __declspec(thread) int have_raw;
    static __declspec(thread) long t_epoch[2] = {-1, -1};   /* XB_CONST_DIRTY: the host registers' write count after this thread's last write */
    static int said;
    unsigned k, j, p, set[2] = {0, 0}, lo[2] = {256, 256}, hi[2] = {0, 0};
    int dirty[2] = {0, 0};
    int fast = const_fast(), logs = s_log_left > 0 || (s_frame >= 1500 && !said);
    for (p = 0; p < 2; p++) {
        if (fast) {
            const u8 *src = tc_base + s_fetch_dev + XB_D3D_FLOAT_OFFSET + 0x1000u * p;
            const __m128i swap = _mm_setr_epi8(3, 2, 1, 0, 7, 6, 5, 4, 11, 10, 9, 8, 15, 14, 13, 12);
            unsigned long long use = t_cuse[p];   /* XB_CONST_USE: the groups of four the draw's shaders read, every one outside a draw (xb_d3d_cuse.h) */
            unsigned long grp;
            dirty[p] = const_dirty_on() && have_raw && !s_snap_mask && t_epoch[p] == xb_gpu_const_epoch((int)p);
            while (_BitScanForward64(&grp, use)) {
                use &= use - 1u, k = 4u * grp;
                if (dirty[p]) {   /* XB_CONST_DIRTY: four registers at one compare, most of them unchanged */
                    const __m128i *s4 = (const __m128i *)(src + 16u * k), *r4 = (const __m128i *)&raw[p][16u * k];
                    __m128i e = _mm_and_si128(_mm_and_si128(_mm_cmpeq_epi8(_mm_loadu_si128(s4), _mm_load_si128(r4)), _mm_cmpeq_epi8(_mm_loadu_si128(s4 + 1), _mm_load_si128(r4 + 1))),
                                              _mm_and_si128(_mm_cmpeq_epi8(_mm_loadu_si128(s4 + 2), _mm_load_si128(r4 + 2)), _mm_cmpeq_epi8(_mm_loadu_si128(s4 + 3), _mm_load_si128(r4 + 3))));
                    if (_mm_movemask_epi8(e) == 0xffff) continue;
                }
                for (j = k; j < k + 4u; j++) {
                    __m128i g = _mm_loadu_si128((const __m128i *)(src + 16u * j));
                    if (have_raw && _mm_movemask_epi8(_mm_cmpeq_epi8(g, _mm_load_si128((const __m128i *)&raw[p][16u * j]))) == 0xffff) continue;
                    _mm_store_si128((__m128i *)&raw[p][16u * j], g);
                    _mm_storeu_si128((__m128i *)&v[p][4u * j], _mm_shuffle_epi8(g, swap));   /* each word byte-swapped, as rd32 reads it */
                    if (j < lo[p]) lo[p] = j;
                    hi[p] = j;
                }
            }
            if (logs)
                for (k = 0; k < 256 * 4; k++) {
                    u32 w;
                    memcpy(&w, &v[p][k], 4);
                    set[p] += w != 0;
                }
        } else
            for (k = 0; k < 256 * 4; k++) {
                u32 w = rd32(s_fetch_dev + XB_D3D_FLOAT_OFFSET + 0x1000u * p + 4u * k);
                memcpy(&v[p][k], &w, 4);
                set[p] += w != 0;
            }
        if (!s_snap_mask) {
            if (!dirty[p]) xb_gpu_set_constants((int)p, 0, 256, v[p]);
            else if (lo[p] <= hi[p]) xb_gpu_set_constants((int)p, lo[p], hi[p] - lo[p] + 1u, &v[p][4u * lo[p]]);   /* XB_CONST_DIRTY: the span that changed */
            t_epoch[p] = xb_gpu_const_epoch((int)p);
        } else {   /* a recorded copy's own registers; under XB_CONST_USE the next draw hands over all 256 again, as after another writer */
            if (const_use_on()) t_epoch[p] = -1;
            for (k = 0; k < 256; k++)
                if ((s_snap_mask[(p * 256 + k) >> 3] >> ((p * 256 + k) & 7) & 1) && cuse_reads(p, k)) xb_gpu_set_constants((int)p, k, 1, &v[p][4 * k]);
        }
    }
    have_raw = fast;
    if (const_check_on()) const_check((const float (*)[256 * 4])v);
    if (s_log_left > 0) {   /* which vertex registers hold a value, for the frame log (XB_LOG_FROM) */
        char regs[400];
        int at = 0;
        for (k = 0; k < 256 && at < (int)sizeof regs - 8; k++)
            if (v[0][4 * k] || v[0][4 * k + 1] || v[0][4 * k + 2] || v[0][4 * k + 3]) at += sprintf_s(regs + at, sizeof regs - at, " c%u", k);
        regs[at] = 0;
        D3D_LOG("d3d constants for the draw from %08x%s: %u vertex and %u pixel words set, c12 %s (%g %g %g %g); vertex registers set:%s\n", s_fetch_dev,
                s_snap_mask ? " (a recorded copy)" : "", set[0], set[1], s_snap_mask && !(s_snap_mask[1] & 0x10) ? "inherited" : "from here",
                v[0][48], v[0][49], v[0][50], v[0][51], regs);
    }
    if (s_frame >= 1500 && !said++) port_log("d3d constants from the device at frame %u: %u vertex and %u pixel words set, c0 %g %g %g %g\n", s_frame, set[0], set[1], v[0][0], v[0][1], v[0][2], v[0][3]);
}
