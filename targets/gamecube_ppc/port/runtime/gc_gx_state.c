/* GX register state: the CP, XF and BP writes the decoder found, the vertex size each draw's descriptor gives, and the
 * BP writes that act at once (the draw-done and token signals, the EFB copy, TLUT loads, the TEV colour registers).
 *
 * The vertex layout (CP 0x50 VCD_LO, 0x60 VCD_HI, 0x70/0x80/0x90 + n VAT A/B/C) is the GameCube's documented format:
 * each attribute is absent, direct (its components in the table's format), or an 8- or 16-bit index into an array. */
#include <windows.h>
#include <intrin.h>
#include <stdlib.h>
#include <string.h>
#include "gc_gx_fcap.h"
#include "base.h"

GxState g_gx;
static u32 s_bp_count[256];
u32 gx_bp_count(u32 reg) { return s_bp_count[reg & 0xFFu]; }
static u32 s_cp_writes, s_xf_writes, s_bp_writes, s_draw_done, s_tokens;

void gx_cp_write(u32 reg, u32 v)
{
    g_gx.cp[reg & 0xFFu] = v;
    s_cp_writes++;
}

/* GC_XF_WATCH=ADDR (hex, a debugging run): XF writes to that word logged with the frame (the first 4 with the call stack) */
static void xf_watch(u32 addr, u32 v)
{
    static int on = -1;
    static u32 at, hits;
    if (on < 0) {
        char t[32];
        on = GetEnvironmentVariableA("GC_XF_WATCH", t, sizeof t) > 0;
        at = on ? (u32)strtoul(t, NULL, 16) : 0;
    }
    if (on && addr == at && hits++ < 4000) {
        port_log("xf watch: frame %u %04x <- %08x\n", gc_gx_frames(), addr, v);
        if (hits <= 4) gc_trace_dump();
    }
}

void gx_xf_write(u32 addr, u32 v)
{
    xf_watch(addr, v);
    if (addr < sizeof g_gx.xf / sizeof g_gx.xf[0]) g_gx.xf[addr] = v;
    s_xf_writes++;
}

/* BP 0x45 (PE_DONE) and 0x47/0x48 (PE tokens) signal the CPU through PE's registers and PI's causes; 0x52 runs an EFB
 * copy, to the XFB (bit 14) or to a texture. 0xfe masks the next write's bits. */
void gx_bp_write(u32 v)
{
    u32 reg = v >> 24, val = v & 0x00FFFFFFu, mask = g_gx.bp[0xFE] ? g_gx.bp[0xFE] : 0x00FFFFFFu;
    if (reg != 0xFEu) {
        val = (g_gx.bp[reg] & ~mask) | (val & mask);
        g_gx.bp[0xFE] = 0;
    }
    g_gx.bp[reg] = val;
    s_bp_writes++;
    s_bp_count[reg]++;
    switch (reg) {
    case 0x45u:
        s_draw_done++;
        gc_reg_set(0x100Au, gc_reg(0x100Au, 2) | 0x08u, 2);
        if (gc_reg(0x100Au, 2) & 0x02u) gc_irq_raise_later(GC_PI_PE_FINISH);
        break;
    case 0x47u: case 0x48u:
        s_tokens++;
        gc_reg_set(0x100Eu, val & 0xFFFFu, 2);
        if (reg == 0x47u) {
            gc_reg_set(0x100Au, gc_reg(0x100Au, 2) | 0x04u, 2);
            if (gc_reg(0x100Au, 2) & 0x01u) gc_irq_raise_later(GC_PI_PE_TOKEN);
        }
        break;
    case 0x52u: gx_efb_copy(val); break;
    case 0x64u: case 0x65u: gx_tmem_bp(reg, val); break;
    case 0x66u: gx_tex_invalidate(); break;
    case 0xE0u: case 0xE1u: case 0xE2u: case 0xE3u: case 0xE4u: case 0xE5u: case 0xE6u: case 0xE7u:
        if (val >> 23 & 1u) g_gx.tev_kon[reg - 0xE0u] = val; /* bit 23: a konstant colour, else a colour register */
        else g_gx.tev_reg[reg - 0xE0u] = val;
        break;
    default: break;
    }
}

