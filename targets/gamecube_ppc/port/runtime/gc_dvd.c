/* The disc: the image file, the drive interface's registers (0xcc006000) and the boot the IPL and the apploader do.
 *
 * A drive command runs when DICR's TSTART is written. A read (0xa8) takes the drive's time on the time base, as on the
 * console: a seek when it does not follow the last read, then the transfer at the CAV rate of its radius (read_time).
 * When that time has passed (gc_dvd_update, from VI's poll) the image's bytes land at DIMAR, TSTART clears and the
 * transfer-complete cause is set, PI's DI cause raised a little later (gc_irq_raise_later). Other commands complete
 * at once. A game's own timing can depend on it: Skies' intro event raced a model load against a script timer and
 * stalled when every read finished at once. The SDK's DVD library runs translated over this.
 *
 * Nearest existing: targets/gamecube_ppc/tools/gcdisc.py (reads the same ISO/CISO layout offline: header, DOL, FST). */
#include <windows.h>
#include <string.h>
#include <math.h>
#include "gc.h"
#include "base.h"

static HANDLE s_iso = INVALID_HANDLE_VALUE;
static u8 s_header[0x440];
static u32 s_reads, s_cmds, s_unknown;
static u64 s_bytes, s_wait_tb;
static struct { int busy; u64 off, due, end; u32 mar, count; } s_rd; /* the read in flight; end: where the last one stopped */

enum { CISO_HEADER = 0x8000, CISO_BLOCKS = CISO_HEADER - 8 };
static u32 s_ciso_block, s_ciso_count;
static u64 s_ciso_offsets[CISO_BLOCKS];

static u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }

static u32 read_image(u64 offset, void *dst, u32 len)
{
    OVERLAPPED ov;
    DWORD got = 0;
    memset(&ov, 0, sizeof ov);
    ov.Offset = (DWORD)offset;
    ov.OffsetHigh = (DWORD)(offset >> 32);
    if (!ReadFile(s_iso, dst, len, &got, &ov)) got = 0;
    if (got < len) memset((u8 *)dst + got, 0, len - got);
    return got;
}

static int read_ciso_header(void)
{
    u8 header[CISO_HEADER];
    u64 offset = CISO_HEADER;
    if (read_image(0, header, sizeof header) != sizeof header) return 0;
    s_ciso_block = (u32)header[4] | (u32)header[5] << 8 | (u32)header[6] << 16 | (u32)header[7] << 24;
    if (s_ciso_block < 0x800u || (s_ciso_block & (s_ciso_block - 1))) return 0;
    for (u32 i = 0; i < CISO_BLOCKS; i++) {
        if (header[8 + i] > 1) return 0;
        if (!header[8 + i]) continue;
        s_ciso_offsets[i] = offset;
        offset += s_ciso_block;
        s_ciso_count = i + 1;
    }
    return s_ciso_count != 0;
}

int gc_dvd_read(u64 offset, void *dst, u32 len)
{
    u8 *out = dst;
    if (!s_ciso_block) return read_image(offset, dst, len) == len;
    u64 disc_size = (u64)s_ciso_count * s_ciso_block;
    if (offset > disc_size || len > disc_size - offset) {
        memset(dst, 0, len);
        return 0;
    }
    while (len) {
        u32 block = (u32)(offset / s_ciso_block);
        u32 within = (u32)(offset % s_ciso_block);
        u32 count = s_ciso_block - within;
        if (count > len) count = len;
        if (s_ciso_offsets[block]) {
            u32 got = read_image(s_ciso_offsets[block] + within, out, count);
            if (got < count && block + 1 != s_ciso_count) {
                memset(out + count, 0, len - count);
                return 0;
            }
        } else {
            memset(out, 0, count);
        }
        offset += count;
        out += count;
        len -= count;
    }
    return 1;
}

