/* The write-gather pipe (0xcc008000). While linked to CP, commands are decoded as soon as they are complete and CP's
 * read pointer follows PI's write pointer. With CP unlinked, GX can redirect PI to a display-list buffer. Gather
 * bursts write guest memory there, and the commands are decoded only when the GPU later reads the list via CALL_DL.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_d3d.c replaces a library at its call sites; on the GameCube the
 * GX library is translated and its output, the command stream, is what the kit reads. */
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include "gc_gx_fcap.h"
#include "base.h"

#define PIPE_CAP 0x40000u
#define GATHER_BYTES 32u
#define PI_FIFO_ADDR 0x03FFFFE0u
#define PI_FIFO_WRAP 0x04000000u
static u8 s_pipe[PIPE_CAP];
static u32 s_len;
static u8 s_gather[GATHER_BYTES];
static u32 s_gather_len;
static int s_linked;
static u64 s_bytes;
static u32 s_cmds[256], s_bad, s_dl_calls, s_lost;
#ifdef GC_GPU_REPLAY
static u32 s_max_draw, s_draw;
static int s_cut, s_invalid;
#endif

static u32 be16(const u8 *p) { return (u32)p[0] << 8 | p[1]; }
static u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }

/* One command at p (avail bytes): its length, 0 if not all there yet, or ~0u if the byte is no command */
static u32 command(const u8 *p, u32 avail, int depth)
{
    u32 op = p[0], need;
    switch (op) {
    case GX_NOP: case GX_INVL_VC: case GX_METRICS: need = 1; break;
    case GX_LOAD_CP: need = 6; break;
    case GX_LOAD_BP: case GX_LOAD_INDX_A: case GX_LOAD_INDX_B: case GX_LOAD_INDX_C: case GX_LOAD_INDX_D: need = 5; break;
    case GX_CALL_DL: need = 9; break;
    case GX_LOAD_XF: need = avail >= 3 ? 5u + 4u * (be16(p + 1) + 1u) : 3u; break;
    default:
        if (op < 0x80u) return ~0u;
        need = avail >= 3 ? 3u + be16(p + 1) * gx_vertex_size(op & 7u) : 3u;
        break;
    }
    if (avail < need) return 0;
#ifndef GC_GPU_REPLAY
    if (!depth) {
        static u32 started = UINT32_MAX;
        u32 frame = gc_gx_frames();
        if (started != frame) {
            started = frame;
            fcap_poll_frame(frame + 1u);
            if (g_fcap_on) gx_fcap_begin();
            gx_pack_start();
        }
    }
#endif
    if (gx_pack_on && !depth) gx_pack_cmd(p, need);
    s_cmds[op >= 0x80u ? op & 0xF8u : op >= GX_LOAD_INDX_A && op <= GX_LOAD_INDX_D ? GX_LOAD_INDX_A : op]++;
    switch (op) {
    case GX_LOAD_CP: gx_cp_write(p[1], be32(p + 2)); break;
    case GX_LOAD_BP: gx_bp_write(be32(p + 1)); break;
    case GX_LOAD_XF: {
        u32 n = be16(p + 1) + 1u, at = be16(p + 3);
        for (u32 i = 0; i < n; i++) gx_xf_write(at + i, be32(p + 5 + 4 * i));
        break;
    }
    case GX_LOAD_INDX_A: case GX_LOAD_INDX_B: case GX_LOAD_INDX_C: case GX_LOAD_INDX_D: gx_load_indx((op - GX_LOAD_INDX_A) >> 3, be32(p + 1)); break;
    case GX_CALL_DL: {
        u32 addr = be32(p + 1), size = be32(p + 5);
        const u8 *dl = gx_mem(addr, size);
        s_dl_calls++;
        if (gx_trace_on()) port_log("trace call_dl %08x size %u depth %d at %p\n", addr, size, depth, (const void *)dl);
        if (dl && depth < 2) {
            for (u32 at = 0, k; at < size; at += k) {
                k = command(dl + at, size - at, depth + 1);
#ifdef GC_GPU_REPLAY
                if (s_cut || s_invalid) break;
                if (!k || k == ~0u) { s_invalid = 1; break; }
#else
                if (!k || k == ~0u) break;
#endif /* a list ends in padding (NOPs) or garbage past its last command */
            }
        }
#ifdef GC_GPU_REPLAY
        else s_invalid = 1;
#endif
        break;
    }
    default:
        if (op >= 0x80u) {
#ifdef GC_GPU_REPLAY
            if (g_fcap_on && s_draw == s_max_draw) { s_cut = 1; break; }
#endif
            gx_draw(op & 0xF8u, op & 7u, be16(p + 1), p + 3, need - 3u);
#ifdef GC_GPU_REPLAY
            if (g_fcap_on && ++s_draw == s_max_draw) s_cut = 1;
#endif
        }
        break;
    }
    if (gx_pack_on && !depth) gx_pack_check_end();
    return need;
}

