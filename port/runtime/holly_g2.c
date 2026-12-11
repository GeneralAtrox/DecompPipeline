/* Holly's G2 DMA and translated interrupt delivery. Register accesses use the same guard/single-step approach as
 * aica_trap.c, so a DMA start takes effect even when the guest spins without calling a function or waiting for a blank. */
#include <string.h>
#include <windows.h>
#include "port.h"
#include "platform.h"
#include "aica.h"

#define G2_PAGE 0x7000u
#define IRQ_PAGE 0x6000u
#define SB_ISTNRM 0x6900u
#define SB_ISTERR 0x6908u
#define SB_IML2NRM 0x6910u
#define SB_IML2ERR 0x6918u
#define SB_G2_DMA 0x7800u
#define DMA_STRIDE 0x20u
#define DMA_CHANNELS 4u
#define DMA_IRQS (15u << 15)
#define DMA_ERRORS DMA_IRQS
#define SCANINT1 (1u << 3)
#define SCANINT2 (1u << 4)
#define PAGE_MASK 0xfffu
#define REG(off) ((off) / sizeof(u32))

enum { STAG, STAR, LEN, DIR, TSEL, EN, ST, SUSP };
static const u32 k_mask[] = {0x1fffffe0u, 0x1fffffe0u, 0x81ffffe0u, 1u, 7u, 1u, 1u, 1u};
static const u32 k_views[] = {0xa05f0000u, 0x805f0000u, 0x005f0000u};
static u32 g_views;
static int g_irq_active, g_in_irq, g_sdk_vblank;
static __declspec(thread) u32 t_addr, t_old;
static __declspec(thread) int t_write;

/* The native Kamui bridge already delivers the blank when it owns the handler. */
void holly_sdk_vblank(int active) { g_sdk_vblank = active; }

void holly_vblank_irq(void)
{
    volatile u32 *r = guest_hw_regs();
    if (!r || g_sdk_vblank || g_in_irq) return;
    u32 sr = sh4_stc_sr(), imask = (sr >> 4) & 15u;
    if (sr & 0x10000000u) return; /* SR.BL */
    /* A translated Kamui dispatcher reads SB_ISTNRM to reach Shinobi's scanline chains.
     * Deliver the two edges separately so each handler can acknowledge its own source. */
    for (u32 bit = SCANINT1; bit <= SCANINT2; bit <<= 1u) {
        for (u32 level = 6u; level > imask && level >= 2u; level -= 2u) {
            u32 delta = (level - 2u) * 8u;
            if (!(r[REG(SB_IML2NRM + delta)] & bit)) continue;
            u32 event = 0x3e0u - level * 0x20u;
            u32 pending = r[REG(SB_ISTNRM)];
            r[REG(SB_ISTNRM)] = bit;
            g_in_irq = 1;
            port_sh4_irq_event(event, 0x200u + (event - 0x200u) / 8u);
            g_in_irq = 0;
            r[REG(SB_ISTNRM)] = (pending | r[REG(SB_ISTNRM)]) & ~bit;
            break;
        }
    }
}

void holly_g2_irq(void)
{
    if (!g_irq_active || g_in_irq) return;
    volatile u32 *r = guest_hw_regs();
    u32 normal = r[REG(SB_ISTNRM)] & DMA_IRQS, error = r[REG(SB_ISTERR)] & DMA_ERRORS;
    if (!(normal | error)) return;
    u32 sr = sh4_stc_sr(), imask = (sr >> 4) & 15u;
    if (sr & 0x10000000u) return; /* SR.BL */
    for (u32 level = 6u; level > imask && level >= 2u; level -= 2u) {
        u32 delta = (level - 2u) * 8u;
        if (!(normal & r[REG(SB_IML2NRM + delta)]) && !(error & r[REG(SB_IML2ERR + delta)])) continue;
        u32 event = 0x3e0u - level * 0x20u;
        g_in_irq = 1;
        port_sh4_irq_event(event, 0x200u + (event - 0x200u) / 8u);
        g_in_irq = 0;
        break;
    }
}

/* Only copy through memory the kit actually backs. Sound RAM repeats across the 8 MB AICA RAM aperture. */
static int copy_dma(u32 system, u32 bus, u32 len, u32 dir)
{
    u32 ram_off = system & (GUEST_RAM_SIZE - 1u);
    if (len > GUEST_RAM_SIZE - ram_off) return 0;
    u8 *root;
    if (system - GUEST_MIRROR_BASE < 4u * GUEST_RAM_SIZE)
        root = (u8 *)(uintptr_t)(GUEST_RAM_BASE + ram_off);
#if PORT_EXTRA_RAM
    else if (system - GUEST_EXTRA_MIRROR < GUEST_RAM_SIZE)
        root = (u8 *)(uintptr_t)(GUEST_EXTRA_BASE + ram_off);
#endif
    else
        return 0;
    if (!len) return 1;
    if (bus - AICA_RAM_PHYS < 4u * AICA_RAM_SIZE) {
        u8 *ram = aica_ram();
        if (!ram || len > AICA_RAM_PHYS + 4u * AICA_RAM_SIZE - bus) return 0;
        for (u32 left = len; left;) {
            u32 at = bus & (AICA_RAM_SIZE - 1u), count = AICA_RAM_SIZE - at;
            if (count > left) count = left;
            if (dir) memcpy(root, ram + at, count);
            else memcpy(ram + at, root, count);
            left -= count, bus += count, root += count;
        }
    } else {
        u8 *modem = guest_g2_modem_ram();
        u32 off = bus - 0x00600000u;
        if (modem && off < 0x800u && len <= 0x800u - off) {
            if (dir) memcpy(root, modem + off, len);
            else memcpy(modem + off, root, len);
        } else if (dir) {
            memset(root, 0, len); /* unconnected G2 devices read as zero and discard writes */
        }
    }
    return 1;
}

