/* Video memory as guest code reaches it with the CPU: a game's own library that copies textures or a picture there
 * itself (Kamui 2 run as translated C: Dynamite Cop's texture loads store through the 64-bit path).
 *
 * The 64-bit path (physical 0x04000000..0x047fffff, P2 0xa4000000 and P1 0x84000000) is the renderer's texture memory
 * itself: one section, seen by the kit (pvr_vram, pvr_vram_use) and at those two addresses, so a guest store lands where
 * the renderer reads and a guest load reads what the kit uploaded. The 32-bit path (0x05000000..0x057fffff, both forms)
 * is the same memory in the other order: the console interleaves its two 4 MB banks by 32-bit word, so a 32-bit offset
 * o is the 64-bit offset (o & 0x3ffffc) * 2 + (o & 0x400000 ? 4 : 0) + (o & 3). It is a section of its own here; what
 * guest code changes there is merged into texture memory, word by word (only words that changed since the last merge,
 * so it never puts back bytes the kit wrote in the meantime). Kit writes do not show in the 32-bit view (a game reading
 * texture memory back that way sees its own stores only).
 *
 * The renderer's cache of decoded textures must hear of a write. Per store would cost every store; instead the guest
 * views are read-only until written: the first store to a page faults once (dispatch.c asks guest_vram_fault), the page
 * opens, and it is noted. At the start of each render (port_vram_sync) the noted pages are reported to the texture cache
 * (port_texture_written: pvr_vram_written and the pack), merged (32-bit) and closed again. A game that never stores
 * there pays nothing; one that does pays one fault per page per frame it writes. The mirrors at 0x06000000/0x07000000
 * are not mapped. A store made during an in-between frame (frame_extra.c) is not undone after it. */
#include <string.h>
#include <windows.h>
#include "port.h"
#include "platform.h"

#define VRAM_SIZE 0x00800000u
#define VPAGE 0x1000u
#define VPAGES (VRAM_SIZE / VPAGE)
#define BANK_BIT 0x00400000u
#define TEX_WINDOW 0x04000000u /* port_texture_written's address form */

enum { V64_P2, V64_P1, V32_P2, V32_P1, VIEWS };
static const u32 k_view[VIEWS] = {0xa4000000u, 0x84000000u, 0xa5000000u, 0x85000000u};
static int g_mapped[VIEWS];
static volatile LONG g_open[VIEWS][VPAGES / 32u]; /* pages written since the last sync (made writable) */
static volatile LONG g_any;
static u32 *g_shadow; /* the 32-bit path as last merged */
static u8 *g_vram; /* the kit's view of the 64-bit section (texture memory) */
static struct {
    u64 faults, syncs, pages64, pages32, words32, sync_ticks;
    u32 lo, hi; /* texture memory's changed range (64-bit offsets) */
} g_st = {.lo = VRAM_SIZE};

static void map_views(HANDLE sec, u32 first, const char *what)
{
    DWORD old;
    for (u32 i = first; i < first + 2u; i++) {
        void *at = (void *)(uintptr_t)k_view[i];
        if (!sec || MapViewOfFileEx(sec, FILE_MAP_ALL_ACCESS, 0, 0, VRAM_SIZE, at) != at) {
            port_log("video memory (%s path): view at %08x left out (%lu)\n", what, k_view[i], GetLastError());
            continue;
        }
        g_mapped[i] = VirtualProtect(at, VRAM_SIZE, PAGE_READONLY, &old) != 0;
    }
}

void guest_vram_init(void)
{
    HANDLE s64 = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, VRAM_SIZE, NULL);
    HANDLE s32 = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, VRAM_SIZE, NULL);
    g_vram = s64 ? (u8 *)MapViewOfFile(s64, FILE_MAP_ALL_ACCESS, 0, 0, VRAM_SIZE) : NULL;
    if (!g_vram) {
        port_log("video memory: no section for texture memory (%lu); guest stores there are left out\n", GetLastError());
        return;
    }
    pvr_vram_use(g_vram);
    map_views(s64, V64_P2, "64-bit");
    map_views(s32, V32_P2, "32-bit");
    g_shadow = (u32 *)VirtualAlloc(NULL, VRAM_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (!g_shadow) g_mapped[V32_P2] = g_mapped[V32_P1] = 0;
}

/* dispatch.c's exception handler: a store into a closed page of a guest view opens it; 1 if it was one. */
int guest_vram_fault(struct _EXCEPTION_POINTERS *ep)
{
    const EXCEPTION_RECORD *er = ep->ExceptionRecord;
    DWORD old;
    if (er->ExceptionCode != EXCEPTION_ACCESS_VIOLATION || er->NumberParameters < 2 || er->ExceptionInformation[0] != 1)
        return 0;
    u32 a = (u32)er->ExceptionInformation[1];
    for (u32 v = 0; v < VIEWS; v++) {
        u32 off = a - k_view[v];
        if (!g_mapped[v] || off >= VRAM_SIZE) continue;
        u32 p = off / VPAGE;
        if (!VirtualProtect((void *)(uintptr_t)(k_view[v] + p * VPAGE), VPAGE, PAGE_READWRITE, &old)) return 0;
        InterlockedOr(&g_open[v][p / 32u], (LONG)(1u << (p % 32u)));
        InterlockedExchange(&g_any, 1);
        g_st.faults++;
        return 1;
    }
    return 0;
}

