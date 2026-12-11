/* The boot survey (--survey 1; tools/AutoOnboard/onboard_dc_survey.py reads its lines): one bounded headless run lists
 * every missing piece on the way to the menu instead of stopping at the first. Bring-up only: off by default, and off
 * nothing here runs. Every line starts "SURVEY "; a first-hit line carries #order, the piece's place in the run.
 *  - A logging stub (port_stub.c): its first call is logged with the vertical blank and the port.exe code addresses on
 *    the stack (its callers, which port.map names); r0 stays 0, the other registers are untouched, as without it.
 *  - A stub polled: the same stub called POLL_RUN times in a row with no vertical blank between is a wait on a value
 *    nothing supplies. It is forced once: r0 runs through k_try, TRY_CALLS calls each, until another stub is called,
 *    a vertical blank passes or stub calls stop (the loop left); that r0 then stays the stub's. Logged. The value is
 *    also stored where r4 points when r4 (as the last tc_call passed it) is guest RAM: a status the stub was to write
 *    there (an out parameter the loop reads back) is supplied the same way.
 *  - The system bus, G1, G2 and PowerVR register block (guest_mem.c's plain storage): its pages are guard pages, so
 *    each access is seen (the first per register logged, counts at the end), then the access is single-stepped and the
 *    guard put back. A read gets what is stored (0 unless written), as without the survey. One register read HW_POLL
 *    times in a row by one instruction with no vertical blank is a poll: k_try values are stored before the read,
 *    HW_TRY reads each, until another access or a vertical blank; the value then stays. Logged.
 *  - Hardware with no storage at all (an access fault in the P1/P2 areas outside the boot ROM and RAM, or in P4): its
 *    64 KB block is made zeroed storage, guarded the same way, so the access is logged, a read gets 0 and the run goes on.
 *  - A stall with neither (a loop on guest RAM): the monitor thread sees no vertical blank, stub call or register
 *    access for STALL_MS, logs the game thread's instruction addresses, then guards the RAM's three main views for
 *    SAMPLE_MS and logs the words the game thread read most: the polled addresses. Not forced (a RAM word may be a
 *    pointer as well as a flag); the run goes on; a kernel call writing guest RAM then fails: nothing after is reliable. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <intrin.h>
#include <windows.h>
#include "port.h"
#include "survey.h"

int g_survey;

#define POLL_RUN 1000000u
#define TRY_CALLS 4096u
#define HW_POLL 20000u
#define HW_TRY 64u
#define STALL_MS 4000u
#define SAMPLE_MS 400u
#define STALLS 3
#define HW_PHYS 0x005f0000u
#define HW_SIZE 0x10000u
#define KEEP_MAX 64u
#define SAMPLES 128u

static const u32 k_hw_views[] = {0xa0000000u | HW_PHYS, 0x80000000u | HW_PHYS};
static const u32 k_ram_views[] = {GUEST_RAM_BASE, GUEST_MIRROR_BASE, GUEST_UNCACHED_BASE};
static const u32 k_try[] = {1u, 2u, 3u, 4u, 8u, 0x10u, 0x20u, 0x40u, 0x80u, 0x100u, 0xffffffffu};
#define NTRY ((u32)(sizeof k_try / sizeof k_try[0]))

static uintptr_t g_lo, g_hi; /* port.exe's image: host code addresses are logged as offsets in it */
static DWORD g_game_tid;
static HANDLE g_game;
extern u32 port_sh4_ro[4]; /* sh4_rt.c: r4..r7 as the last tc_call passed them */
static volatile LONG g_order, g_forced, g_first_forced, g_stub_calls, g_hw_n, g_sampling;

/* ---- the stubs ---- */
static struct {
    u32 addr, r0;
} g_keep[KEEP_MAX];
static u32 g_nkeep, g_run_addr, g_run_vb, g_run, g_try_i, g_try_left, g_try_calls;
static volatile int g_trying, g_survey_stopped;

static void callers(char *out, size_t size, const u32 *sp)
{
    const u32 *top = (const u32 *)((NT_TIB *)NtCurrentTeb())->StackBase;
    size_t len = strlen(out);
    for (int i = 0, k = 0; i < 128 && k < 8 && sp + i < top; i++)
        if (sp[i] >= g_lo && sp[i] < g_hi) {
            sprintf_s(out + len, size - len, " port.exe+%08x", (u32)(sp[i] - g_lo));
            len = strlen(out);
            k++;
        }
}

