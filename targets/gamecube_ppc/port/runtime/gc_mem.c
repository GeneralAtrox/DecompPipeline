/* Guest memory for the port form: tc_rt.h's rd and wr over MEM1 (cached 0x80000000, uncached 0xc0000000, physical), the
 * locked cache at 0xe0000000 and Flipper's registers at 0xcc000000 (gc_hw.c). Anything else stops the run with a fault.
 * The judge-only calls (the exit frame, a save helper's entry registers) do nothing here.
 *
 * Nearest existing: targets/gamecube_ppc/runtime/tc_rt.c (the judge's memory: MEM1 only, hardware reads fault, every
 * store logged); this one answers the hardware and keeps no log. */
#include <windows.h>
#include <intrin.h>
#include <stdlib.h>
#include <string.h>
#include "gc.h"
#include "base.h"

u8 *gc_mem1, *gc_aram;
static u8 s_lc[GC_LC_SIZE];
static volatile LONG64 s_mmio_reads, s_mmio_writes;
static u32 s_watch = 1u, s_watch_hits, s_watch_from; /* GC_WATCH=ADDR (hex): each store to that word is logged with the call
                                                      * stack (GC_WATCH_FROM=FRAME: from that frame) */

static void watch(u32 a, u32 v)
{
    if (gc_frame_number() >= s_watch_from && s_watch_hits++ < 64) {
        port_log("watch: %08x <- %08x (gc_sp %08x)\n", a, v, gc_sp);
        gc_trace_dump();
    }
}
#define WATCH(a, v) if (((a) & 0x3FFFFFFCu) == s_watch) watch(a, v) /* any mirror: cached, uncached, physical */
/* A store into MEM1 under a kept EFB copy: the game's own bytes there, which the copy's write-back must keep */
static __forceinline void EFB_DIRTY(const u8 *p, u32 n)
{
    uintptr_t o = (uintptr_t)p - (uintptr_t)gc_mem1;
    if (o < GC_MEM1_SIZE && gc_efb_pages[o >> 12]) gx_tex_efb_dirty((u32)o, n);
}

/* A device's write straight into memory (DVD, ARAM, AX, EXI, the FIFO, an EFB copy) that covers the watched word */
void gc_mem_dma(u32 a, u32 n, const char *who)
{
    u8 *d = gc_ram(a, n);
    u32 o = a & 0x3FFFFFFFu;
    if (d) EFB_DIRTY(d, n);
    if (s_watch != 1u && s_watch - o < n && gc_frame_number() >= s_watch_from && s_watch_hits++ < 64) {
        u8 *p = gc_ram(s_watch, 4);
        port_log("watch: %s %08x+%x -> %08x now %08x (frame %u)\n", who, a, n, s_watch, p ? _byteswap_ulong(*(u32 *)p) : 0u, gc_frame_number());
        gc_trace_dump();
    }
}

