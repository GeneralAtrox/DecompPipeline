/* Guest RAM: one 16 MB shared section mapped at 0x8c000000 (P1) and again at its mirrors, 0x0c000000 (P0, MMU off),
 * 0xac000000 (P2, uncached; Kamui keeps the vertex buffer's address in this form) and the four views of the
 * store-queue window at 0xe0000000 (port.h GUEST_SQ_BASE), so a guest pointer is a host pointer (this is a 32-bit,
 * large-address-aware process). The views are read/write but not executable: a call to a
 * guest code address faults and dispatch.c sends it to the host function. The boot image's code pages in P1 are
 * the exception once dispatch.c has put its jump thunks there. The P4 control registers at 0xff000000 (port.h
 * GUEST_P4_CCN) are one more read/write block of their own. The console's area 3 repeats the 16 MB four times (phys
 * 0x0c..0x0f), so a pointer a game derives with an other-copy bit (a game's 0x8e070d3e, a hook stored in the 0x0e copy)
 * is mapped too, in P0, P1 and P2 form, and so is each copy's P0 and P3 alias with other top three bits (the MMU is off:
 * 0x2c.., 0x4c.., 0x6c.., 0xcc..): best effort, a view that cannot be mapped is logged and left out. */
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include "port.h"
#include "port_dispatch.h"
#include "aica_arm.h"

static const u32 g_mirrors[] = {GUEST_MIRROR_BASE, GUEST_UNCACHED_BASE, GUEST_SQ_BASE,
                                 GUEST_SQ_BASE + GUEST_RAM_SIZE, GUEST_SQ_BASE + 2u * GUEST_RAM_SIZE,
                                 GUEST_SQ_BASE + 3u * GUEST_RAM_SIZE,
                                 /* area 3's other three copies: P1, P0, P2 (best effort, after the required six) */
                                 0x8d000000u, 0x8e000000u, 0x8f000000u, 0x0d000000u, 0x0e000000u, 0x0f000000u,
                                 0xad000000u, 0xae000000u, 0xaf000000u,
                                 /* P0 and P3 ignore the top three address bits while the MMU is off, so these are area 3
                                  * as well (best effort): PenPen's start-up reads a byte at 0x2d2d2d0a, RAM at 8c2d2d0a */
                                 0x2c000000u, 0x2d000000u, 0x2e000000u, 0x2f000000u, 0x4c000000u, 0x4d000000u,
                                 0x4e000000u, 0x4f000000u, 0x6c000000u, 0x6d000000u, 0x6e000000u, 0x6f000000u,
                                 0xcc000000u, 0xcd000000u, 0xce000000u, 0xcf000000u};
#define MIRROR_COUNT (sizeof g_mirrors / sizeof g_mirrors[0])
#define MIRROR_REQUIRED 6u
#define OC_ADDR_ARRAY 0xf4000000u /* SH-4 operand cache address array: 512 entries 0x20 apart, plus the A bit */
#define OC_ADDR_ARRAY_SIZE 0x10000u

static int map_view_as(HANDLE sec, u32 base, const char *what);
static void p4_blocks_init(void);
static void hw_regs_init(void);
static void hw_regs_report(void);
static void g2_windows_init(void);

/* RF workers use a guest-mapped pool with a no-access page below each stack, in all three guest views.
 * The scheduler's original stacks stay in main RAM. Reserve the pool before the graphics driver takes low addresses. */
#define RF_GUARD 0x1000u
#define RF_STACK_STRIDE (RF_GUARD + GUEST_RF_STACK_SIZE)
#define RF_POOL_SIZE (GUEST_RF_STACKS * RF_STACK_STRIDE)
static u32 g_rf_base;

static int rf_guard_stacks(u8 *view)
{
    DWORD old;
    for (u32 i = 0; i < GUEST_RF_STACKS; i++)
        if (!VirtualProtect(view + i * RF_STACK_STRIDE, RF_GUARD, PAGE_NOACCESS, &old)) return 0;
    return 1;
}

