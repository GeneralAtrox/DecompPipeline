/* The external interface (0xcc006800) has three channels with five registers each.
 * Slot A is a 59-block flash card at channel 0, device 0. Channel 0, device 1 answers
 * SRAM with a valid retail image (stereo, English); its IPL ROM and clock read zero.
 *
 * Nearest existing: port/base/clock.c supplies atomic, replay-aware save files. */
#include <string.h>
#include "gc.h"
#include "base.h"

#define EXI_BASE 0x6800u
#define EXI_STRIDE 0x14u
#define EXI_SELECT 0x380u
#define EXI_SLOT_A 0x80u
#define EXI_IPL 0x100u
#define EXI_FLAGS 0x80Au
#define EXI_MASKS 0x405u
#define EXI_CARD_INT 0x02u
#define EXI_TRANSFER_INT 0x08u
#define EXI_PRESENT 0x1000u

#define CARD_NAME "MemoryCardA.raw"
#define CARD_MBITS 4u
#define CARD_SIZE (CARD_MBITS * 0x20000u)
#define CARD_SECTOR 0x2000u
#define CARD_PAGE 0x200u
#define CARD_READY 0x41u

/* SRAM sits at device address 0x800004 (command 0x20000100 + offset * 0x40). */
#define SRAM_BASE 0x800004u
#define SRAM_SIZE 0x40u
#define SRAM_FLAGS 0x2cu /* retail default: bit 2 stereo, bits 3 and 5 as shipped */
#define SRAM_FLASH_ID 0x14u  /* OSSramEx.flashID[0], 12 bytes */
#define SRAM_FLASH_SUM 0x3au /* OSSramEx.flashIDCheckSum[0] = ~sum(flashID[0]) */

/* A new card gets a fixed flash ID and format time, so replays see the same card. */
#define CARD_FORMAT_TIME 0x0000004e5f3c2a10ull
static const u8 k_flash_id[12] = {0x47, 0x43, 0x50, 0x48, 0x41, 0x4e, 0x47, 0x52, 0x41, 0x44, 0x45, 0x31};

enum {
    CARD_GET_ID = 0x00, CARD_READ_ARRAY = 0x52, CARD_INTERRUPT = 0x81,
    CARD_READ_STATUS = 0x83, CARD_CHIP_ID = 0x85, CARD_CLEAR_STATUS = 0x89,
    CARD_ERASE_SECTOR = 0xF1, CARD_PROGRAM = 0xF2, CARD_ERASE_ALL = 0xF4
};

static u32 s_transfers, s_dma_bytes;
static struct {
    u8 data[CARD_SIZE];
    u8 undo[CARD_SIZE];
    u32 position, address, programmed;
    u8 flash_id[12];
    u8 command, status, interrupt_enabled, interrupt_pending;
    int loaded, present;
} s_card;

static struct {
    u8 sram[SRAM_SIZE];
    u32 command, position, cursor;
    int ready, in_sram;
} s_ipl;

static void card_open(void);

static void put16(u8 *p, u32 value)
{
    p[0] = (u8)(value >> 8);
    p[1] = (u8)value;
}

/* The CARD SDK's serial scramble: the OSTime at serial[12] seeds a signed LCG. */
static s64 card_rand(s64 rand)
{
    return (s64)((u64)rand * 1103515245u + 12345u) >> 16;
}

static u64 card_time(const u8 *header)
{
    u64 time = 0;
    for (u32 i = 12; i < 20u; i++) time = time << 8 | header[i];
    return time;
}

/* The SRAM flash ID is the one this card was formatted against (as an unlock would set). */
static void card_flash_id(void)
{
    s64 rand = (s64)card_time(s_card.data);
    for (u32 i = 0; i < 12u; i++) {
        rand = card_rand(rand);
        s_card.flash_id[i] = (u8)(s_card.data[i] - (u8)rand);
        rand = card_rand(rand) & 0x7fff;
    }
}

/* OSSram: checkSum and checkSumInv cover the big-endian words at 0x0c..0x13, which
 * hold counterBias, displayOffsetH, ntd, language (0 = English) and flags. */