/* LOAD_INDX_A..D: index (bits 16..31), count - 1 (12..15) and XF address (0..11); the words come from CP's array
 * 12 + which, big-endian */
void gx_load_indx(u32 which, u32 v)
{
    u32 n = (v >> 12 & 0xFu) + 1u, xa = v & 0xFFFu, at = g_gx.cp[0xACu + which] + (v >> 16) * g_gx.cp[0xBCu + which];
    const u8 *p = gx_mem(at, 4u * n);
    if (!p) return;
    for (u32 i = 0; i < n; i++) gx_xf_write(xa + i, (u32)p[4 * i] << 24 | (u32)p[4 * i + 1] << 16 | (u32)p[4 * i + 2] << 8 | p[4 * i + 3]);
}

/* PE's interrupt register (0xcc00100a): bit 0 token and bit 1 finish enables; bits 2 and 3 their status, cleared by
 * writing them. Each cause holds PI's while both its status and enable are set. */
int gc_pe_write(u32 off, u32 v, int size)
{
    u32 s;
    if (off != 0x100Au || size != 2) return 0;
    s = gc_reg(0x100Au, 2);
    s = (s & 0x0Cu & ~(v & 0x0Cu)) | (v & ~0x0Cu & 0xFFFFu);
    gc_reg_set(0x100Au, s, 2);
    gc_irq_level(GC_PI_PE_TOKEN, (s & 0x05u) == 0x05u);
    gc_irq_level(GC_PI_PE_FINISH, (s & 0x0Au) == 0x0Au);
    return 1;
}

static u32 comp_size(u32 fmt) { return fmt <= 1u ? 1u : fmt <= 3u ? 2u : 4u; }
static u32 color_size(u32 fmt)
{
    static const u32 k[8] = {2, 3, 4, 2, 3, 4, 4, 4};
    return k[fmt & 7u];
}

/* One attribute's bytes: mode 0 absent, 1 direct, 2 an 8-bit index, 3 a 16-bit index */
static u32 attr(u32 mode, u32 direct) { return mode == 0 ? 0 : mode == 1 ? direct : mode - 1u; }

u32 gx_vertex_size(u32 vat)
{
    static const struct { u8 cnt, fmt, which; } tex[8] = {{21, 22, 0}, {0, 1, 1}, {9, 10, 1}, {18, 19, 1}, {27, 28, 1}, {5, 6, 2},
                                                          {14, 15, 2}, {23, 24, 2}};
    u32 lo = g_gx.cp[0x50], hi = g_gx.cp[0x60], a = g_gx.cp[0x70 + (vat & 7u)], b = g_gx.cp[0x80 + (vat & 7u)];
    u32 c = g_gx.cp[0x90 + (vat & 7u)], size = 0;
    size += (lo & 1u) + __popcnt((lo >> 1) & 0xFFu);                     /* matrix indices: a byte each */
    size += attr(lo >> 9 & 3u, (a & 1u ? 3u : 2u) * comp_size(a >> 1 & 7u)); /* position */
    if (lo >> 11 & 3u) {                                                  /* normal (with binormal and tangent: 9) */
        u32 n = a >> 9 & 1u ? 9u : 3u, mode = lo >> 11 & 3u;
        size += mode == 1 ? n * comp_size(a >> 10 & 7u) : (n == 9 && (a >> 31) ? 3u : 1u) * (mode - 1u);
    }
    size += attr(lo >> 13 & 3u, color_size(a >> 14 & 7u)); /* colour 0 */
    size += attr(lo >> 15 & 3u, color_size(a >> 18 & 7u)); /* colour 1 */
    for (u32 t = 0; t < 8; t++) {
        u32 w = tex[t].which == 0 ? a : tex[t].which == 1 ? b : c;
        size += attr(hi >> (2 * t) & 3u, ((w >> tex[t].cnt & 1u) ? 2u : 1u) * comp_size(w >> tex[t].fmt & 7u));
    }
    return size;
}

void gx_state_report(void)
{
    port_log("gx state: %u CP, %u XF, %u BP writes; %u draw-done signals, %u tokens\n", s_cp_writes, s_xf_writes, s_bp_writes,
             s_draw_done, s_tokens);
}
