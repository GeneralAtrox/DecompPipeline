/* The kernel's memory exports over the kit's one physical allocator: 4 KB pages of the 64 MB, the image and the kit's
 * kernel block held from the start. Virtual allocations (NtAllocateVirtualMemory) are the same pages at their physical
 * address (the title's view), handed out from the bottom on 64 KB boundaries; contiguous, system and pool memory comes
 * from the top at its kernel address (0x80000000 | physical). Pages are zeroed when handed out.
 *
 * Nearest existing: none in the kits (the Xbox 360 kit's xb_mem.c maps a 32-bit guest space with host pages); the
 * console's own allocator is unknown to the title beyond these calls, so a plain page map answers them. */
#include <string.h>
#include "xbp.h"
#include "base.h"

#define PAGES (XBP_RAM_SIZE >> 12)
#define NONE 0xFFFFFFFFu
static u8 s_used[PAGES];
static u16 s_owner[PAGES]; /* the first page of the allocation holding each used page */
static u32 s_len[PAGES];   /* at an allocation's first page: its pages */
static u32 s_protect[PAGES]; /* explicit guest protection, zero for the default PAGE_READWRITE */
enum { KM_OTHER, KM_VIRTUAL, KM_POOL, KM_STACK, KM_RESERVED, KM_KINDS };
static u8 s_kind[PAGES];   /* at an allocation's first page */
static u32 s_peak, s_now, s_fails;
static u32 s_cache_pages = 16u;

void xbp_kmem_reserve(u32 lo, u32 hi)
{
    for (u32 p = lo >> 12; p < (hi + 0xFFFu) >> 12 && p < PAGES; p++) s_used[p] = 1, s_owner[p] = (u16)(lo >> 12);
    if ((lo >> 12) < PAGES) {
        s_len[lo >> 12] = ((hi + 0xFFFu) >> 12) - (lo >> 12);
        s_kind[lo >> 12] = KM_RESERVED;
    }
}

static int run_free(u32 p, u32 n)
{
    for (u32 i = 0; i < n; i++)
        if (p + i >= PAGES || s_used[p + i]) return 0;
    return 1;
}

static void take(u32 p, u32 n)
{
    for (u32 i = 0; i < n; i++) s_used[p + i] = 1, s_owner[p + i] = (u16)p, s_protect[p + i] = 0;
    s_len[p] = n;
    memset(xbp_mem + ((size_t)p << 12), 0, (size_t)n << 12);
    s_now += n;
    if (s_now > s_peak) s_peak = s_now;
}

u32 xbp_alloc(u32 size, u32 align, u32 lo, u32 hi, int top)
{
    u32 n = (size + 0xFFFu) >> 12, a = align > 0x1000u ? align >> 12 : 1u, plo = (lo + 0xFFFu) >> 12, phi = hi >> 12;
    if (!n) n = 1;
    if (phi > PAGES) phi = PAGES;
    if (phi < n || plo > phi - n) return NONE;
    if (top) {
        for (u32 p = (phi - n) / a * a + 1u; p-- > plo;)
            if (p % a == 0 && run_free(p, n)) return take(p, n), p << 12;
    } else {
        for (u32 p = (plo + a - 1u) / a * a; p + n <= phi; p += a)
            if (run_free(p, n)) return take(p, n), p << 12;
    }
    s_fails++;
    return NONE;
}

static u32 release(u32 addr)
{
    u32 p = (addr & XBP_RAM_MASK) >> 12, n;
    if ((addr & 0xFFFu) || p >= PAGES || !s_used[p] || s_owner[p] != p || s_kind[p] == KM_RESERVED) return 0;
    n = s_len[p];
    for (u32 i = 0; i < n; i++) s_used[p + i] = 0;
    s_len[p] = 0;
    s_kind[p] = KM_OTHER;
    s_now -= n;
    return n;
}

void xbp_free(u32 addr) { release(addr); }

u32 xbp_alloc_stack(u32 size)
{
    u32 p = xbp_alloc(size, 0x1000u, 0x10000u, XBP_KRES, 1);
    if (p != NONE) s_kind[p >> 12] = KM_STACK;
    return p;
}