static void advance_pointers(u32 n)
{
    u32 base = gc_reg(0x300Cu, 4), end = gc_reg(0x3010u, 4), wp = gc_reg(0x3014u, 4) & 0x03FFFFFFu;
    if (end > base) {
        wp += n;
        while (wp >= end) wp -= end - base; /* the ring wraps: the hardware's wrap bit is not modelled */
        gc_reg_set(0x3014u, wp, 4);
        gc_reg_set(0x0034u, wp & 0xFFFFu, 2), gc_reg_set(0x0036u, wp >> 16, 2); /* CP write pointer */
        gc_reg_set(0x0038u, wp & 0xFFFFu, 2), gc_reg_set(0x003Au, wp >> 16, 2); /* CP read pointer: drained */
        gc_reg_set(0x0030u, 0, 2), gc_reg_set(0x0032u, 0, 2);                   /* read-write distance */
    }
}

void gc_wgp_link(int linked)
{
    s_linked = linked;
}

void gc_wgp_reset_gather(void)
{
    s_gather_len = 0;
}

static void record_burst(void)
{
    u32 pi = gc_reg(0x3014u, 4), wp = pi & PI_FIFO_ADDR;
    u32 base = gc_reg(0x300Cu, 4) & PI_FIFO_ADDR, end = gc_reg(0x3010u, 4) & PI_FIFO_ADDR;
    if (base <= wp && wp <= end) {
        u8 *dst = gc_ram(wp, GATHER_BYTES);
        if (dst) memcpy(dst, s_gather, GATHER_BYTES);
        else s_lost += GATHER_BYTES;
        gc_reg_set(0x3014u, wp == end ? base | PI_FIFO_WRAP : (wp + GATHER_BYTES) | (pi & PI_FIFO_WRAP), 4);
    } else {
        s_lost += GATHER_BYTES;
    }
    s_gather_len = 0;
}

void gc_wgp_write(u32 v, int size)
{
    u32 at = 0, k;
    s_bytes += (u32)size;
    if (!s_linked) {
        for (int i = size - 1; i >= 0; i--) {
            s_gather[s_gather_len++] = (u8)(v >> (8 * i));
            if (s_gather_len == GATHER_BYTES) record_burst();
        }
        return;
    }
    if (s_len + 4u > PIPE_CAP) { /* a command longer than the pipe's buffer: drop what is held (counted) */
        s_lost += s_len;
        s_len = 0;
    }
    for (int i = size - 1; i >= 0; i--) s_pipe[s_len++] = (u8)(v >> (8 * i));
    advance_pointers((u32)size);
    while (at < s_len) {
        k = command(s_pipe + at, s_len - at, 0);
        if (!k) break;
        if (k == ~0u) { /* not a command: skip the byte, as the decoder must keep going */
            s_bad++;
            k = 1;
        }
        at += k;
    }
    if (at) memmove(s_pipe, s_pipe + at, s_len -= at);
}

#ifdef GC_GPU_REPLAY
int gx_fifo_replay(const u8 *data, u32 size, u32 max_draw, int (*before)(u32, void *), void *ctx)
{
    u32 at = 0;
    s_max_draw = max_draw;
    s_draw = 0;
    s_cut = s_invalid = 0;
    while (at < size) {
        u32 n;
        if (!before(at, ctx)) return -1;
        n = command(data + at, size - at, 0);
        if (s_invalid || !n || n == ~0u) return -1;
        if (s_cut) return 1;
        at += n;
    }
    return before(at, ctx) ? 0 : -1;
}
#endif

void gc_gx_report(void)
{
    static const struct { u32 op; const char *name; } k[] = {{GX_NOP, "nop"}, {GX_LOAD_CP, "cp"}, {GX_LOAD_XF, "xf"}, {GX_LOAD_BP, "bp"},
        {GX_LOAD_INDX_A, "indx"}, {GX_CALL_DL, "call_dl"}, {GX_INVL_VC, "invl_vc"}, {GX_DRAW_QUADS, "quads"},
        {GX_DRAW_TRIANGLES, "triangles"}, {GX_DRAW_TRISTRIP, "tristrip"}, {GX_DRAW_TRIFAN, "trifan"}, {GX_DRAW_LINES, "lines"},
        {GX_DRAW_LINESTRIP, "linestrip"}, {GX_DRAW_POINTS, "points"}};
    char line[600];
    int n = sprintf_s(line, sizeof line, "gx pipe: %llu bytes, %u display lists, %u bytes not a command, %u dropped; commands:",
                      (unsigned long long)s_bytes, s_dl_calls, s_bad, s_lost);
    for (unsigned i = 0; i < sizeof k / sizeof k[0]; i++)
        if (s_cmds[k[i].op]) n += sprintf_s(line + n, sizeof line - n, " %s %u", k[i].name, s_cmds[k[i].op]);
    port_log("%s\n", line);
    gx_state_report();
    gx_d3d_report();
}
