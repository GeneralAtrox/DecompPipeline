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
#include <string.h>
#include <windows.h>
#include "port.h"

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
    return 1;
}

void guest_p4_report(void)
{
    u32 q0 = *(volatile u32 *)(uintptr_t)GUEST_P4_QACR0, q1 = *(volatile u32 *)(uintptr_t)GUEST_P4_QACR1;
    if (!q0 && !q1) return; /* never written */
    port_log("P4 QACR0 %08x QACR1 %08x%s\n", q0, q1,
             ((q0 >> 2) & 7u) == 3u && ((q1 >> 2) & 7u) == 3u ? " (area 3, as the store-queue window)"
                                                            : ": not area 3; the store-queue window still writes area 3");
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
    return addr;
}

int guest_is_ram(u32 addr)
{
#if PORT_EXTRA_RAM
    if (guest_fold(addr) - GUEST_EXTRA_BASE < GUEST_RAM_SIZE) return 1;
#endif
    return guest_fold(addr) - GUEST_RAM_BASE < GUEST_RAM_SIZE;
}

int guest_load(u32 addr, const u8 *data, u32 size)
{
    addr = guest_fold(addr);
    if (addr < GUEST_RAM_BASE || size > GUEST_RAM_SIZE || addr - GUEST_RAM_BASE > GUEST_RAM_SIZE - size) return 0;
    memcpy((void *)(uintptr_t)addr, data, size);
    return 1;
}