static void guard(u32 addr)
{
    DWORD old;
    VirtualProtect((void *)(uintptr_t)(addr & ~PAGE_MASK), 1, PAGE_READWRITE | PAGE_GUARD, &old);
}

static void start(volatile u32 *r, volatile u32 *ch, u32 channel)
{
    if (!g_irq_active) {
        g_irq_active = 1;
        for (u32 i = 0; i < sizeof k_views / sizeof k_views[0]; i++)
            if (g_views & (1u << i)) guard(k_views[i] + IRQ_PAGE);
    }
    u32 tag = ch[STAG], star = ch[STAR], len = ch[LEN] & 0x01ffffe0u;
    int copied = copy_dma(star, tag, len, ch[DIR]);
    ch[ST] = 0;
    ch[SUSP] |= 0x10u;
    if (!copied) {
        ch[EN] = 0;
        r[REG(SB_ISTERR)] |= 1u << (15u + channel);
        port_log("holly G2: channel %u could not transfer %u bytes between %08x and %08x\n", channel, len, star, tag);
        return;
    }
    ch[EN] = !(ch[LEN] >> 31);
    ch[STAG] += len, ch[STAR] += len;
    ch[LEN] = 0;
    r[REG(SB_ISTNRM)] |= 1u << (15u + channel);
}

int holly_g2_guarded(u32 addr)
{
    u32 page = addr & ~PAGE_MASK;
    for (u32 i = 0; i < sizeof k_views / sizeof k_views[0]; i++)
        if ((g_views & (1u << i)) && (page == k_views[i] + G2_PAGE || (g_irq_active && page == k_views[i] + IRQ_PAGE)))
            return 1;
    return 0;
}

static void written(volatile u32 *r, u32 off, u32 old)
{
    if (off == SB_ISTNRM || off == SB_ISTERR) {
        r[REG(off)] = old & ~r[REG(off)]; /* write one to clear */
    } else if (off - SB_G2_DMA < DMA_CHANNELS * DMA_STRIDE) {
        u32 channel = (off - SB_G2_DMA) / DMA_STRIDE;
        u32 reg = ((off - SB_G2_DMA) % DMA_STRIDE) / 4u;
        volatile u32 *ch = r + REG(SB_G2_DMA + channel * DMA_STRIDE);
        ch[reg] &= k_mask[reg];
        if (reg == SUSP) ch[SUSP] |= old & 0x10u;
        if (reg == ST) {
            if (ch[ST] && ch[EN]) start(r, ch, channel);
            else ch[ST] = 0;
        }
    }
}

static LONG CALLBACK handler(EXCEPTION_POINTERS *ep)
{
    const EXCEPTION_RECORD *er = ep->ExceptionRecord;
    CONTEXT *c = ep->ContextRecord;
    volatile u32 *r = guest_hw_regs();
    if (er->ExceptionCode == EXCEPTION_SINGLE_STEP && t_addr) {
        u32 addr = t_addr, off = addr & 0xfffcu;
        int write = t_write;
        t_addr = 0;
        if (write) written(r, off, t_old);
        guard(addr);
        c->EFlags &= ~0x100u;
        if (write && (off - SB_G2_DMA < DMA_CHANNELS * DMA_STRIDE || off - SB_IML2NRM <= 0x28u)) holly_g2_irq();
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    if (er->ExceptionCode != STATUS_GUARD_PAGE_VIOLATION || er->NumberParameters < 2 ||
        er->ExceptionInformation[0] > 1u || !holly_g2_guarded((u32)er->ExceptionInformation[1]))
        return EXCEPTION_CONTINUE_SEARCH;
    t_addr = (u32)er->ExceptionInformation[1];
    t_write = er->ExceptionInformation[0] == 1u;
    if (t_write) {
        u32 off = t_addr & 0xfffcu;
        t_old = r[REG(off)];
        if (off == SB_ISTNRM || off == SB_ISTERR) r[REG(off)] = 0; /* collect just the written bytes */
    }
    c->EFlags |= 0x100u;
    return EXCEPTION_CONTINUE_EXECUTION;
}

void holly_g2_init(void)
{
    volatile u32 *r = guest_hw_regs();
    if (!r || !AddVectoredExceptionHandler(1, handler)) return;
    for (u32 i = 0; i < sizeof k_views / sizeof k_views[0]; i++) {
        DWORD old;
        if (VirtualProtect((void *)(uintptr_t)(k_views[i] + G2_PAGE), 1, PAGE_READWRITE | PAGE_GUARD, &old))
            g_views |= 1u << i;
    }
    r[REG(SB_G2_DMA) + SUSP] = 0x10u; /* the AICA channel starts idle */
}