/* A forced value: r0, and the word r4 points at when r4 is guest RAM (an out parameter). */
static u32 forced(u32 v)
{
    if (guest_is_ram(port_sh4_ro[0]) && !(port_sh4_ro[0] & 3u)) *(volatile u32 *)(uintptr_t)port_sh4_ro[0] = v;
    return v;
}

static void forced_now(LONG order)
{
    if (InterlockedIncrement(&g_forced) == 1) g_first_forced = order;
}

static void keep(u32 addr, u32 r0)
{
    if (g_nkeep < KEEP_MAX) g_keep[g_nkeep].addr = addr, g_keep[g_nkeep++].r0 = r0;
}

static int kept(u32 addr, u32 *r0)
{
    for (u32 i = 0; i < g_nkeep; i++)
        if (g_keep[i].addr == addr) return *r0 = g_keep[i].r0, 1;
    return 0;
}

static void try_left(const char *how)
{
    port_log("SURVEY force stub %08x r0 %08x: the loop left (%s) after %u forced calls\n", g_run_addr, k_try[g_try_i],
             how, g_try_calls);
    keep(g_run_addr, k_try[g_try_i]);
    g_trying = 0;
}

u32 survey_stub(u32 addr, const char *name, int first)
{
    u32 vb = port_vblank_count(), r0 = 0;
    char text[300] = "";
    InterlockedIncrement(&g_stub_calls);
    if (first) {
        callers(text, sizeof text, (const u32 *)_AddressOfReturnAddress());
        port_log("SURVEY #%ld stub %08x %s vb %u callers%s\n", InterlockedIncrement(&g_order), addr, name, vb, text);
    }
    if (addr != g_run_addr || vb != g_run_vb) {
        if (g_trying) try_left(addr != g_run_addr ? "another stub called" : "a vertical blank passed");
        g_run_addr = addr, g_run_vb = vb, g_run = 0;
    }
    g_run++;
    if (g_trying) {
        u32 now = k_try[g_try_i];
        g_try_calls++;
        if (--g_try_left == 0 && ++g_try_i == NTRY) {
            port_log("SURVEY force stub %08x: no value broke the loop (%u forced calls); r0 0 again\n", addr, g_try_calls);
            keep(addr, 0);
            g_trying = 0;
        } else if (g_try_left == 0)
            g_try_left = TRY_CALLS;
        return forced(now);
    }
    if (kept(addr, &r0)) return r0 ? forced(r0) : 0;
    if (g_run == POLL_RUN) {
        LONG order = InterlockedIncrement(&g_order);
        callers(text, sizeof text, (const u32 *)_AddressOfReturnAddress());
        port_log("SURVEY #%ld poll stub %08x %s vb %u calls %u callers%s\n", order, addr, name, vb, g_run, text);
        forced_now(order);
        g_trying = 1, g_try_i = 0, g_try_left = TRY_CALLS, g_try_calls = 0;
        return forced(k_try[0]);
    }
    return 0;
}

/* ---- the register block, and hardware with no storage at all ---- */
#define REG_SLOTS 4096u /* a power of two; registers past REG_SLOTS - 1 are counted in g_hw_n only */
#define BLOCKS 64u
static struct {
    u32 addr, r, w, eip, order, forced;
} g_reg[REG_SLOTS];
static u32 g_nreg, g_block[BLOCKS], g_nblock; /* g_block: 64 KB blocks the survey made (unmapped hardware, read as 0) */
static u32 g_hw_key = ~0u, g_hw_eip, g_hw_vb, g_hw_run, g_hw_try_i, g_hw_try_left;
static int g_hw_trying;
static __declspec(thread) uintptr_t t_rearm;

static int in_views(uintptr_t a, const u32 *views, u32 n, u32 size)
{
    for (u32 i = 0; i < n; i++)
        if (a - views[i] < size) return 1;
    return 0;
}
#define IN_HW(a) (in_views(a, k_hw_views, 2u, HW_SIZE) || in_views(a, g_block, g_nblock, 0x10000u))
#define IN_RAM(a) in_views(a, k_ram_views, 3u, GUEST_RAM_SIZE)

/* An access fault on hardware nothing maps (P1/P2 areas outside the boot ROM and RAM, or P4): its 64 KB block becomes
 * zeroed guarded storage, so the access is logged like the register block's and a read gets 0. */