static int map_rf_pool(HANDLE sec, u32 base)
{
    const u32 views[] = {base & 0x1fffffffu, base, base | 0x20000000u};
    u32 i = 0;
    for (; i < sizeof views / sizeof views[0]; i++) {
        u8 *at = (u8 *)(uintptr_t)views[i];
        if (MapViewOfFileEx(sec, FILE_MAP_ALL_ACCESS, 0, 0, RF_POOL_SIZE, at) != at) break;
        if (!rf_guard_stacks(at)) {
            UnmapViewOfFile(at);
            break;
        }
    }
    if (i == sizeof views / sizeof views[0]) return 1;
    while (i) UnmapViewOfFile((void *)(uintptr_t)views[--i]);
    return 0;
}

static int rf_pool_init(void)
{
    /* Area 2 above extra RAM, then the gap below video RAM. Both keep their physical addresses under the guest's
     * 28-bit and 29-bit pointer masks. Each candidate must be free in P0, P1 and P2. */
    const u32 windows[][2] = {{0x89010000u, GUEST_RAM_BASE}, {0x83000000u, 0x84000000u}};
    HANDLE sec = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, RF_POOL_SIZE, NULL);
    if (!sec) return 0;
    for (u32 i = 0; i < sizeof windows / sizeof windows[0] && !g_rf_base; i++) {
        for (u32 at = windows[i][0]; at <= windows[i][1] - RF_POOL_SIZE; at += GUEST_RF_STACK_SIZE) {
            if (!map_rf_pool(sec, at)) continue;
            g_rf_base = at;
            port_log("RF: %u translated stacks of %u KB mapped at %08x and its mirrors\n",
                     GUEST_RF_STACKS, GUEST_RF_STACK_SIZE >> 10, at);
            break;
        }
    }
    CloseHandle(sec);
    return g_rf_base != 0;
}

static int has_rf_fibers(void)
{
    for (int c = 0; c < port_dispatch_nchunks; c++) {
        const PortDispatchChunk *chunk = &port_dispatch_chunks[c];
        for (int i = 0; i < *chunk->n; i++)
            if (!strcmp(chunk->rows[i].name, "guest_fiber_jump")) return 1;
    }
    return 0;
}

u32 guest_rf_stack_top(u32 slot)
{
    if (slot >= GUEST_RF_STACKS) return 0;
    if (!g_rf_base && !rf_pool_init()) return 0;
    u32 base = g_rf_base + slot * RF_STACK_STRIDE + RF_GUARD;
    memset((void *)(uintptr_t)base, 0, GUEST_RF_STACK_SIZE);
    return base + GUEST_RF_STACK_SIZE;
}

u32 guest_rf_stack_span(u32 addr)
{
    u32 off = addr - g_rf_base;
    if (!g_rf_base || off >= RF_POOL_SIZE) return 0;
    u32 in = off % RF_STACK_STRIDE;
    return in < RF_GUARD ? 0 : RF_STACK_STRIDE - in;
}

static int map_view(HANDLE sec, u32 base)
{
    return map_view_as(sec, base, "guest RAM");
}

static int map_view_as(HANDLE sec, u32 base, const char *what)
{
    void *at = (void *)(uintptr_t)base;
    DWORD old;
    /* P1 may hold executable pages later (dispatch.c's thunks): mapped so it can, then made read/write */
    DWORD access = base == GUEST_RAM_BASE ? FILE_MAP_ALL_ACCESS | FILE_MAP_EXECUTE : FILE_MAP_ALL_ACCESS;
    if (MapViewOfFileEx(sec, access, 0, 0, GUEST_RAM_SIZE, at) != at
        || (base == GUEST_RAM_BASE && !VirtualProtect(at, GUEST_RAM_SIZE, PAGE_READWRITE, &old))) {
        port_log("%s: cannot map at %08x (%lu)\n", what, base, GetLastError());
        return 0;
    }
    return 1;
}

/* Just past each view: reserved, so a run off the end faults instead of touching host memory. Done after every view
 * is mapped: a view that sits right after another (the area 3 copies) has no guard, the reservation would be its
 * own address. */
