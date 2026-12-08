/* The AICA's registers as translated C reaches them: bring-up only (docs/RUNTIME_TARGET.md, emulated layers). A sound
 * library the kit has no module for (a NAOMI-derived libsnd that writes the chip inline: Dynamite Cop's 0.77) holds
 * the ARM in reset at 0xa0702c00, copies its driver into the sound RAM, releases the ARM and polls a sound-RAM word
 * the driver sets once it runs. Power Stone 2 does the same through two accessor functions its own sources replace;
 * a library that does it inline has no function to replace, so here its register accesses reach the kit's model of
 * the chip (aica_arm.h) and the game's own driver runs on the kit's ARM7, as Power Stone 2's does.
 *   - The register block (physical 0x00700000, the first 32 KB: the voices, the common registers, the DSP) is storage
 *     seen in its P2 and P1 forms, its pages guard pages. A read first stores the register's value (aica_arm_sh4_read)
 *     in its word; a write is single-stepped, then the word as it now stands goes to aica_arm_sh4_write, unless the
 *     access began in the word's upper half, which holds nothing on the chip. The guard goes back after the step.
 *   - The sound RAM is the kit's (aica.c, at its SH-4 address); mapped here at start-up, so a copy before any kit
 *     module asked for it lands.
 *   - A wait on a sound-RAM word: once the ARM runs (released from here), translator C's 32-bit reads of the sound RAM
 *     go through tx_spin.c (port_tx_sound_poll): the same word read twice in a row lets the driver's time pass
 *     (aica_arm_poll), as Power Stone 2's accessor does for the words it knows.
 *   - The RTC (physical 0x00710000: seconds from 1950-01-01 as a high and a low 16-bit word, then the write enable)
 *     is a page of its own, guarded the same way: a read stores the game's clock (host_local_time, so a recording
 *     or a replay gives its own date) in its words first; a write lands in the storage. Library code that reads the
 *     chip's counter itself (Shinobi's syRtcAicaGetCount: Crazy Taxi, 2026-12-07, faulted on it before its first
 *     vertical blank) reads the date sy_sys.c's syRtcGetDate gives. Reading it does not start the ARM.
 * The games that boot never reach the block (their kit modules or own sources drive the chip), so for them nothing
 * here runs after start-up. Replaced when the library is named and has kit modules (never a fuller register model). */
#include <windows.h>
#include "port.h"
#include "platform.h"
#include "aica.h"
#include "aica_arm.h"

#define REGS_PHYS 0x00700000u
#define REGS_BLOCK 0x10000u   /* what is mapped: the register block, then storage to the 64 KB step */
#define REGS_GUARDED 0x8000u  /* the chip's registers: guarded */
#define AREA_MASK 0x1fffffffu
#define RTC_PHYS 0x00710000u
#define RTC_PAGE 0x1000u

static const u32 k_rtc[] = {0xa0000000u | RTC_PHYS, 0x80000000u | RTC_PHYS};
static u32 g_rtc_mapped; /* bit i: k_rtc[i] is mapped */
static volatile LONG g_rtc_reads;

static const u32 k_views[] = {0xa0000000u | REGS_PHYS, 0x80000000u | REGS_PHYS};
#define VIEWS ((u32)(sizeof k_views / sizeof k_views[0]))
static u32 g_mapped; /* bit i: k_views[i] is mapped */
static volatile LONG g_reads, g_writes, g_said;
static __declspec(thread) uintptr_t t_step; /* the access being single-stepped (its exact address), 0 none */
static __declspec(thread) int t_write;

static int in_regs(uintptr_t a)
{
    for (u32 i = 0; i < VIEWS; i++)
        if ((g_mapped >> i & 1u) && a - k_views[i] < REGS_GUARDED) return 1;
    return 0;
}

static uintptr_t rtc_base(uintptr_t a) /* the RTC view a is in, else 0 */
{
    for (u32 i = 0; i < VIEWS; i++)
        if ((g_rtc_mapped >> i & 1u) && a - k_rtc[i] < RTC_PAGE) return k_rtc[i];
    return 0;
}

/* Days from 1950-01-01 to the civil date y-m-d (proleptic Gregorian; H. Hinnant's days_from_civil, moved by
 * 1950's day number), the AICA RTC's epoch. */
static u32 rtc_seconds(void)
{
    HostTime t;
    host_local_time(&t);
    s32 y = (s32)t.year - (t.month <= 2), era = (y >= 0 ? y : y - 399) / 400;
    u32 yoe = (u32)(y - era * 400), doy = (153u * (t.month + (t.month > 2 ? -3 : 9)) + 2u) / 5u + t.day - 1u;
    s32 days = era * 146097 + (s32)(yoe * 365u + yoe / 4u - yoe / 100u + doy) - 712163; /* 712163: 1950-01-01 */
    return (u32)days * 86400u + t.hour * 3600u + t.minute * 60u + t.second;
}

static void guard(uintptr_t a)
{
    DWORD old;
    VirtualProtect((void *)(a & ~(uintptr_t)0xfffu), 1, PAGE_READWRITE | PAGE_GUARD, &old);
}

