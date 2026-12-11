/* The boot ROM's system calls, answered by the port for every Dreamcast game (the port has no BIOS).
 *
 * The console's way: the boot ROM copies its system-call code into the system area (the first 16 KB of RAM) and
 * leaves a word per service at RAM + b0..e0 that holds its entry; a game's libraries call a service by loading that
 * word and jumping to it, naming the call in registers (Shinobi's gdGdc* wrappers: r6 0 or -1, r7 the call; the
 * ROM font: r1; the system-information and flash calls: r7; the misc vector: r4). The words this file leaves are
 * the addresses the boot ROM's code has there.
 *
 * The port's way: port_bios_init writes the same words once the boot file is loaded; a call to one of those
 * addresses has no guest code, so the translator C's call (tx_rt.c call_target) asks port_bios_call before it
 * logs a call with no host function. The GD-ROM drive's calls read the user's disc image (bios_gd.c); the flash is
 * a 128 KB image in host memory, 0xff (erased) but for the factory partition, which carries game.json "console"
 * (country, language, broadcast) as the console's own settings would; the ROM font gives the ROM's address (the
 * port's ROM reads as zero: rom_read.c). The first call of each service and selector is logged ("bios:").
 *
 * Nearest existing: port/sdk/sy_sys.c and sy_font.c - they answer the same questions one library level up, for a
 * game whose registry names those library functions; a game whose library code runs as translated C reaches the
 * boot ROM itself, which nothing answered (Dynamite Cop's Sofdec server calls gdGdcExecServer: the vector held 0). */
#include <string.h>
#include "platform.h"
#include "port_config.h"
#include "bios_dc.h"

#define RAM_LO 0x8c000000u
#define RAM_BYTES 0x01000000u

/* The vector words and the entries the boot ROM leaves in them. */
#define VEC_SYSINFO (RAM_LO + 0xb0u)
#define VEC_FONT (RAM_LO + 0xb4u)
#define VEC_FLASH (RAM_LO + 0xb8u)
#define VEC_GD (RAM_LO + 0xbcu)
#define VEC_GD2 (RAM_LO + 0xc0u)
#define VEC_MISC (RAM_LO + 0xe0u)
#define AT_SYSINFO (RAM_LO + 0x3c00u)
#define AT_FONT (RAM_LO + 0x3b80u)
#define AT_FLASH (RAM_LO + 0x3d00u)
#define AT_GD (RAM_LO + 0x1000u)
#define AT_GD2 (RAM_LO + 0x10f0u)
#define AT_MISC (RAM_LO + 0x800u)

#define ROM_FONT 0xa0100020u /* the ROM font's address in the boot ROM */
#define SYSINFO_AT (RAM_LO + 0x68u) /* where the system-information call leaves the console's id and settings */

#define FLASH_BYTES 0x20000u
#define FACTORY 0x1a000u /* the factory partition: its first 5 bytes are the console's settings */
#define FLASH_ID 0x1a056u /* the console's 8-byte id */

#ifndef PORT_CONSOLE_COUNTRY
#define PORT_CONSOLE_COUNTRY 0x32 /* '2': Europe, when game.json names no "console" */
#endif
#ifndef PORT_CONSOLE_LANGUAGE
#define PORT_CONSOLE_LANGUAGE 1
#endif
#ifndef PORT_CONSOLE_BROADCAST
#define PORT_CONSOLE_BROADCAST 0x31
#endif

static const struct {
    u32 vector, at;
    const char *name;
} g_vec[] = {
    {VEC_SYSINFO, AT_SYSINFO, "system information"}, {VEC_FONT, AT_FONT, "ROM font"}, {VEC_FLASH, AT_FLASH, "flash"},
    {VEC_GD, AT_GD, "GD-ROM drive"}, {VEC_GD2, AT_GD2, "GD-ROM (second vector)"}, {VEC_MISC, AT_MISC, "misc"},
};
#define NVEC (sizeof g_vec / sizeof g_vec[0])

/* The flash partitions: {offset, size}, by partition number. */
static const u32 g_part[5][2] = {
    {FACTORY, 0x2000u}, {0x18000u, 0x2000u}, {0x1c000u, 0x4000u}, {0x10000u, 0x8000u}, {0x00000u, 0x10000u},
};
static u8 g_flash[FLASH_BYTES];
static int g_flash_set;

u8 *bios_ram(u32 addr, u32 bytes)
{
    u32 a = guest_fold(addr);
    u32 span = a - RAM_LO < RAM_BYTES ? RAM_BYTES - (a - RAM_LO) : guest_rf_stack_span(a);
    if (!span || bytes > span) return NULL;
    return (u8 *)(uintptr_t)a;
}