/* A 32-bit page's changed words into texture memory; the 64-bit pages they fall in are set in dirty. */
static void merge32(u32 p, u32 *dirty)
{
    const u32 *view = (const u32 *)(uintptr_t)(k_view[V32_P2] + p * VPAGE);
    u32 *shadow = g_shadow + p * (VPAGE / 4u), base = p * VPAGE, n = 0;
    if (!g_mapped[V32_P2]) view = (const u32 *)(uintptr_t)(k_view[V32_P1] + p * VPAGE);
    for (u32 i = 0; i < VPAGE / 4u; i++) {
        u32 w = view[i];
        if (w == shadow[i]) continue;
        u32 o = base + i * 4u, at = (o & (BANK_BIT - 4u)) * 2u + (o & BANK_BIT ? 4u : 0u);
        shadow[i] = w;
        memcpy(g_vram + at, &w, 4u);
        dirty[at / VPAGE / 32u] |= 1u << (at / VPAGE % 32u);
        n++;
    }
    g_st.words32 += n;
}

static void reclose(u32 v, u32 p, u32 n)
{
    DWORD old;
    VirtualProtect((void *)(uintptr_t)(k_view[v] + p * VPAGE), n * VPAGE, PAGE_READONLY, &old);
}

/* Before a render: the pages guest code wrote since the last one reach the texture cache; their views close again. */
void port_vram_sync(void)
{
    u32 dirty[VPAGES / 32u];
    LARGE_INTEGER t0, t1;
    if (!g_any) return;
    QueryPerformanceCounter(&t0);
    InterlockedExchange(&g_any, 0);
    memset(dirty, 0, sizeof dirty);
    g_st.syncs++;
    for (u32 v = 0; v < VIEWS; v++)
        for (u32 w = 0; w < VPAGES / 32u; w++) {
            u32 bits = (u32)InterlockedExchange(&g_open[v][w], 0);
            while (bits) {
                u32 b = 0, run = 0;
                while (!(bits >> b & 1u)) b++;
                while (b + run < 32u && bits >> (b + run) & 1u) run++;
                bits &= run == 32u ? 0u : ~(((1u << run) - 1u) << b);
                for (u32 p = w * 32u + b; p < w * 32u + b + run; p++)
                    if (v >= V32_P2) {
                        merge32(p, dirty);
                        g_st.pages32++;
                    } else {
                        dirty[p / 32u] |= 1u << (p % 32u);
                        g_st.pages64++;
                    }
                reclose(v, w * 32u + b, run);
            }
        }
    for (u32 p = 0; p < VPAGES;) { /* runs of changed texture memory to the cache */
        if (!(dirty[p / 32u] & 1u << (p % 32u))) {
            p++;
            continue;
        }
        u32 q = p;
        while (q < VPAGES && dirty[q / 32u] & 1u << (q % 32u)) q++;
        port_texture_written(TEX_WINDOW + p * VPAGE, (q - p) * VPAGE);
        if (p * VPAGE < g_st.lo) g_st.lo = p * VPAGE;
        if (q * VPAGE > g_st.hi) g_st.hi = q * VPAGE;
        p = q;
    }
    QueryPerformanceCounter(&t1);
    g_st.sync_ticks += (u64)(t1.QuadPart - t0.QuadPart);
}

/* At exit: what guest code stored in video memory. */
void guest_vram_report(void)
{
    LARGE_INTEGER f;
    volatile u32 *r = guest_hw_regs();
    if (!g_st.faults) return;
    QueryPerformanceFrequency(&f);
    port_log("video memory: guest stores opened %llu page(s); %llu render(s) took them: %llu page(s) of the 64-bit path, "
             "%llu of the 32-bit path (%llu word(s) merged) reached texture memory (%06x..%06x); %.2f ms in those "
             "renders' syncs\n", g_st.faults, g_st.syncs, g_st.pages64, g_st.pages32, g_st.words32, g_st.lo, g_st.hi,
             (double)g_st.sync_ticks * 1000.0 / (double)f.QuadPart);
    if (r) /* the display's registers as guest code left them: what the console would show */
        port_log("video memory: display FB_R_CTRL %08x FB_R_SOF1 %08x FB_R_SOF2 %08x FB_R_SIZE %08x, render target "
                 "FB_W_CTRL %08x FB_W_SOF1 %08x\n", r[0x8044u / 4u], r[0x8050u / 4u], r[0x8054u / 4u], r[0x805cu / 4u],
                 r[0x8048u / 4u], r[0x8060u / 4u]);
}