static void guard_view(u32 base)
{
    VirtualAlloc((void *)(uintptr_t)(base + GUEST_RAM_SIZE), 0x10000, MEM_RESERVE, PAGE_NOACCESS);
}

#if PORT_EXTRA_RAM
static const u32 g_extra[] = {GUEST_EXTRA_BASE, GUEST_EXTRA_MIRROR, GUEST_EXTRA_UNCACHED};
#define EXTRA_COUNT (sizeof g_extra / sizeof g_extra[0])

/* game.json move_tables "counts": each counted table's run-time entry count, read where its listed sites had the original
 * count compiled in (port/tools/move_tables.py); index = the table's place in the list. 0 keeps the original count. */
unsigned int g_move_count[32];

/* game.json extra_ram: a zeroed 16 MB section of its own in all three forms, required (a game that asks for it has moved
 * data there), mapped first so nothing else takes the low address 0x08000000 */
static int extra_ram_init(void)
{
    HANDLE sec = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, GUEST_RAM_SIZE, NULL);
    if (!sec) {
        port_log("extra RAM: CreateFileMapping failed (%lu)\n", GetLastError());
        return 0;
    }
    for (u32 i = 0; i < EXTRA_COUNT; i++) {
        if (!map_view_as(sec, g_extra[i], "extra RAM")) return 0;
        guard_view(g_extra[i]);
    }
    port_log("extra RAM: 16 MB at %08x, mirrors at %08x and %08x (game.json extra_ram)\n", g_extra[0], g_extra[1],
             g_extra[2]);
    return 1;
}
#endif

int guest_mem_init(void)
{
#if PORT_EXTRA_RAM
    if (!extra_ram_init()) return 0;
#endif
    HANDLE sec = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_EXECUTE_READWRITE, 0, GUEST_RAM_SIZE, NULL);
    if (!sec) {
        port_log("guest RAM: CreateFileMapping failed (%lu)\n", GetLastError());
        return 0;
    }
    if (!map_view(sec, GUEST_RAM_BASE)) return 0;
    for (u32 i = 0; i < MIRROR_REQUIRED; i++)
        if (!map_view(sec, g_mirrors[i])) return 0;
    /* the best-effort views: one the host already uses is left out, in words that are no error line (the boot stage's
     * gap report took "cannot map" for a run's first error and hid the real fault behind it) */
    for (u32 i = MIRROR_REQUIRED; i < MIRROR_COUNT; i++)
        if (MapViewOfFileEx(sec, FILE_MAP_ALL_ACCESS, 0, 0, GUEST_RAM_SIZE, (void *)(uintptr_t)g_mirrors[i])
            != (void *)(uintptr_t)g_mirrors[i])
            port_log("guest RAM: view at %08x left out (%lu)\n", g_mirrors[i], GetLastError());
    guard_view(GUEST_RAM_BASE);
    for (u32 i = 0; i < MIRROR_COUNT; i++)
        if (g_mirrors[i] < GUEST_SQ_BASE || g_mirrors[i] == GUEST_SQ_BASE + (GUEST_SQ_VIEWS - 1u) * GUEST_RAM_SIZE)
            guard_view(g_mirrors[i]);
    /* The operand cache's address array: a write there invalidates a cache line (a movie player clears it after each
     * decode), which means nothing on the host, so its entries are scratch memory. */
    if (!VirtualAlloc((void *)(uintptr_t)OC_ADDR_ARRAY, OC_ADDR_ARRAY_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE))
        port_log("guest RAM: cannot map the operand cache address array at %08x (%lu)\n", OC_ADDR_ARRAY,
                 GetLastError());
    port_log("guest RAM: 16 MB at %08x, mirrors at %08x and %08x, store-queue window %08x..%08x\n", GUEST_RAM_BASE,
             g_mirrors[0], g_mirrors[1], GUEST_SQ_BASE, GUEST_SQ_BASE + GUEST_SQ_VIEWS * GUEST_RAM_SIZE - 1u);
    void *p4 = (void *)(uintptr_t)GUEST_P4_CCN;
    if (VirtualAlloc(p4, 0x10000, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE) != p4) {
        port_log("P4 registers: cannot map %08x (%lu)\n", GUEST_P4_CCN, GetLastError());
        return 0;
    }
    /* QACR0/1 at area 3, so a send to RAM by a game that never sets them reaches RAM as on the console */
    *(volatile u32 *)(uintptr_t)GUEST_P4_QACR0 = QACR_AREA3;
    *(volatile u32 *)(uintptr_t)GUEST_P4_QACR1 = QACR_AREA3;
    p4_blocks_init();
    hw_regs_init();
    g2_windows_init();
    holly_g2_init();
    aica_trap_init();
    if (has_rf_fibers() && !rf_pool_init()) port_log("RF: translated stack pool unavailable at startup\n");
    return 1;
}