int bios_first(u32 vector, u32 selector)
{
    static u32 seen[64][2];
    static u32 n;
    for (u32 i = 0; i < n; i++)
        if (seen[i][0] == vector && seen[i][1] == selector) return 0;
    if (n < 64u) seen[n][0] = vector, seen[n][1] = selector, n++;
    return 1;
}

static void wr32(u32 addr, u32 v)
{
    u8 *p = bios_ram(addr, 4);
    if (p) memcpy(p, &v, 4);
}

static void flash_set(void)
{
    static const u8 id[8] = {0x50, 0x48, 0x41, 0x4e, 0x47, 0x52, 0x44, 0x01}; /* any fixed id: saves stay valid */
    if (g_flash_set) return;
    memset(g_flash, 0xff, sizeof g_flash);
    memset(g_flash + FACTORY, 0x30, 16);
    g_flash[FACTORY + 2] = (u8)PORT_CONSOLE_COUNTRY;
    g_flash[FACTORY + 3] = (u8)(0x30 + PORT_CONSOLE_LANGUAGE);
    g_flash[FACTORY + 4] = (u8)PORT_CONSOLE_BROADCAST;
    memcpy(g_flash + FLASH_ID, id, sizeof id);
    g_flash_set = 1;
}

void port_bios_init(void)
{
    for (u32 i = 0; i < NVEC; i++) wr32(g_vec[i].vector, g_vec[i].at);
    flash_set();
    port_log("bios: system-call vectors (RAM + b0..e0) set as the boot ROM leaves them; the port answers them\n");
}

static const char *vec_name(u32 at)
{
    for (u32 i = 0; i < NVEC; i++)
        if (g_vec[i].at == at) return g_vec[i].name;
    return NULL;
}

/* r7: 0 copy the id and settings to SYSINFO_AT, 2 an icon (none), 3 the id's address. */
static u32 sysinfo(const PortTcArgs *a)
{
    u8 *p;
    switch (a->r[3]) {
    case 0:
        if ((p = bios_ram(SYSINFO_AT, 13)) != NULL) {
            memcpy(p, g_flash + FLASH_ID, 8);
            memcpy(p + 8, g_flash + FACTORY, 5);
        }
        return 0;
    case 3:
        return SYSINFO_AT;
    default:
        return (u32)-1;
    }
}

/* r7: 0 partition info (r4 partition, r5 -> {offset, size}), 1 read (r4 offset, r5 buffer, r6 bytes), 2 write (the
 * same: bits only clear, as on the chip), 3 erase (r4 the partition's offset). Writes last for the run. */
static u32 flash(const PortTcArgs *a)
{
    u32 off = a->r[0], n = a->r[2];
    u8 *p;
    switch (a->r[3]) {
    case 0:
        if (off >= 5u || (p = bios_ram(a->r[1], 8)) == NULL) return (u32)-1;
        memcpy(p, g_part[off], 8);
        return 0;
    case 1:
    case 2:
        if (off >= FLASH_BYTES || n > FLASH_BYTES - off || (p = bios_ram(a->r[1], n)) == NULL) return (u32)-1;
        if (a->r[3] == 1)
            memcpy(p, g_flash + off, n);
        else
            for (u32 i = 0; i < n; i++) g_flash[off + i] &= p[i];
        return a->r[3] == 1 ? 0 : n;
    case 3:
        for (u32 i = 0; i < 5u; i++)
            if (g_part[i][0] == off) {
                memset(g_flash + off, 0xff, g_part[i][1]);
                return 0;
            }
        return (u32)-1;
    default:
        return (u32)-1;
    }
}

int port_bios_call(u32 target, const PortTcArgs *a, PortTcRet *o)
{
    u32 at = guest_fold(target), sel, r0 = 0;
    const char *name = vec_name(at);
    if (!name) return 0;
    sel = at == AT_FONT ? a->rlo[1] : at == AT_MISC ? a->r[0] : at == AT_GD ? a->r[2] << 8 | (a->r[3] & 0xffu) : a->r[3];
    if (bios_first(at, sel))
        port_log("bios: first %s call, selector %x (r4..r7 %08x %08x %08x %08x)\n", name, sel, a->r[0], a->r[1], a->r[2],
                 a->r[3]);
    switch (at) {
    case AT_SYSINFO: r0 = sysinfo(a); break;
    case AT_FONT: r0 = sel == 0 ? ROM_FONT : 0; break; /* 1 lock, 2 unlock: always granted */
    case AT_FLASH: r0 = flash(a); break;
    case AT_GD: r0 = bios_gd(a); break;
    default: r0 = 0; break; /* the second GD-ROM vector and misc (initialise, set a vector): nothing to do */
    }
    o->r0 = r0;
    o->fr0 = 0.0f;
    return 1;
}