int gc_dvd_open(const char *iso)
{
    s_iso = CreateFileA(iso, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (s_iso == INVALID_HANDLE_VALUE) return 0;
    s_ciso_block = s_ciso_count = 0;
    memset(s_ciso_offsets, 0, sizeof s_ciso_offsets);
    if (read_image(0, s_header, sizeof s_header) != sizeof s_header) goto invalid;
    if (!memcmp(s_header, "CISO", 4) && (!read_ciso_header() || !gc_dvd_read(0, s_header, sizeof s_header))) goto invalid;
    if (be32(s_header + 0x1C) != 0xC2339F3Du) goto invalid;
    return 1;

invalid:
    CloseHandle(s_iso);
    s_iso = INVALID_HANDLE_VALUE;
    return 0;
}

const u8 *gc_disc_header(void) { return s_header; }

static int load(u32 addr, u64 off, u32 len)
{
    u8 *p = gc_ram(addr, len);
    if (!p || !gc_dvd_read(off, p, len)) return 0;
    gc_mem_dma(addr, len, "dvd load");
    return 1;
}

int gc_dvd_boot(void)
{
    u8 dol[0x100];
    u32 dol_off = be32(s_header + 0x420), fst_off = be32(s_header + 0x424), fst_size = be32(s_header + 0x428);
    u32 fst_max = be32(s_header + 0x42C), fst_addr, bi2;
    if (!gc_dvd_read(dol_off, dol, sizeof dol)) return 0;
    for (u32 k = 0; k < 18; k++) {
        u32 off = be32(dol + 4 * k), addr = be32(dol + 0x48 + 4 * k), size = be32(dol + 0x90 + 4 * k);
        if (size && !load(addr, (u64)dol_off + off, size)) return 0;
    }
    if (be32(dol + 0xE0) != gc_entry) {
        port_log("boot: the disc's DOL enters at %08x, the build's at %08x: another build of the game\n", be32(dol + 0xE0), gc_entry);
        return 0;
    }
    memcpy(gc_ram(0x80000000u, 0x20), s_header, 0x20); /* the disc ID, as the IPL leaves it */
    fst_addr = (0x81800000u - fst_max) & ~0x1Fu;
    bi2 = fst_addr - 0x2000u;
    if (!load(fst_addr, fst_off, fst_size) || !load(bi2, 0x440u, 0x2000u)) return 0;
    gc_boot_block(fst_addr, fst_max, bi2, bi2);
    port_log("boot: %.6s, DOL at %08x enters %08x; FST %u bytes at %08x, bi2 at %08x\n", (const char *)s_header, dol_off, gc_entry,
             fst_size, fst_addr, bi2);
    return 1;
}

/* The drive's time for a read of len bytes at off, in time-base ticks: 0.3 ms of command, a seek unless it follows the
 * last read (40 ms plus up to 80 ms with the square root of the distance across the 1.46 GB disc), and the transfer
 * at the constant angular rate, 2.0 MB/s at the inner edge rising to 3.1 MB/s at the outer (the radius grows with the
 * square root of the offset). The figures are the console drive's published ones, near Dolphin's model. */
static u64 read_time(u64 off, u32 len)
{
    const double disc = 1459978240.0, tb = (double)GC_TB_HZ;
    double t = 0.0003, frac = (double)off / disc;
    if (frac > 1.0) frac = 1.0;
    if (off != s_rd.end) {
        double d = (double)(off > s_rd.end ? off - s_rd.end : s_rd.end - off) / disc;
        t += 0.040 + 0.080 * sqrt(d > 1.0 ? 1.0 : d);
    }
    t += (double)len / ((2.0 + 1.1 * sqrt(frac)) * 1048576.0);
    return (u64)(t * tb);
}

static void complete(void)
{
    gc_reg_set(0x601Cu, gc_reg(0x601Cu, 4) & ~1u, 4);
    gc_reg_set(0x6000u, gc_reg(0x6000u, 4) | 0x10u, 4); /* TCINT */
    if (gc_reg(0x6000u, 4) & 0x08u) gc_irq_raise_later(GC_PI_DI);
}

/* The read in flight lands when its time has passed */
void gc_dvd_update(void)
{
    u8 *p;
    if (!s_rd.busy || (s64)(gc_timebase() - s_rd.due) < 0) return;
    s_rd.busy = 0;
    p = gc_ram(s_rd.mar, s_rd.count);
    if (p) gc_dvd_read(s_rd.off, p, s_rd.count), gc_mem_dma(s_rd.mar, s_rd.count, "dvd read");
    gc_reg_set(0x6014u, s_rd.mar + s_rd.count, 4);
    gc_reg_set(0x6018u, 0, 4);
    complete();
}

static void command(void)
{
    u32 c0 = gc_reg(0x6008u, 4), off = gc_reg(0x600Cu, 4), n = gc_reg(0x6010u, 4);
    u32 mar = gc_reg(0x6014u, 4), len = gc_reg(0x6018u, 4);
    s_cmds++;
    switch (c0 >> 24) {
    case 0xA8: { /* read: offset in words, the length in bytes, into DIMAR, when the drive's time has passed */
        u32 count = len < n || !n ? len : n;
        u64 t = read_time((u64)off << 2, count);
        if (s_reads < 24) port_log("dvd read %09llx +%x -> %08x\n", (unsigned long long)off << 2, count, mar);
        s_reads++;
        s_bytes += count;
        s_wait_tb += t;
        s_rd.busy = 1, s_rd.off = (u64)off << 2, s_rd.mar = mar, s_rd.count = count;
        s_rd.due = gc_timebase() + t, s_rd.end = s_rd.off + count;
        return;
    }
    case 0x12: { /* inquiry: the drive's identity (32 bytes) */
        u8 *p = gc_ram(mar, 0x20);
        if (p) memset(p, 0, 0x20), p[2] = 0x20, p[3] = 0x02, p[5] = 0x01;
        gc_reg_set(0x6018u, 0, 4);
        break;
    }
    case 0xAB: case 0xE1: case 0xE3: case 0xE4: break; /* seek, audio streaming, motor: nothing to do */
    case 0xE0: case 0xE2: gc_reg_set(0x6020u, 0, 4); break; /* the error and audio status: none */
    default:
        if (s_unknown++ < 8) port_log("dvd: command %08x not answered\n", c0);
        break;
    }
    complete();
}

int gc_di_write(u32 off, u32 v, int size)
{
    if (off == 0x6000u && size == 4) { /* DISR: the cause bits are acknowledged by writing them */
        u32 s;
        gc_reg_set(off, (gc_reg(off, 4) & ~(v & 0x54u) & 0x54u) | (v & 0x2Bu), 4);
        s = gc_reg(off, 4);
        gc_irq_level(GC_PI_DI, ((s >> 1) & s & 0x2Au) != 0); /* DEINT, TCINT, BRKINT each with its mask */
        return 1;
    }
    if (off == 0x6004u && size == 4) { /* DICVR: the cover stays closed */
        gc_reg_set(off, (gc_reg(off, 4) & ~(v & 4u) & 4u) | (v & 2u), 4);
        return 1;
    }
    gc_reg_set(off, v, size);
    if (off == 0x601Cu && (v & 1u)) command();
    return 1;
}

int gc_di_read(u32 off, int size, u32 *v)
{
    (void)off, (void)size, (void)v;
    return 0;
}

void gc_dvd_report(void)
{
    port_log("dvd: %u commands, %u reads, %llu bytes, %.1f s of drive time\n", s_cmds, s_reads, (unsigned long long)s_bytes,
             (double)s_wait_tb / GC_TB_HZ);
}