int gc_mem_init(void)
{
    gc_mem1 = (u8 *)VirtualAlloc(NULL, GC_MEM1_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    gc_aram = (u8 *)VirtualAlloc(NULL, GC_ARAM_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    {
        const char *w = getenv("GC_WATCH");
        if (w) s_watch = (u32)strtoul(w, NULL, 16) & 0x3FFFFFFCu;
        char from[16];
        if (GetEnvironmentVariableA("GC_WATCH_FROM", from, sizeof from)) s_watch_from = (u32)atoi(from);
    }
    return gc_mem1 && gc_aram;
}

u8 *gc_ram(u32 a, u32 n)
{
    if (a - 0x81800000u < 0x00800000u && gc_rel_section_count) a = gc_rel_addr(a);
    /* 0x80.. cached, 0xc0.. uncached, 0x00.. physical (what the DMA registers hold): the same bytes */
    u32 o = a >= 0xC0000000u ? a - 0xC0000000u : a >= 0x80000000u ? a - 0x80000000u : a;
    if (o < GC_MEM1_SIZE && n <= GC_MEM1_SIZE - o) return gc_mem1 + o;
    return NULL;
}

static u8 *at(u32 a, u32 n)
{
    u32 o = a - 0x80000000u;
    if (o < GC_MEM1_SIZE && n <= GC_MEM1_SIZE - o) return gc_mem1 + o;
    o = a - 0xC0000000u;
    if (o < GC_MEM1_SIZE && n <= GC_MEM1_SIZE - o) return gc_mem1 + o;
    o = a - 0xE0000000u;
    if (o < GC_LC_SIZE && n <= GC_LC_SIZE - o) return s_lc + o;
    if (a - 0x81800000u < 0x00800000u && gc_rel_section_count) return gc_ram(a, n);
    return NULL;
}

static int mmio(u32 a) { return a - 0xCC000000u < 0x10000u; }

static LONG64 s_efb_peeks, s_efb_pokes, s_low_reads;
static u32 s_low_first;

static u32 io_read(u32 a, int size)
{
    if (a - 0xC8000000u < 0x01000000u) { /* GXPeekARGB / GXPeekZ */
        InterlockedIncrement64(&s_efb_peeks);
        return gc_gx_efb_peek(a);
    }
    if (a < GC_MEM1_SIZE - 4u) { /* MEM1 by its physical address, as Dolphin reads it without the MMU: a game that
                                  * reads through a stale or null pointer (an argument slot its caller never wrote)
                                  * reads low memory instead of stopping; counted, and the first logged */
        const u8 *m = gc_mem1 + a;
        if (InterlockedIncrement64(&s_low_reads) == 1) s_low_first = a;
        return size == 1 ? m[0] : size == 2 ? (u32)m[0] << 8 | m[1] : (u32)m[0] << 24 | (u32)m[1] << 16 | (u32)m[2] << 8 | m[3];
    }
    if (!mmio(a)) gc_stop("fault", "read outside guest memory", a);
    InterlockedIncrement64(&s_mmio_reads);
    return gc_mmio_read(a & 0xFFFFu, size);
}

static void io_write(u32 a, u32 v, int size)
{
    if (a - 0xC8000000u < 0x01000000u) { /* GXPokeARGB / GXPokeZ: not drawn yet, counted */
        InterlockedIncrement64(&s_efb_pokes);
        return;
    }
    if (!mmio(a)) gc_stop("fault", "write outside guest memory", a);
    InterlockedIncrement64(&s_mmio_writes);
    gc_mmio_write(a & 0xFFFFu, v, size);
}

u8 rd8(u32 a)
{
    u8 *p = at(a, 1);
    return p ? *p : (u8)io_read(a, 1);
}

u16 rd16(u32 a)
{
    u8 *p = at(a, 2);
    return p ? _byteswap_ushort(*(u16 *)p) : (u16)io_read(a, 2);
}

u32 rd32(u32 a)
{
    u8 *p = at(a, 4);
    return p ? _byteswap_ulong(*(u32 *)p) : io_read(a, 4);
}

u64 rd64(u32 a)
{
    u8 *p = at(a, 8);
    if (p) return _byteswap_uint64(*(u64 *)p);
    return ((u64)io_read(a, 4) << 32) | io_read(a + 4u, 4);
}

f32 rdf32(u32 a)
{
    union { u32 w; f32 f; } v;
    v.w = rd32(a);
    return v.f;
}

f64 rdf64(u32 a)
{
    union { u64 w; f64 f; } v;
    v.w = rd64(a);
    return v.f;
}

void wr8(u32 a, u8 v)
{
    WATCH(a, v);
    u8 *p = at(a, 1);
    if (p) *p = v, EFB_DIRTY(p, 1);
    else io_write(a, v, 1);
}

void wr16(u32 a, u16 v)
{
    WATCH(a, v);
    u8 *p = at(a, 2);
    if (p) *(u16 *)p = _byteswap_ushort(v), EFB_DIRTY(p, 2);
    else io_write(a, v, 2);
}

void wr32(u32 a, u32 v)
{
    WATCH(a, v);
    u8 *p = at(a, 4);
    if (p) *(u32 *)p = _byteswap_ulong(v), EFB_DIRTY(p, 4);
    else io_write(a, v, 4);
}

void wr64(u32 a, u64 v)
{
    WATCH(a, (u32)(v >> 32));
    u8 *p = at(a, 8);
    if (p) {
        *(u64 *)p = _byteswap_uint64(v);
        EFB_DIRTY(p, 8);
        return;
    }
    io_write(a, (u32)(v >> 32), 4);
    io_write(a + 4u, (u32)v, 4);
}

void wrf32(u32 a, f32 value)
{
    union { u32 w; f32 f; } v;
    v.f = value;
    wr32(a, v.w);
}

void wrf32d(u32 a, f64 value) { wr32(a, ppc_single_bits(value)); }

void wrf64(u32 a, f64 value)
{
    union { u64 w; f64 f; } v;
    v.f = value;
    wr64(a, v.w);
}

void gc_put32(u32 a, u32 v) { wr32(a, v); }

/* The judge's exit frame and a save helper's entry registers: nothing to compare in a run */
void tc_xr(u32 k, u32 value) { (void)k, (void)value; }
void tc_xrf(u32 k, f64 value)
{
    if (k == 1u) gc_rf1 = value; /* f1 at exit beside an integer result (gc_port_form.port_form, kind 4) */
    else if (k == 2u) gc_rf2 = value; /* f2 at exit: a second float result (frames.exit_f2), read by tc_lastf2 */
}
void tc_xmsr(u32 value) { (void)value; }
u32 tc_inr(u32 k) { return k == 11u ? gc_sp : k == 12u ? gc_in_r12 : 0u; }
f64 tc_inf(u32 k) { (void)k; return 0.0; }

void gc_mem_report(void)
{
    port_log("hw accesses: %lld register reads, %lld register writes; EFB %lld peeks, %lld pokes (dropped); %lld reads by a "
             "physical address (first %08x)\n", (long long)s_mmio_reads, (long long)s_mmio_writes, (long long)s_efb_peeks,
             (long long)s_efb_pokes, (long long)s_low_reads, s_low_first);
}