static void sram_open(void)
{
    u32 sum = 0, inverse = 0;
    u8 flash_sum = 0;
    if (s_ipl.ready) return;
    s_ipl.ready = 1;
    card_open();
    memset(s_ipl.sram, 0, sizeof s_ipl.sram);
    s_ipl.sram[0x13] = SRAM_FLAGS;
    memcpy(s_ipl.sram + SRAM_FLASH_ID, s_card.flash_id, sizeof s_card.flash_id);
    for (u32 i = 0; i < 12u; i++) flash_sum = (u8)(flash_sum + s_card.flash_id[i]);
    s_ipl.sram[SRAM_FLASH_SUM] = (u8)~flash_sum;
    for (u32 i = 0x0cu; i < 0x14u; i += 2) {
        const u32 word = (u32)s_ipl.sram[i] << 8 | s_ipl.sram[i + 1];
        sum += word;
        inverse += word ^ 0xffffu;
    }
    put16(s_ipl.sram, sum & 0xffffu);
    put16(s_ipl.sram + 2, inverse & 0xffffu);
}

/* The first four bytes after select are the command; later bytes move SRAM data. */
static u8 ipl_byte(u8 data, int write)
{
    if (s_ipl.position < 4u) {
        s_ipl.command = s_ipl.command << 8 | data;
        if (++s_ipl.position == 4u) {
            const u32 address = (s_ipl.command & 0x7fffffffu) >> 6;
            s_ipl.in_sram = address >= SRAM_BASE && address < SRAM_BASE + SRAM_SIZE;
            s_ipl.cursor = address - SRAM_BASE;
        }
        return 0;
    }
    if (!s_ipl.in_sram) return 0;
    {
        u8 *cell = &s_ipl.sram[s_ipl.cursor++ & (SRAM_SIZE - 1u)];
        if (write && (s_ipl.command & 0x80000000u)) *cell = data;
        return *cell;
    }
}

static void card_checksum(const u8 *data, u32 length, u8 *out)
{
    u32 sum = 0, inverse = 0;
    for (u32 i = 0; i < length; i += 2) {
        u32 word = (u32)data[i] << 8 | data[i + 1];
        sum += word;
        inverse += word ^ 0xffffu;
    }
    sum &= 0xffffu;
    inverse &= 0xffffu;
    put16(out, sum == 0xffffu ? 0 : sum);
    put16(out + 2, inverse == 0xffffu ? 0 : inverse);
}

/* As __CARDFormatRegionAsync: block 0 is CARDID (scrambled serial, format time,
 * counterBias, language, DTV status, deviceID 0, size, encode 0 = ANSI), blocks 1-2
 * the directory and its backup, blocks 3-4 the FAT and its backup. */
static void card_format(void)
{
    u8 *header = s_card.data;
    s64 rand = (s64)CARD_FORMAT_TIME;
    memset(s_card.data, 0xff, sizeof s_card.data);
    for (u32 i = 0; i < 12u; i++) {
        rand = card_rand(rand);
        header[i] = (u8)(k_flash_id[i] + (u8)rand);
        rand = card_rand(rand) & 0x7fff;
    }
    for (u32 i = 0; i < 8u; i++) header[12u + i] = (u8)(CARD_FORMAT_TIME >> (56u - 8u * i));
    memset(header + 20u, 0, 12u);
    memset(header + 0x20u, 0, 6u);
    put16(header + 0x22u, CARD_MBITS);
    card_checksum(header, 0x1fcu, header + 0x1fcu);
    for (u32 i = 0; i < 2u; i++) {
        u8 *directory = header + (1u + i) * CARD_SECTOR;
        u8 *bat = header + (3u + i) * CARD_SECTOR;
        put16(directory + 0x1ffau, i);
        card_checksum(directory, 0x1ffcu, directory + 0x1ffcu);
        memset(bat, 0, CARD_SECTOR);
        put16(bat + 4u, i);
        put16(bat + 6u, CARD_SIZE / CARD_SECTOR - 5u);
        put16(bat + 8u, 4u);
        card_checksum(bat + 4u, CARD_SECTOR - 4u, bat);
    }
}

static void card_open(void)
{
    const char *dir;
    int exists;
    if (s_card.loaded) return;
    s_card.loaded = 1;
    dir = host_arg("--save-dir");
    if (dir && *dir) host_set_save_dir(dir);
    exists = host_save_read(CARD_NAME, s_card.data, (u32)sizeof s_card.data);
    if (exists != 1) card_format();
    card_flash_id();
    s_card.present = 1;
    s_card.status = CARD_READY;
}