static int unmapped_hw(uintptr_t a)
{
    MEMORY_BASIC_INFORMATION mi;
    u32 base = (u32)a & ~0xffffu, p = (u32)a & 0x1fffffffu;
    int hw = (a >= 0x80000000u && a < 0xc0000000u && p >= 0x00200000u && !IN_RAM(a)) || a >= 0xff000000u;
    if (!hw || g_survey_stopped || !VirtualQuery((void *)(uintptr_t)base, &mi, sizeof mi) || mi.State != MEM_FREE) return 0;
    /* sound RAM, texture memory, the TA's input: memory, not registers: plain storage, one line per area */
    if (p - 0x00800000u < 0x00200000u || p - 0x04000000u < 0x02000000u || p - 0x10000000u < 0x04000000u) {
        static u32 areas[8];
        u32 area = p >> 25, k = 0;
        if (!VirtualAlloc((void *)(uintptr_t)base, 0x10000u, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE)) return 0;
        while (k < 8u && areas[k] && areas[k] != area + 1u) k++;
        if (k < 8u && !areas[k]) {
            areas[k] = area + 1u;
            port_log("SURVEY #%ld mem %08x vb %u: memory with no storage made zeroed storage (from here, not watched)\n",
                     InterlockedIncrement(&g_order), base, port_vblank_count());
        }
        return 1;
    }
    if (g_nblock >= BLOCKS) return 0;
    if (!VirtualAlloc((void *)(uintptr_t)base, 0x10000u, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE | PAGE_GUARD)) return 0;
    g_block[g_nblock++] = base;
    port_log("SURVEY hardware %08x..%08x has no storage: zeroed and watched (reads give 0)\n", base, base + 0xffffu);
    return 1;
}

static void hw_access(uintptr_t a, int write, const CONTEXT *c)
{
    u32 at = in_views(a, k_hw_views, 2u, HW_SIZE) ? HW_PHYS + ((u32)a & (HW_SIZE - 4u)) : (u32)a & ~3u;
    u32 i = (at * 2654435761u) & (REG_SLOTS - 1u), eip = (u32)(c->Eip - g_lo), vb = port_vblank_count();
    InterlockedIncrement(&g_hw_n);
    while (g_reg[i].order && g_reg[i].addr != at) i = (i + 1u) & (REG_SLOTS - 1u);
    if (!g_reg[i].order) {
        if (g_nreg >= REG_SLOTS - 1u) return;
        g_nreg++;
        g_reg[i].addr = at;
        g_reg[i].order = (u32)InterlockedIncrement(&g_order);
        g_reg[i].eip = eip;
        port_log("SURVEY #%u reg %08x %s vb %u eip port.exe+%08x\n", g_reg[i].order, at, write ? "write" : "read", vb,
                 eip);
    }
    if (write) g_reg[i].w++;
    else g_reg[i].r++;
    if (write || at != g_hw_key || eip != g_hw_eip || vb != g_hw_vb) {
        if (g_hw_trying) port_log("SURVEY force reg %08x value %08x: the loop left\n", g_hw_key, k_try[g_hw_try_i]);
        g_hw_trying = 0;
        g_hw_key = write ? ~0u : at, g_hw_eip = eip, g_hw_vb = vb, g_hw_run = 0;
        return;
    }
    if (++g_hw_run == HW_POLL && !g_reg[i].forced) {
        LONG order = InterlockedIncrement(&g_order);
        port_log("SURVEY #%ld poll reg %08x vb %u reads %u eip port.exe+%08x\n", order, at, vb, g_hw_run, eip);
        g_reg[i].forced = 1;
        forced_now(order);
        g_hw_trying = 1, g_hw_try_i = 0, g_hw_try_left = HW_TRY;
    }
    if (!g_hw_trying) return;
    *(volatile u32 *)(a & ~(uintptr_t)3u) = k_try[g_hw_try_i]; /* the guard is off this page until the step */
    if (--g_hw_try_left) return;
    g_hw_try_left = HW_TRY;
    if (++g_hw_try_i < NTRY) return;
    port_log("SURVEY force reg %08x: no value broke the loop\n", at);
    g_hw_trying = 0;
}

/* ---- guest RAM, while a stall is sampled ---- */
static struct {
    u32 addr, eip, n, value, changed;
} g_rd[SAMPLES];