static void first_access(void)
{
    if (InterlockedExchange(&g_said, 1)) return;
    aica_arm_from_sh4(); /* the game's own driver: its reset's release starts the ARM7 */
    port_log("aica: translated C drives the AICA's registers: the game's own sound driver runs on the kit's ARM7 "
             "(runtime/aica_trap.c, bring-up only)\n");
}

/* A write has landed in the register's word: the chip sees it. The ARM's start also starts the sound-RAM waits. */
static void written(uintptr_t a)
{
    u32 off = (u32)a & (REGS_GUARDED - 4u);
    InterlockedIncrement(&g_writes);
    if (a & 2u) return; /* the upper half of a register's 4-byte step holds nothing */
    aica_arm_sh4_write(off, *(volatile u32 *)(a & ~(uintptr_t)3u));
    if (off == AICA_ARM_RESET) port_tx_sound_poll(aica_arm_running());
}

static LONG CALLBACK handler(EXCEPTION_POINTERS *ep)
{
    const EXCEPTION_RECORD *er = ep->ExceptionRecord;
    CONTEXT *c = ep->ContextRecord;
    if (er->ExceptionCode == EXCEPTION_SINGLE_STEP) {
        uintptr_t a = t_step;
        if (!a) return EXCEPTION_CONTINUE_SEARCH; /* someone else's step */
        t_step = 0;
        if (t_write) written(a);
        guard(a);
        c->EFlags &= ~0x100u;
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    if (er->ExceptionCode != STATUS_GUARD_PAGE_VIOLATION || er->NumberParameters < 2) return EXCEPTION_CONTINUE_SEARCH;
    uintptr_t a = er->ExceptionInformation[1], rtc = rtc_base(a);
    if (!rtc && !in_regs(a)) return EXCEPTION_CONTINUE_SEARCH;
    if (rtc) {
        if (er->ExceptionInformation[0] == 8) return EXCEPTION_CONTINUE_SEARCH;
        if (er->ExceptionInformation[0] == 0) { /* the counter as it now stands, in its two words */
            u32 sec = rtc_seconds();
            InterlockedIncrement(&g_rtc_reads);
            ((volatile u32 *)rtc)[0] = sec >> 16;
            ((volatile u32 *)rtc)[1] = sec & 0xffffu;
        }
        t_step = a;
        t_write = 0; /* a write to the RTC is kept as storage only */
        c->EFlags |= 0x100u;
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    first_access();
    if (er->ExceptionInformation[0] == 0) { /* a read: the register's value in its word first (the guard is off now) */
        InterlockedIncrement(&g_reads);
        *(volatile u32 *)(a & ~(uintptr_t)3u) = aica_arm_sh4_read((u32)a & (REGS_GUARDED - 4u));
    } else if (er->ExceptionInformation[0] == 8) {
        return EXCEPTION_CONTINUE_SEARCH; /* executing the registers: not ours to answer */
    }
    t_step = a;
    t_write = er->ExceptionInformation[0] == 1;
    c->EFlags |= 0x100u; /* single-step the access, then the guard goes back */
    return EXCEPTION_CONTINUE_EXECUTION;
}

void aica_trap_init(void)
{
    HANDLE sec = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, REGS_BLOCK, NULL);
    DWORD old;
    for (u32 i = 0; sec && i < VIEWS; i++) {
        void *at = (void *)(uintptr_t)k_views[i];
        if (MapViewOfFileEx(sec, FILE_MAP_ALL_ACCESS, 0, 0, REGS_BLOCK, at) != at) {
            port_log("aica: register view at %08x left out (%lu)\n", k_views[i], GetLastError());
            continue;
        }
        if (VirtualProtect(at, REGS_GUARDED, PAGE_READWRITE | PAGE_GUARD, &old)) g_mapped |= 1u << i;
    }
    HANDLE rsec = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, RTC_PAGE, NULL);
    for (u32 i = 0; rsec && i < VIEWS; i++) {
        void *at = (void *)(uintptr_t)k_rtc[i];
        if (MapViewOfFileEx(rsec, FILE_MAP_ALL_ACCESS, 0, 0, RTC_PAGE, at) != at) {
            port_log("aica: RTC view at %08x left out (%lu)\n", k_rtc[i], GetLastError());
            continue;
        }
        if (VirtualProtect(at, RTC_PAGE, PAGE_READWRITE | PAGE_GUARD, &old)) g_rtc_mapped |= 1u << i;
    }
    if (!g_mapped && !g_rtc_mapped) return;
    if (g_mapped) aica_ram();
    AddVectoredExceptionHandler(1, handler);
}

/* At exit: whether translated C reached the chip, and how often. */
void aica_trap_report(void)
{
    if (g_rtc_reads) port_log("aica: translated C read the RTC %ld times (the game's clock)\n", g_rtc_reads);
    if (g_reads || g_writes)
        port_log("aica: translated C read the AICA's registers %ld times and wrote them %ld times; ARM7 %s\n", g_reads,
                 g_writes, aica_arm_running() ? "running" : "not running");
}