static u32 k_nt_alloc(XbCpu *c)
{
    u32 pb = KARG(0), ps = KARG(2), type = KARG(3), base = rd32(pb), size = rd32(ps), p, n;
    if (base) {
        p = (base & ~0xFFFu) >> 12, n = ((base & 0xFFFu) + size + 0xFFFu) >> 12;
        if (p + n > PAGES || p < 16u) return 0xC0000018u;
        if (!run_free(p, n)) { /* a commit inside what was reserved */
            for (u32 i = 0; i < n; i++)
                if (!s_used[p + i]) return 0xC0000018u; /* STATUS_CONFLICTING_ADDRESSES */
        } else {
            take(p, n);
            s_kind[p] = KM_VIRTUAL;
        }
        wr32(pb, p << 12), wr32(ps, n << 12);
        return 0;
    }
    p = xbp_alloc(size, 0x10000u, 0x10000u, XBP_KRES, (type & 0x100000u) != 0);
    if (p == NONE) return 0xC0000017u; /* STATUS_NO_MEMORY */
    s_kind[p >> 12] = KM_VIRTUAL;
    wr32(pb, p), wr32(ps, (size + 0xFFFu) & ~0xFFFu);
    return 0;
}

static u32 k_nt_free(XbCpu *c)
{
    u32 pb = KARG(0), ps = KARG(1);
    if (KARG(2) & 0x8000u) { /* MEM_RELEASE */
        u32 n = release(rd32(pb));
        if (!n) return 0xC000009Fu; /* STATUS_FREE_VM_NOT_AT_BASE */
        wr32(ps, n << 12);
    }
    return 0;
}

static u32 page_protect(u32 p) { return s_protect[p] ? s_protect[p] : 4u; }

static u32 k_nt_protect(XbCpu *c)
{
    u32 pb = KARG(0), ps = KARG(1), protect = KARG(2), old = KARG(3);
    u32 base, size, first, end, mode = protect & 0xFFu;
    if (!xbp_ram(pb, 4) || !xbp_ram(ps, 4) || !xbp_ram(old, 4)) return 0xC0000005u;
    base = rd32(pb), size = rd32(ps);
    if (!size || base >= XBP_KRES || size > XBP_KRES - base) return 0xC000000Du;
    if (!mode || (mode & (mode - 1u)) || (protect & ~0x7FFu)) return 0xC0000045u;
    first = base >> 12, end = (base + size + 0xFFFu) >> 12;
    for (u32 p = first; p < end; p++)
        if (!s_used[p] || s_owner[p] != s_owner[first]) return 0xC0000018u;
    wr32(old, page_protect(first));
    /* Track guest page attributes without changing the host protection of the translated memory buffer. */
    for (u32 p = first; p < end; p++) s_protect[p] = protect;
    wr32(pb, first << 12), wr32(ps, (end - first) << 12);
    return 0;
}

static u32 k_nt_query(XbCpu *c)
{
    u32 a = KARG(0) & XBP_RAM_MASK, mbi = KARG(1), p = a >> 12, start, n;
    if (p >= PAGES) return 0xC000000Du;
    if (s_used[p]) {
        u32 protect = page_protect(p);
        start = s_owner[p];
        for (n = 1; p + n < start + s_len[start] && page_protect(p + n) == protect; n++) {}
        wr32(mbi, p << 12), wr32(mbi + 4u, start << 12), wr32(mbi + 8u, 4), wr32(mbi + 12u, n << 12);
        wr32(mbi + 16u, 0x1000u), wr32(mbi + 20u, protect), wr32(mbi + 24u, 0x20000u);
    } else {
        for (n = 0; p + n < PAGES && !s_used[p + n]; n++) {}
        wr32(mbi, p << 12), wr32(mbi + 4u, 0), wr32(mbi + 8u, 0), wr32(mbi + 12u, n << 12);
        wr32(mbi + 16u, 0x10000u), wr32(mbi + 20u, 1), wr32(mbi + 24u, 0);
    }
    return 0;
}

static u32 kseg(u32 p) { return p == NONE ? 0 : XBP_KSEG | p; }

static u32 k_contig(XbCpu *c) { return kseg(xbp_alloc(KARG(0), 0x1000u, 0, XBP_KRES, 1)); }