/* The SH-4's other on-chip modules in P4, 64 KB each, as plain read/write storage like CCN's: a system library the kit
 * cannot name (an init that sets the DMA controller, the interrupt priorities or a timer: Dynamite Cop's) runs as
 * translated C and stores here; the store lands and reads back instead of faulting. Nothing acts on a value, and a loop
 * waiting for one to change (a timer count) waits forever: the boot report then names it. guest_p4_report lists the
 * blocks written. Bring-up only (docs/RUNTIME_TARGET.md, emulated layers). */
static const struct { u32 at; const char *name; } g_p4[] = {
    {0xff200000u, "UBC"}, {0xff800000u, "BSC"}, {0xffa00000u, "DMAC"}, {0xffc00000u, "CPG"}, {0xffc80000u, "RTC"},
    {0xffd00000u, "INTC"}, {0xffd80000u, "TMU"}, {0xffe00000u, "SCI"}, {0xffe80000u, "SCIF"},
};
#define P4_BLOCK 0x10000u

static void p4_blocks_init(void)
{
    for (u32 i = 0; i < sizeof g_p4 / sizeof g_p4[0]; i++)
        if (VirtualAlloc((void *)(uintptr_t)g_p4[i].at, P4_BLOCK, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE)
            != (void *)(uintptr_t)g_p4[i].at)
            port_log("P4 registers: %s at %08x left out (%lu)\n", g_p4[i].name, g_p4[i].at, GetLastError());
}

static void p4_blocks_report(void)
{
    for (u32 i = 0; i < sizeof g_p4 / sizeof g_p4[0]; i++) {
        const u32 *w = (const u32 *)(uintptr_t)g_p4[i].at;
        MEMORY_BASIC_INFORMATION mi;
        u32 n = 0, first = 0;
        if (!VirtualQuery(w, &mi, sizeof mi) || mi.State != MEM_COMMIT) continue;
        for (u32 k = 0; k < P4_BLOCK / 4u; k++)
            if (w[k] && !n++) first = g_p4[i].at + k * 4u;
        if (n) port_log("P4 registers: %s, %u word(s) set by translated C (first %08x)\n", g_p4[i].name, n, first);
    }
}

/* The system bus, G1/G2 and PowerVR register block (physical 0x005f0000..0x005fffff) is shared storage, one
 * section seen in its P2 (uncached, the form library code keeps: a G2 DMA driver holds 0xa05f7800 in its context) and
 * P1 forms. G2 DMA writes act at once (holly_g2.c). Other hardware models use the kit view to check for requests.
 * SB_SBREV reads as a retail console's (sh4_rt.c k_hw). */
#define HW_REGS_PHYS 0x005f0000u
#define HW_REGS_SIZE 0x10000u
/* and its P0 form (MMU off: the physical address itself), best effort after P2 and P1: a library that keeps the bare
 * physical address (Giga Wing reads 005f9000, the palette) reaches the same storage */
static const u32 g_hw_regs[] = {0xa0000000u | HW_REGS_PHYS, 0x80000000u | HW_REGS_PHYS, HW_REGS_PHYS};
static u32 *g_hw_regs_at;
static volatile u32 *g_hw_regs_kit; /* a third view, the kit's own: never guarded (survey.c), so kit reads are not seen as the game's */

volatile u32 *guest_hw_regs(void) { return g_hw_regs_kit; }