static void ram_read(uintptr_t a, const CONTEXT *c)
{
    u32 at = (u32)(a & ~(uintptr_t)3u), v = *(volatile u32 *)(uintptr_t)at, eip = (u32)(c->Eip - g_lo);
    for (u32 i = 0; i < SAMPLES; i++) {
        if (!g_rd[i].n) {
            g_rd[i].addr = at, g_rd[i].eip = eip, g_rd[i].value = v, g_rd[i].n = 1;
            return;
        }
        if (g_rd[i].addr == at && g_rd[i].eip == eip) {
            g_rd[i].changed |= g_rd[i].value != v;
            g_rd[i].n++;
            return;
        }
    }
}

static void guard_views(int on)
{
    MEMORY_BASIC_INFORMATION mi;
    DWORD old;
    for (u32 v = 0; v < 3u; v++)
        for (uintptr_t p = k_ram_views[v]; p < k_ram_views[v] + GUEST_RAM_SIZE;
             p = (uintptr_t)mi.BaseAddress + mi.RegionSize) {
            if (!VirtualQuery((void *)p, &mi, sizeof mi)) break;
            if (mi.State == MEM_COMMIT)
                VirtualProtect(mi.BaseAddress, mi.RegionSize, on ? mi.Protect | PAGE_GUARD : mi.Protect & ~PAGE_GUARD, &old);
        }
}