static void card_save(u32 start, u32 length, u8 error)
{
    if (!host_save_write(CARD_NAME, s_card.data, (u32)sizeof s_card.data)) {
        memcpy(s_card.data + start, s_card.undo, length);
        s_card.status |= error;
        port_log("exi: could not write " CARD_NAME "\n");
    }
    s_card.interrupt_pending = 1;
}

/* Flash changes become visible when the host releases chip select. */
static void card_deselect(void)
{
    if (s_card.command == CARD_PROGRAM && s_card.programmed) {
        const u32 page = s_card.address & ~(CARD_PAGE - 1u);
        card_save(page, CARD_PAGE, 0x08u);
    } else if ((s_card.command == CARD_ERASE_SECTOR || s_card.command == CARD_ERASE_ALL) &&
               s_card.position >= 3u) {
        const u32 start = s_card.command == CARD_ERASE_ALL ? 0u : s_card.address & ~(CARD_SECTOR - 1u);
        const u32 length = s_card.command == CARD_ERASE_ALL ? CARD_SIZE : CARD_SECTOR;
        memcpy(s_card.undo, s_card.data + start, length);
        memset(s_card.data + start, 0xff, length);
        card_save(start, length, 0x10u);
    }
}

static u32 card_next_byte(u32 address)
{
    return (address & ~(CARD_PAGE - 1u)) | ((address + 1u) & (CARD_PAGE - 1u));
}

static void card_program(u8 data)
{
    if (!s_card.programmed) {
        const u32 page = s_card.address & ~(CARD_PAGE - 1u);
        memcpy(s_card.undo, s_card.data + page, CARD_PAGE);
    }
    s_card.programmed = 1;
    s_card.data[s_card.address] &= data;
    s_card.address = card_next_byte(s_card.address);
}

static void card_address(u32 position, u8 data)
{
    if (position == 1u) s_card.address = (u32)data << 17;
    else if (position == 2u) s_card.address |= (u32)data << 9;
    else if (position == 3u) s_card.address |= ((u32)data & 3u) << 7;
    else if (position == 4u) s_card.address |= (u32)data & 0x7fu;
    s_card.address &= CARD_SIZE - 1u;
}

static u8 card_byte(u8 data)
{
    const u32 pos = s_card.position++;
    if (!pos) {
        s_card.command = data;
        if (data == CARD_CLEAR_STATUS) {
            s_card.status = CARD_READY;
            s_card.interrupt_pending = 0;
        }
        return 0xffu;
    }
    switch (s_card.command) {
    case CARD_GET_ID:
        if (pos == 1u) return 0x80u;
        return (u8)(CARD_MBITS >> (24u - ((pos - 2u) & 3u) * 8u));
    case CARD_CHIP_ID:
        return pos == 1u || !(pos & 1u) ? 0xc2u : 0x21u;
    case CARD_READ_STATUS:
        return s_card.status;
    case CARD_INTERRUPT:
        if (pos == 1u) s_card.interrupt_enabled = data & 1u;
        break;
    case CARD_READ_ARRAY:
        if (pos <= 4u) card_address(pos, data);
        if (pos >= 9u) {
            const u8 value = s_card.data[s_card.address];
            s_card.address = card_next_byte(s_card.address);
            return value;
        }
        break;
    case CARD_PROGRAM:
        if (pos <= 4u) card_address(pos, data);
        else card_program(data);
        break;
    case CARD_ERASE_SECTOR:
        if (pos <= 2u) card_address(pos, data);
        break;
    }
    return 0xffu;
}

static void exi_irq(int defer)
{
    int on = 0;
    if (s_card.interrupt_enabled && s_card.interrupt_pending)
        gc_reg_set(EXI_BASE, gc_reg(EXI_BASE, 4) | EXI_CARD_INT, 4);
    for (u32 ch = 0; ch < 3u; ch++) {
        const u32 csr = gc_reg(EXI_BASE + ch * EXI_STRIDE, 4);
        on |= ((csr >> 1) & csr & EXI_MASKS) != 0;
    }
    if (on && defer) gc_irq_raise_later(GC_PI_EXI);
    else gc_irq_level(GC_PI_EXI, on);
}

