/* The XBE as the console's loader leaves it: the image header at the base, the preloaded sections at their addresses
 * (the rest by XeLoadSection), and the kernel thunk's data imports pointing at the kit's kernel data. Code imports keep
 * 0x80000000 | ordinal: translated code calls them by name (xb_kernel.h) and a call through the slot reaches the
 * kernel's host call by ordinal (xbp_call.c). The XBE is checked to be the one the tables were made from.
 *
 * Nearest existing: targets/xbox_x86/translator/xbx86/xbe.py (the same header reading, for the translator; this is
 * its C twin for the run, which needs the sections in guest memory, not an image file). */
#include <string.h>
#include "xbp.h"
#include "base.h"

XbpXbe xbp_xbe;
static const u8 *s_file;
static u32 s_size;
static const u32 k_entry_keys[2] = {0xA8FC57ABu, 0x94859D4Bu}, k_thunk_keys[2] = {0x5B6D40B6u, 0xEFB1F152u};

static u32 le32(u32 off)
{
    u32 v = 0;
    if (off <= s_size - 4u && s_size >= 4u) memcpy(&v, s_file + off, 4);
    return v;
}

static void load(u32 hdr)
{
    u32 va = rd32(hdr + 4u), vs = rd32(hdr + 8u), raw = rd32(hdr + 12u), rs = rd32(hdr + 16u);
    u8 *p = xbp_ram(va, vs);
    if (!p) xbp_stop("xbe", "a section outside guest memory", va);
    if (rs > vs) rs = vs;
    if (raw > s_size || rs > s_size - raw) rs = raw < s_size ? s_size - raw : 0;
    memcpy(p, s_file + raw, rs);
    memset(p + rs, 0, vs - rs);
}

u32 xbp_xbe_section_load(u32 hdr)
{
    u32 refs = rd32(hdr + 0x18u);
    if (!refs) load(hdr);
    wr32(hdr + 0x18u, refs + 1u);
    return 0;
}

void xbp_xbe_section_unload(u32 hdr)
{
    u32 refs = rd32(hdr + 0x18u);
    if (refs) wr32(hdr + 0x18u, refs - 1u);
}

int xbp_xbe_load(const u8 *file, u32 size)
{
    XbpXbe *x = &xbp_xbe;
    u32 ex, tx, data = 0, code = 0;
    s_file = file, s_size = size;
    if (size < 0x180u || memcmp(file, "XBEH", 4)) return 0;
    x->base = le32(0x104), x->hdr_size = le32(0x108), x->image_size = le32(0x10C), x->timestamp = le32(0x114);
    x->cert = le32(0x118), x->nsec = le32(0x11C), x->secs = le32(0x120), x->init_flags = le32(0x124);
    x->tls = le32(0x12C), x->stack_commit = le32(0x130);
    ex = le32(0x128), tx = le32(0x158);
    for (int k = 0; k < 2; k++) {
        u32 e = ex ^ k_entry_keys[k];
        if (e - x->base < x->image_size) {
            x->entry = e, x->thunk = tx ^ k_thunk_keys[k];
            break;
        }
    }
    if (x->base != xbp_image_base || x->timestamp != xbp_xbe_timestamp || x->entry != xbp_entry) return -1;
    if (x->hdr_size > size || !xbp_ram(x->base, x->hdr_size)) return 0;
    memcpy(xbp_ram(x->base, x->hdr_size), file, x->hdr_size);
    for (u32 i = 0; i < x->nsec; i++) {
        u32 hdr = x->secs + 56u * i;
        if (rd32(hdr) & 2u) xbp_xbe_section_load(hdr); /* preload */
    }
    for (u32 slot = x->thunk; rd32(slot); slot += 4u) {
        u32 ord = rd32(slot) & 0x7FFFFFFFu, d = xbp_kernel_data(ord);
        if (d) wr32(slot, d), data++;
        else code++;
    }
    port_log("xbe: %u sections, entry %08x, kernel imports %u code and %u data, TLS %08x, stack %u KB\n", x->nsec, x->entry,
             code, data, x->tls, x->stack_commit >> 10);
    return 1;
}
