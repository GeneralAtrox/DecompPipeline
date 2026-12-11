/* xb_d3d_const.h, XB_CONST_USE: a draw's constants for the registers its shaders read (one translation unit with xb_d3d.c).
 *
 * XB_CONST_USE (on by default; =0 every draw compares and decodes all 256 registers of each kind, as before): shader_convert.py records, when it
 * converts a shader, which groups of four constant registers its HLSL reads (XbShader.cgrp: bit g for c[4g..4g+3]; every group for a shader that
 * reads c[a0 + n], or any form the converter's scan does not know: shader_cuse.py). A draw then compares, decodes and hands over only those groups
 * (constants_from_device): constants_from_device was 3.1-3.4 ms of every gameplay frame on MAGNUS (2026-11-25), most of it the compare of all
 * 512 registers at each of about 1,400 draws a frame.
 *
 * Why a register left out is never wrong: v[] and raw[] are a pair (v is always the decode of raw), so a register not compared keeps a value the
 * host can be given safely while no shader reads it, and the next draw whose shader reads it compares raw with the device and decodes it then.
 * The host's copy follows the same rule as XB_CONST_DIRTY: while this thread's write is the last (the epoch), the host holds v; after another
 * writer, all 256 are handed over from v again. A call outside a draw (RunCommandBuffer's inherited registers) reads every group, as before.
 *
 * XB_CONST_USE_CHECK=1: after each draw's constants, the whole block is read from the device the old way (every word, rd32) and compared with
 * the host's registers in every group the draw's shaders read; registers that differ are counted (none is the proof), and so are the registers
 * outside those groups that the cut left different on the host (what the cut saved, not an error). Logged every 100 frames. XB_CONST_CHECK under
 * XB_CONST_USE checks the same groups only */
#include <intrin.h>   /* __popcnt64, _BitScanForward64 */

static int const_use_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_CONST_USE"); on = !(e && e[0] == '0'); }
    return on;
}

static int const_use_check_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_CONST_USE_CHECK"); on = e && e[0] == '1'; }
    return on;
}

static __declspec(thread) unsigned long long t_cuse[2] = {~0ull, ~0ull};   /* the groups the draw's vertex and pixel shaders read; all outside a draw */
static LONG64 s_cu_draws, s_cu_groups[2], s_cu_bad, s_cu_left;

static int cuse_reads(unsigned p, unsigned k)   /* register k of kind p is in a group the draw reads */
{
    return (int)(t_cuse[p] >> (k >> 2) & 1u);
}

static unsigned long long cuse_of(const XbShader *s)   /* a shader's groups; every group when the table has no record for it */
{
    return s && s->cgrp_ok ? s->cgrp : ~0ull;
}

static void const_use_check(void)
{
    static unsigned said_frame = ~0u;
    unsigned p, k, j;
    for (p = 0; p < 2; p++) {
        const float *gpu = xb_gpu_constants((int)p);
        s_cu_groups[p] += __popcnt64(t_cuse[p]);
        for (k = 0; k < 256; k++) {
            unsigned bad = 0;
            if (s_snap_mask && !(s_snap_mask[(p * 256 + k) >> 3] >> ((p * 256 + k) & 7) & 1)) continue;   /* a recorded copy sets only its own */
            for (j = 0; j < 4; j++) {
                u32 y;
                memcpy(&y, &gpu[4 * k + j], 4);
                bad |= y != rd32(s_fetch_dev + XB_D3D_FLOAT_OFFSET + 0x1000u * p + 4u * (4 * k + j));
            }
            if (cuse_reads(p, k)) s_cu_bad += bad;
            else s_cu_left += bad;
        }
    }
    s_cu_draws++;
    if (s_frame % 100u == 0u && said_frame != s_frame) {
        said_frame = s_frame;
        port_log("const use check (XB_CONST_USE_CHECK) at frame %u: %lld draws, %.1f vertex and %.1f pixel groups of four read a draw; %lld registers read differ from the device, "
                 "%lld not read left different\n", s_frame, s_cu_draws, (double)s_cu_groups[0] / (double)(s_cu_draws ? s_cu_draws : 1),
                 (double)s_cu_groups[1] / (double)(s_cu_draws ? s_cu_draws : 1), s_cu_bad, s_cu_left);
    }
}

static void constants_from_device(void);

static void constants_for_draw(const XbShader *vs)   /* draw_vertices: the draw's constants, for the groups its shaders read */
{
    if (const_use_on() && const_fast()) t_cuse[0] = cuse_of(vs), t_cuse[1] = cuse_of(xb_shader_find(s_ps_container));
    constants_from_device();
    if (const_use_check_on()) const_use_check();
    t_cuse[0] = t_cuse[1] = ~0ull;
}