static void hw_regs_init(void)
{
    HANDLE sec = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, HW_REGS_SIZE, NULL);
    for (u32 i = 0; sec && i < sizeof g_hw_regs / sizeof g_hw_regs[0]; i++) {
        void *at = (void *)(uintptr_t)g_hw_regs[i];
        host_unhold(g_hw_regs[i]);
        if (MapViewOfFileEx(sec, FILE_MAP_ALL_ACCESS, 0, 0, HW_REGS_SIZE, at) != at)
            port_log("hardware registers: view at %08x left out (%lu)%s\n", g_hw_regs[i], GetLastError(),
                     host_taken_by(g_hw_regs[i]));
        else if (!g_hw_regs_at)
            g_hw_regs_at = (u32 *)at;
    }
    if (g_hw_regs_at) {
        g_hw_regs_at[0x689cu / 4u] = 0x0000000bu; /* SB_SBREV */
        g_hw_regs_at[(PVR_CHIP_ID - HW_REGS_PHYS) / 4u] = PVR_CHIP_ID_VALUE;
        g_hw_regs_at[(PVR_CHIP_REVISION - HW_REGS_PHYS) / 4u] = PVR_CHIP_REVISION_VALUE;
    }
    if (sec) g_hw_regs_kit = (volatile u32 *)MapViewOfFile(sec, FILE_MAP_ALL_ACCESS, 0, 0, HW_REGS_SIZE);
    guest_vram_init(); /* guest_vram.c: video memory's two paths, texture memory for the renderer */
}

/* G2's modem/BBA and external device slots use separate, zero-filled read/write sections for startup probes
 * (Sonic Adventure 2 reads a0600004 and a1000400). Each section covers one host allocation granule and is
 * shared among its P2, P1 and P0 views. The external slot starts at 01000000 in area 0. */
#define G2_MODEM_PHYS 0x00600000u
static u8 *g_g2_modem_kit;

u8 *guest_g2_modem_ram(void) { return g_g2_modem_kit; }

static HANDLE g2_window_map(u32 phys, const char *name)
{
    const u32 views[] = {0xa0000000u | phys, 0x80000000u | phys, phys};
    HANDLE sec = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, GUEST_G2_WINDOW_SIZE, NULL);
    if (!sec) {
        port_log("%s: CreateFileMapping failed (%lu)\n", name, GetLastError());
        return NULL;
    }
    for (u32 i = 0; i < sizeof views / sizeof views[0]; i++) {
        u32 base = views[i];
        void *at = (void *)(uintptr_t)base;
        host_unhold(base);
        if (MapViewOfFileEx(sec, FILE_MAP_ALL_ACCESS, 0, 0, GUEST_G2_WINDOW_SIZE, at) != at)
            port_log("%s: view at %08x left out (%lu)%s\n", name, base, GetLastError(), host_taken_by(base));
    }
    return sec;
}

static void g2_windows_init(void)
{
    HANDLE modem = g2_window_map(G2_MODEM_PHYS, "G2 modem window");
    if (modem) {
        g_g2_modem_kit = (u8 *)MapViewOfFile(modem, FILE_MAP_ALL_ACCESS, 0, 0, GUEST_G2_WINDOW_SIZE);
        CloseHandle(modem);
    }
    HANDLE ext = g2_window_map(GUEST_G2_EXT_PHYS, "G2 external device window");
    if (ext) CloseHandle(ext); /* the views keep the section */
}

/* At exit: how many register words translated C left set, and the first few (a boot that stores there ran library
 * code the kit does not replace). */
static void hw_regs_report(void)
{
    u32 n = 0, shown = 0;
    char text[200] = "";
    if (!g_hw_regs_at) return;
    for (u32 i = 0; i < HW_REGS_SIZE / 4u; i++) {
        if (!g_hw_regs_at[i] || i == 0x689cu / 4u || i == (PVR_CHIP_ID - HW_REGS_PHYS) / 4u ||
            i == (PVR_CHIP_REVISION - HW_REGS_PHYS) / 4u) continue;
        n++;
        if (shown < 8) shown++, sprintf_s(text + strlen(text), sizeof text - strlen(text), " %08x", HW_REGS_PHYS + i * 4u);
    }
    if (n) port_log("hardware registers: %u word(s) set by translated C:%s%s\n", n, text, n > shown ? " ..." : "");
}

