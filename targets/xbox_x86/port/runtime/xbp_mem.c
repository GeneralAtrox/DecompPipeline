/* Guest memory of the original Xbox port: xb_rt.h's rd and wr over 64 MB of little-endian RAM, its kernel view at
 * 0x80000000, the NV2A framebuffer aperture at 0xF0000000, the devices' registers (0xFD000000..0xFEFFFFFF) as a file whose
 * accesses are counted per 4 KB page, and the flash (0xFF000000..) as zeros. The null page (0..0xFFFF) and anything
 * else stop the run with a fault.
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_mem.c (big-endian MEM1 and Flipper's registers); the judge's
 * runner (targets/xbox_x86/runtime/xb_runner.c) logs every store and knows only the image, a scratch and a stack. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

#define MMIO_BASE 0xFD000000u
#define NV2A_VRAM_BASE 0xF0000000u
#define MMIO_SIZE 0x02000000u
#define MMIO_PAGES (MMIO_SIZE >> 12)

u8 *xbp_mem;
static u8 *s_mmio;
static u8 s_rom[8];
static u32 s_page_rd[MMIO_PAGES], s_page_wr[MMIO_PAGES];
static u64 s_mmio_rd, s_mmio_wr, s_rom_rd;

int xbp_mem_init(void)
{
    xbp_mem = (u8 *)VirtualAlloc(NULL, XBP_RAM_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    s_mmio = (u8 *)VirtualAlloc(NULL, MMIO_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    return xbp_mem && s_mmio;
}

u8 *xbp_ram(u32 a, u32 n)
{
    u32 o = a >= NV2A_VRAM_BASE ? a - NV2A_VRAM_BASE : a >= XBP_KSEG ? a - XBP_KSEG : a;
    if (a < XBP_KSEG && a < 0x10000u) return NULL; /* the title's null page */
    if (o < XBP_RAM_SIZE && n <= XBP_RAM_SIZE - o) return xbp_mem + o;
    return NULL;
}

static u8 *slow(u32 a, u32 n, int wr)
{
    u8 *p = xbp_ram(a, n);
    if (p) {
#ifndef XBP_GPU_REPLAY
        if (!wr && a >= XBP_KBLK + XBP_K_DATA && a < XBP_KBLK + XBP_K_TLS) {
            u32 tick = xbp_kernel_data(156u); /* KeTickCount is a live millisecond counter. */
            if (a < tick + 4u && tick < a + n) {
                u32 now = (u32)xbp_now_ms();
                memcpy(xbp_mem + (tick - XBP_KSEG), &now, sizeof now);
            }
        }
#endif
        return p;
    }
    if (a - MMIO_BASE < MMIO_SIZE && n <= MMIO_SIZE - (a - MMIO_BASE)) {
        u32 pg = (a - MMIO_BASE) >> 12;
        if (wr) s_mmio_wr++, s_page_wr[pg]++;
        else s_mmio_rd++, s_page_rd[pg]++;
        return s_mmio + (a - MMIO_BASE);
    }
    if (!wr && a >= 0xFF000000u && n <= 0u - a) {
        s_rom_rd++;
        memset(s_rom, 0, sizeof s_rom);
        return s_rom;
    }
    if (a < 0x10000u) xbp_stop("fault", wr ? "a write to the null page" : "a read from the null page", a);
    xbp_stop("fault", wr ? "a write outside guest memory" : "a read outside guest memory", a);
}

#define FAST(a, n) ((a) - 0x10000u <= XBP_RAM_SIZE - 0x10000u - (n))

u32 rd8(u32 a) { return FAST(a, 1u) ? xbp_mem[a] : *slow(a, 1, 0); }

u32 rd16(u32 a)
{
    u16 v;
    memcpy(&v, FAST(a, 2u) ? xbp_mem + a : slow(a, 2, 0), 2);
    return v;
}

u32 rd32(u32 a)
{
    u32 v;
    memcpy(&v, FAST(a, 4u) ? xbp_mem + a : slow(a, 4, 0), 4);
    return v;
}

void wr8(u32 a, u32 v)
{
    u8 b = (u8)v;
    *(FAST(a, 1u) ? xbp_mem + a : slow(a, 1, 1)) = b;
}

void wr16(u32 a, u32 v)
{
    u16 h = (u16)v;
    memcpy(FAST(a, 2u) ? xbp_mem + a : slow(a, 2, 1), &h, 2);
}

void wr32(u32 a, u32 v) { memcpy(FAST(a, 4u) ? xbp_mem + a : slow(a, 4, 1), &v, 4); }

void xbp_mem_report(void)
{
    char line[600];
    int n;
    u32 used[6] = {0};
    port_log("hw reads %llu, writes %llu (device registers); flash reads %llu\n", (unsigned long long)s_mmio_rd,
             (unsigned long long)s_mmio_wr, (unsigned long long)s_rom_rd);
    n = sprintf_s(line, sizeof line, "hw pages most used:");
    for (u32 k = 0; k < 6u; k++) {
        u32 best = 0, at = 0;
        for (u32 i = 0; i < MMIO_PAGES; i++) {
            u32 h = s_page_rd[i] + s_page_wr[i], seen = 0;
            for (u32 j = 0; j < k; j++) seen |= used[j] == i + 1u;
            if (!seen && h > best) best = h, at = i + 1u;
        }
        if (!best) break;
        used[k] = at;
        n += sprintf_s(line + n, sizeof line - n, " %08x (r %u w %u)", MMIO_BASE + ((at - 1u) << 12), s_page_rd[at - 1u],
                       s_page_wr[at - 1u]);
    }
    port_log("%s\n", line);
}