static void exi_transfer(u32 base, u32 control)
{
    const u32 rw = (control >> 2) & 3u;
    const int card = base == EXI_BASE && (gc_reg(base, 4) & EXI_SELECT) == EXI_SLOT_A;
    const int ipl = base == EXI_BASE && (gc_reg(base, 4) & EXI_SELECT) == EXI_IPL;
    if (control & 2u) {
        const u32 length = gc_reg(base + 8u, 4);
        u8 *p = gc_ram(gc_reg(base + 4u, 4), length);
        s_dma_bytes += length;
        if (!p) return;
        if (card && s_card.command == CARD_READ_ARRAY && s_card.position >= 5u && rw == 0u) {
            for (u32 i = 0; i < length; i++) p[i] = s_card.data[(s_card.address + i) & (CARD_SIZE - 1u)];
            s_card.address = (s_card.address + length) & (CARD_SIZE - 1u);
            gc_mem_dma(gc_reg(base + 4u, 4), length, "exi card");
        } else if (card && s_card.command == CARD_PROGRAM && s_card.position >= 5u && rw == 1u) {
            for (u32 i = 0; i < length; i++) card_program(p[i]);
        } else if (ipl && s_ipl.position >= 4u) {
            for (u32 i = 0; i < length; i++) {
                const u8 reply = ipl_byte(rw ? p[i] : 0u, rw != 0u);
                if (!rw) p[i] = reply;
            }
        } else if (!rw) {
            memset(p, card ? 0xff : 0, length);
        }
    } else if (card || ipl) {
        const u32 length = ((control >> 4) & 3u) + 1u;
        const u32 data = gc_reg(base + 0x10u, 4);
        u32 result = 0;
        for (u32 i = 0; i < length; i++) {
            const u32 shift = 24u - 8u * i;
            const u8 out = rw ? (u8)(data >> shift) : (u8)(card ? 0xffu : 0u);
            const u8 reply = card ? card_byte(out) : ipl_byte(out, rw != 0u);
            result |= (u32)reply << shift;
        }
        if (rw != 1u) gc_reg_set(base + 0x10u, result, 4);
    } else if (!rw) {
        gc_reg_set(base + 0x10u, 0, 4);
    }
}

int gc_exi_write(u32 off, u32 v, int size)
{
    const u32 ch = (off - EXI_BASE) / EXI_STRIDE, reg = (off - EXI_BASE) % EXI_STRIDE;
    const u32 base = EXI_BASE + ch * EXI_STRIDE;
    if (ch > 2u || size != 4) return 0;
    if (!reg) {
        const u32 old = gc_reg(off, 4);
        const int deselect = ch == 0u && (old & EXI_SELECT) == EXI_SLOT_A && (v & EXI_SELECT) != EXI_SLOT_A;
        if (ch == 0u) {
            card_open();
            if (deselect) card_deselect();
            if ((old & EXI_SELECT) != EXI_SLOT_A && (v & EXI_SELECT) == EXI_SLOT_A) {
                s_card.position = 0;
                s_card.address = 0;
                s_card.programmed = 0;
                s_card.command = 0;
            }
            if ((old & EXI_SELECT) != EXI_IPL && (v & EXI_SELECT) == EXI_IPL) {
                sram_open();
                s_ipl.position = 0;
                s_ipl.command = 0;
            }
        }
        gc_reg_set(off, (old & EXI_FLAGS & ~v) | (v & ~(EXI_FLAGS | EXI_PRESENT)), 4);
        exi_irq(deselect && s_card.interrupt_pending);
        return 1;
    }
    if (reg == 0x0cu && (v & 1u)) {
        exi_transfer(base, v);
        s_transfers++;
        gc_reg_set(off, v & ~1u, 4);
        gc_reg_set(base, gc_reg(base, 4) | EXI_TRANSFER_INT, 4);
        exi_irq(1);
        return 1;
    }
    return 0;
}

int gc_exi_read(u32 off, int size, u32 *v)
{
    const u32 ch = (off - EXI_BASE) / EXI_STRIDE, reg = (off - EXI_BASE) % EXI_STRIDE;
    if (ch > 2u || size != 4 || reg != 0u) return 0;
    if (ch == 0u) card_open();
    *v = gc_reg(off, 4) & ~EXI_PRESENT;
    if (ch == 0u && s_card.present) *v |= EXI_PRESENT;
    return 1;
}

void gc_exi_report(void)
{
    port_log("exi: %u transfers, %u bytes by DMA (%s, no IPL ROM)\n", s_transfers, s_dma_bytes,
             s_card.present ? CARD_NAME : "Slot A unused");
}