/* A store-queue send whose QACR names an area other than 3 (port/tools/tx_sqfast.py): area 4 goes to the TA's input
 * when the build has one (sdk/kamui_ta.c sets it), anything else is dropped, as the console's boot ROM and an unwired
 * area drop it; each area is logged once. a: the queue address; the 32 bytes the queue sent. */
static PortSqSink g_sq_ta;
/* game.json sq_queue_only: SQ0 and SQ1 as the hardware holds them (byte a & 63 of a store at a in the window), filled by every
 * translated store into the window (tx/tc_rt_inline.h); a send away from RAM (port/tools/tx_sqfast.py) takes its queue's 32. */
u8 port_sq_hw[64];
static u32 g_sq_away_seen;

void port_sq_set_ta(PortSqSink sink) { g_sq_ta = sink; }

void port_sq_away(u32 a, u32 qacr, const u32 *block)
{
    u32 area = (qacr >> 2) & 7u, phys = area << 26 | (a & 0x03ffffe0u);
    if (!(g_sq_away_seen & 1u << area)) {
        g_sq_away_seen |= 1u << area;
        port_log("store queues: first send to area %u (%08x, QACR %08x)%s\n", area, phys, qacr,
                 area == 4u && g_sq_ta ? ": the TA's input" : ": no RAM, dropped");
    }
    if (area == 4u && g_sq_ta) g_sq_ta(phys, block);
}

void guest_p4_report(void)
{
    hw_regs_report();
    guest_vram_report();
    maple_bus_report();
    p4_blocks_report();
    aica_trap_report();
    u32 q0 = *(volatile u32 *)(uintptr_t)GUEST_P4_QACR0, q1 = *(volatile u32 *)(uintptr_t)GUEST_P4_QACR1;
    if (q0 == QACR_AREA3 && q1 == QACR_AREA3) return; /* as the port starts them */
    port_log("P4 QACR0 %08x QACR1 %08x%s\n", q0, q1,
             ((q0 >> 2) & 7u) == 3u && ((q1 >> 2) & 7u) == 3u ? " (area 3, as the store-queue window)"
                                                            : ": not area 3; translated sends honour it (port_sq_away)");
}

u32 guest_fold(u32 addr)
{
    if (addr - GUEST_RAM_BASE < GUEST_RAM_SIZE) return addr; /* the RAM itself: no mirror covers it (the common case) */
    for (u32 i = 0; i < MIRROR_COUNT; i++)
        if (addr - g_mirrors[i] < GUEST_RAM_SIZE) return addr - g_mirrors[i] + GUEST_RAM_BASE;
#if PORT_EXTRA_RAM
    for (u32 i = 1; i < EXTRA_COUNT; i++) /* the extra RAM's P0 and P2 forms fold to its P1 form */
        if (addr - g_extra[i] < GUEST_RAM_SIZE) return addr - g_extra[i] + GUEST_EXTRA_BASE;
#endif
    if (g_rf_base) {
        u32 a = (addr & 0x1fffffffu) | 0x80000000u;
        if ((addr == (a & 0x1fffffffu) || addr == (a | 0x20000000u)) && guest_rf_stack_span(a)) return a;
    }
    return addr;
}

int guest_is_ram(u32 addr)
{
#if PORT_EXTRA_RAM
    if (guest_fold(addr) - GUEST_EXTRA_BASE < GUEST_RAM_SIZE) return 1;
#endif
    u32 a = guest_fold(addr);
    return a - GUEST_RAM_BASE < GUEST_RAM_SIZE || guest_rf_stack_span(a);
}

int guest_load(u32 addr, const u8 *data, u32 size)
{
    addr = guest_fold(addr);
    if (addr < GUEST_RAM_BASE || size > GUEST_RAM_SIZE || addr - GUEST_RAM_BASE > GUEST_RAM_SIZE - size) return 0;
    memcpy((void *)(uintptr_t)addr, data, size);
    return 1;
}