static u32 k_contig_ex(XbCpu *c)
{
    u32 hi = KARG(2) >= XBP_KRES ? XBP_KRES : KARG(2) + 1u;
    return kseg(xbp_alloc(KARG(0), KARG(3), KARG(1), hi, 1));
}

static u32 k_free_one(XbCpu *c) { release(KARG(0)); return 0; }
static u32 k_free_system(XbCpu *c) { return release(KARG(0)); }
static u32 k_pool(XbCpu *c)
{
    u32 p = xbp_alloc(KARG(0), 0x1000u, 0, XBP_KRES, 1);
    if (p != NONE) s_kind[p >> 12] = KM_POOL;
    return kseg(p);
}

static u32 k_statistics(XbCpu *c)
{
    u32 out = KARG(0), committed[KM_KINDS] = {0};
    u32 available = 0, values[9];
    if (!xbp_ram(out, sizeof values) || rd32(out) != sizeof values) return 0xC000000Du; /* STATUS_INVALID_PARAMETER */
    for (u32 p = 0; p < PAGES; p++) {
        available += !s_used[p];
        committed[s_kind[p]] += s_len[p];
    }
    values[0] = sizeof values;
    values[1] = PAGES;
    values[2] = available;
    values[3] = values[4] = committed[KM_VIRTUAL] << 12; /* reservations are backed by the same physical allocation */
    values[5] = 0; /* no guest file cache */
    values[6] = committed[KM_POOL];
    values[7] = committed[KM_STACK] + (XBP_STACK_SIZE >> 12);
    values[8] = s_len[0] - (xbp_image_base >> 12);
    for (u32 i = 1; i < sizeof values / sizeof values[0]; i++) wr32(out + 4u * i, values[i]);
    return 0;
}

/* XDVDFS reads use the host file cache. Keep the Xbox cache size setting in pages. */
static u32 k_cache_size(XbCpu *c) { (void)c; return s_cache_pages; }

static u32 k_cache_resize(XbCpu *c)
{
    u32 pages = KARG(0);
    if (pages > 2048u) return 0xC000000Du;
    s_cache_pages = pages;
    return 0;
}

static u32 k_alloc_size(XbCpu *c)
{
    u32 p = (KARG(0) & XBP_RAM_MASK) >> 12;
    return p < PAGES && s_used[p] ? (s_len[s_owner[p]] << 12) : 0;
}

static u32 k_phys(XbCpu *c) { return KARG(0) & XBP_RAM_MASK; }
static u32 k_rw(XbCpu *c) { (void)c; return 4; } /* PAGE_READWRITE */
static u32 k_none(XbCpu *c) { (void)c; return 0; }

static u32 k_gpu_instance(XbCpu *c)
{
    u32 p = xbp_alloc(KARG(0), 0x1000u, 0, XBP_KRES, 1);
    if (KARG(1)) wr32(KARG(1), 0);
    return p == NONE ? 0 : (XBP_KSEG | p) + KARG(0);
}

/* MmMapIoSpace(PhysicalAddress, NumberOfBytes, Protect): device registers are seen where they are (xbp_mem.c) */
static u32 k_map_io(XbCpu *c) { return KARG(0); }

void xbp_kmem_register(void)
{
    static const struct { u16 o; XbpK h; } k[] = {
        {14, k_pool}, {15, k_pool}, {17, k_free_one}, {23, k_alloc_size}, {35, k_cache_size}, {37, k_cache_resize},
        {165, k_contig}, {166, k_contig_ex},
        {167, k_contig}, {168, k_gpu_instance}, {171, k_free_one}, {172, k_free_system}, {173, k_phys}, {175, k_none},
        {176, k_none}, {177, k_map_io}, {178, k_none}, {179, k_rw}, {180, k_alloc_size}, {181, k_statistics},
        {182, k_none}, {184, k_nt_alloc},
        {199, k_nt_free}, {204, k_nt_protect}, {217, k_nt_query}};
    for (u32 i = 0; i < sizeof k / sizeof k[0]; i++) xbp_k_set(k[i].o, k[i].h);
}

void xbp_kmem_report(void)
{
    port_log("memory: %u KB in use, peak %u KB, %u allocations refused\n", s_now * 4u, s_peak * 4u, s_fails);
}