static LONG CALLBACK handler(EXCEPTION_POINTERS *ep)
{
    const EXCEPTION_RECORD *er = ep->ExceptionRecord;
    CONTEXT *c = ep->ContextRecord;
    if (er->ExceptionCode == EXCEPTION_SINGLE_STEP) { /* the access is done: its page is guarded again */
        MEMORY_BASIC_INFORMATION mi;
        DWORD old;
        if (!t_rearm) return EXCEPTION_CONTINUE_SEARCH; /* another handler's step (aica_trap.c) */
        if (t_rearm && (IN_HW(t_rearm) || g_sampling) && VirtualQuery((void *)t_rearm, &mi, sizeof mi))
            VirtualProtect((void *)t_rearm, 1, mi.Protect | PAGE_GUARD, &old);
        t_rearm = 0;
        c->EFlags &= ~0x100u;
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    if (er->ExceptionCode == EXCEPTION_ACCESS_VIOLATION && er->NumberParameters >= 2 && er->ExceptionInformation[0] != 8
        && unmapped_hw(er->ExceptionInformation[1]))
        return EXCEPTION_CONTINUE_EXECUTION; /* again: now a guard page hit */
    if (er->ExceptionCode != STATUS_GUARD_PAGE_VIOLATION || er->NumberParameters < 2) return EXCEPTION_CONTINUE_SEARCH;
    uintptr_t a = er->ExceptionInformation[1];
    int how = (int)er->ExceptionInformation[0]; /* 0 read, 1 write, 8 execute */
    if (holly_g2_guarded((u32)a)) return EXCEPTION_CONTINUE_SEARCH;
    if (IN_HW(a)) {
        if (g_survey_stopped) return EXCEPTION_CONTINUE_EXECUTION; /* the guard is gone with this hit */
        if (how != 8) hw_access(a, how == 1, c);
    } else if (!IN_RAM(a)) {
        return EXCEPTION_CONTINUE_SEARCH;
    } else if (!g_sampling) {
        return EXCEPTION_CONTINUE_EXECUTION; /* a guard left over from a sample: gone now */
    } else if (how == 0 && GetCurrentThreadId() == g_game_tid) {
        ram_read(a, c);
    }
    t_rearm = a & ~(uintptr_t)0xfffu;
    c->EFlags |= 0x100u; /* single-step the access, then the guard goes back */
    return EXCEPTION_CONTINUE_EXECUTION;
}

static void stall(u32 vb)
{
    char text[300] = "";
    CONTEXT c;
    for (int i = 0; i < 6; i++, Sleep(20)) { /* not the tick: the sampler thread */
        memset(&c, 0, sizeof c);
        c.ContextFlags = CONTEXT_CONTROL;
        if (SuspendThread(g_game) == (DWORD)-1) break;
        if (GetThreadContext(g_game, &c))
            sprintf_s(text + strlen(text), sizeof text - strlen(text), " port.exe+%08x", (u32)(c.Eip - g_lo));
        ResumeThread(g_game);
    }
    port_log("SURVEY #%ld stall vb %u eip%s\n", InterlockedIncrement(&g_order), vb, text);
    memset(g_rd, 0, sizeof g_rd);
    g_sampling = 1;
    guard_views(1);
    Sleep(SAMPLE_MS); /* not the tick: the sampler thread */
    g_sampling = 0;
    guard_views(0);
    Sleep(50); /* not the tick: the sampler thread, while the last guarded access ends */
    for (int shown = 0; shown < 8; shown++) { /* the most read words, most first */
        u32 best = SAMPLES;
        for (u32 i = 0; i < SAMPLES; i++)
            if (g_rd[i].n && (best == SAMPLES || g_rd[i].n > g_rd[best].n)) best = i;
        if (best == SAMPLES) break;
        port_log("SURVEY stall-read %08x value %08x reads %u changed %u eip port.exe+%08x\n", g_rd[best].addr,
                 g_rd[best].value, g_rd[best].n, g_rd[best].changed, g_rd[best].eip);
        g_rd[best].n = 0;
    }
}

static DWORD WINAPI monitor(void *arg)
{
    u32 vb = port_vblank_count(), still = 0;
    LONG calls = g_stub_calls, hw = g_hw_n;
    int stalls = 0, stalled = 0;
    (void)arg;
    for (;;) {
        Sleep(250); /* not the tick: a sampler thread */
        u32 nv = port_vblank_count();
        LONG nc = g_stub_calls, nh = g_hw_n;
        if (nv != vb || nc != calls || nh != hw) {
            vb = nv, calls = nc, hw = nh, still = 0, stalled = 0;
            continue;
        }
        still += 250u;
        if (g_trying && still >= 500u) try_left("no stub called since");
        if (still >= STALL_MS && !stalled && stalls < STALLS) {
            stalled = 1, stalls++;
            stall(vb);
        }
    }
}

int survey_option(const char *arg, const char *value)
{
    if (strcmp(arg, "--survey") || !value) return 0;
    g_survey = atoi(value) != 0;
    return 2;
}

void survey_start(void)
{
    DWORD old;
    if (!g_survey) return;
    HMODULE m = GetModuleHandleW(NULL);
    const IMAGE_NT_HEADERS *nt = (const IMAGE_NT_HEADERS *)((const u8 *)m + ((const IMAGE_DOS_HEADER *)m)->e_lfanew);
    g_lo = (uintptr_t)m;
    g_hi = g_lo + nt->OptionalHeader.SizeOfImage;
    g_game_tid = GetCurrentThreadId();
    DuplicateHandle(GetCurrentProcess(), GetCurrentThread(), GetCurrentProcess(), &g_game, 0, FALSE,
                    DUPLICATE_SAME_ACCESS);
    AddVectoredExceptionHandler(1, handler);
    for (u32 i = 0; i < 2u; i++)
        if (!VirtualProtect((void *)(uintptr_t)k_hw_views[i], HW_SIZE, PAGE_READWRITE | PAGE_GUARD, &old))
            port_log("SURVEY register view %08x not watched (%lu)\n", k_hw_views[i], GetLastError());
    CreateThread(NULL, 0, monitor, NULL, 0, NULL);
    port_log("SURVEY on: stubs return 0 and go on; a polled stub or register is forced once; registers %08x..%08x "
             "watched; a stall is sampled (bring-up only)\n", HW_PHYS, HW_PHYS + HW_SIZE - 1u);
}

/* port_exit, first: the register block unguarded, so the exit's own reports (guest_p4_report reads every word) are
 * not counted as the game's accesses. */
void survey_stop(void)
{
    DWORD old;
    if (!g_survey) return;
    g_survey_stopped = 1;
    for (u32 i = 0; i < 2u; i++) VirtualProtect((void *)(uintptr_t)k_hw_views[i], HW_SIZE, PAGE_READWRITE, &old);
    for (u32 i = 0; i < g_nblock; i++) VirtualProtect((void *)(uintptr_t)g_block[i], 0x10000u, PAGE_READWRITE, &old);
}

void survey_report(void)
{
    if (!g_survey) return;
    for (u32 i = 0; i < REG_SLOTS; i++)
        if (g_reg[i].order)
            port_log("SURVEY count reg %08x reads %u writes %u first #%u eip port.exe+%08x\n", g_reg[i].addr,
                     g_reg[i].r, g_reg[i].w, g_reg[i].order, g_reg[i].eip);
    port_log("SURVEY end vb %u pieces %ld forced %ld first-forced #%ld stub-calls %ld register-accesses %ld\n",
             port_vblank_count(), g_order, g_forced, g_first_forced, g_stub_calls, g_hw_n);
}
