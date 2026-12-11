/* The kernel's file exports over the disc (xbp_disc.c): names are ANSI object names ("\Device\CdRom0\media\x",
 * "\??\D:\x", "D:\x", or relative to an open directory), drive letters the title links (IoCreateSymbolicLink) resolve
 * first, and D: is the disc. Reads are synchronous; the hard disk's paths and handles go to xbp_kernel_hdd.c, and
 * the run's report lists the first paths that were not found.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime's file exports (the Xbox 360 kernel's, over an STFS or a folder);
 * the original Xbox's object names, structures and ordinals differ. */
#include <windows.h>
#include <ctype.h>
#include <stdlib.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

#define LINKS 32u
static char s_link[LINKS][64], s_target[LINKS][120];
static u32 s_nlinks, s_opens, s_misses;
static char s_missed[8][120];

static void resolve(const char *in, u32 root, char *out, u32 cap)
{
    char p[300];
    int drive = in[0] && in[1] == ':';
    XbpObj *d = root && !drive ? xbp_obj(root) : NULL;
    sprintf_s(p, sizeof p, "%s%s%s", drive ? "\\??\\" : d ? d->name : "", d && *in != '\\' ? "\\" : "", in);
    for (char *q = p; *q; q++)
        if (*q == '/') *q = '\\';
    for (u32 i = 0; i < s_nlinks; i++) {
        size_t n = strlen(s_link[i]);
        if (!_strnicmp(p, s_link[i], n) && (p[n] == '\\' || !p[n])) {
            sprintf_s(out, cap, "%s%s", s_target[i], p + n);
            return;
        }
    }
    if (!_strnicmp(p, "\\??\\D:", 6)) sprintf_s(out, cap, "\\Device\\CdRom0%s", p + 6);
    else strcpy_s(out, cap, p);
}

static u32 k_full_info(XbCpu *c)
{
    char name[260], full[300];
    XbpDiscEnt e;
    u32 attrs = KARG(0), info = KARG(1);
    if (!xbp_ram(attrs, 8u) || !xbp_ram(info, 56u)) return 0xC000000Du;
    xbp_astr(rd32(attrs + 4u), name, sizeof name);
    resolve(name, rd32(attrs), full, sizeof full);
    if (xbp_trace_files()) port_log("file: query full attributes %s\n", full);
    if (xbp_hdd_path(full)) return xbp_hdd_full_info(full, info);
    if (_strnicmp(full, "\\Device\\CdRom0", 14) || !xbp_disc_find(full + 14, &e)) return 0xC0000034u;
    memset(xbp_ram(info, 56u), 0, 56u);
    wr32(info + 32u, (e.size + 2047u) & ~2047u), wr32(info + 40u, e.size);
    wr32(info + 48u, e.dir ? 0x10u : 0x80u);
    return 0;
}

static u32 open_path(u32 ph, u32 attrs, u32 iosb, u32 disp, u32 opts)
{
    char name[260], full[300];
    XbpDiscEnt e;
    u32 h;
    xbp_astr(rd32(attrs + 4u), name, sizeof name);
    resolve(name, rd32(attrs), full, sizeof full);
    if (xbp_hdd_path(full)) {
        u32 st = xbp_hdd_open(full, ph, iosb, disp, opts);
        if (st && st != 0xC0000035u) port_log("file: %s answers %08x\n", full, st);
        return st;
    }
    s_opens++;
    if (xbp_trace_files()) port_log("file: open %s (options %08x)\n", full, opts);
    if (_strnicmp(full, "\\Device\\CdRom0", 14) || !xbp_disc_find(full + 14, &e)) {
        if (s_misses < 8u) strcpy_s(s_missed[s_misses], sizeof s_missed[0], full);
        s_misses++;
        port_log("file: %s not found%s\n", full, disp != 1u ? " (create)" : "");
        if (iosb) wr32(iosb, 0xC000003Au), wr32(iosb + 4u, 0);
        return 0xC000003Au; /* STATUS_OBJECT_PATH_NOT_FOUND */
    }
    h = xbp_obj_new(e.dir ? XBP_OBJ_DIR : XBP_OBJ_FILE, 0);
    xbp_obj(h)->a = e.sector, xbp_obj(h)->b = e.size, xbp_obj(h)->c = 0, xbp_obj(h)->d = e.dir;
    xbp_obj(h)->open_options = opts;
    strcpy_s(xbp_obj(h)->name, sizeof xbp_obj(h)->name, full);
    wr32(ph, h);
    if (iosb) wr32(iosb, 0), wr32(iosb + 4u, 1); /* FILE_OPENED */
    return 0;
}

static u32 k_create_file(XbCpu *c) { return open_path(KARG(0), KARG(2), KARG(3), KARG(7), KARG(8)); }
static u32 k_open_file(XbCpu *c) { return open_path(KARG(0), KARG(2), KARG(3), 1, KARG(5)); }

static int hdd(XbCpu *c, u32 *r, int what)
{
    XbpObj *o = xbp_obj(KARG(0));
    if (!o || o->type != XBP_OBJ_HFILE) return 0;
    *r = what == 0 ? xbp_hdd_rw(c, o, 0) : what == 1 ? xbp_hdd_rw(c, o, 1) : what == 2 ? xbp_hdd_query(c, o)
       : what == 3 ? xbp_hdd_set(c, o) : what == 4 ? xbp_hdd_list(c, o) : xbp_hdd_volume(c);
    return 1;
}

static u32 k_write_file(XbCpu *c)
{
    u32 r;
    return hdd(c, &r, 1) ? r : 0xC0000022u; /* the disc is read only */
}

static int match(const char *m, const char *s) /* a file mask: * and ? as on the console, case blind */
{
    if (!*m) return !*s;
    if (*m == '*') return match(m + 1, s) || (*s && match(m, s + 1));
    return *s && (*m == '?' || tolower((u8)*m) == tolower((u8)*s)) && match(m + 1, s + 1);
}

/* NtQueryDirectoryFile(h, event, apc, ctx, iosb, info, len, class, mask, restart) on a disc folder: one
 * FILE_DIRECTORY_INFORMATION per call, the folder's cursor in the handle (c), its mask kept per handle */
static u32 k_list(XbCpu *c)
{
    static char masks[16][64];
    XbpObj *o = xbp_obj(KARG(0));
    u32 r, iosb = KARG(4), info = KARG(5), len = KARG(6), nl;
    char name[256], *mask = masks[KARG(0) % 16u];
    XbpDiscEnt e;
    if (hdd(c, &r, 4)) return r;
    if (!o || o->type != XBP_OBJ_DIR) return 0xC0000008u;
    if (KARG(8)) xbp_astr(KARG(8), mask, 64);
    if (KARG(9) || KARG(8)) o->c = 0;
    for (;;) {
        if (!xbp_disc_entry(&(XbpDiscEnt){o->a, o->b, 1}, o->c, name, sizeof name, &e)) {
            r = o->c ? 0x80000006u : 0xC000000Fu; /* NO_MORE_FILES, NO_SUCH_FILE */
            wr32(iosb, r), wr32(iosb + 4u, 0);
            return r;
        }
        o->c++;
        if (!mask[0] || match(mask, name)) break;
    }
    nl = (u32)strlen(name);
    if (len < 64u + nl) return wr32(iosb, 0x80000005u), 0x80000005u; /* BUFFER_OVERFLOW */
    for (u32 i = 0; i < 64u; i += 4u) wr32(info + i, 0);
    wr32(info + 40u, e.size), wr32(info + 48u, (e.size + 2047u) & ~2047u);
    wr32(info + 56u, e.dir ? 0x10u : 0x81u), wr32(info + 60u, nl); /* directory, or read only and normal */
    for (u32 i = 0; i < nl; i++) wr8(info + 64u + i, (u8)name[i]);
    wr32(iosb, 0), wr32(iosb + 4u, 64u + nl);
    return 0;
}

static u32 k_read_file(XbCpu *c)
{
    XbpObj *o = xbp_obj(KARG(0));
    u32 result;
    if (hdd(c, &result, 0)) return result;
    if (!o || o->type != XBP_OBJ_FILE) return 0xC0000008u;
    return xbp_disc_io_read(c, o);
}

static u32 k_query_info(XbCpu *c)
{
    XbpObj *o = xbp_obj(KARG(0));
    u32 iosb = KARG(1), info = KARG(2), len = KARG(3), cls = KARG(4), n = 0;
    if (hdd(c, &n, 2)) return n;
    if (!o) return 0xC0000008u;
    for (u32 i = 0; i < len && i < 64u; i += 4u) wr32(info + i, 0);
    if (cls == 5u) { /* FileStandardInformation */
        wr32(info, (o->b + 2047u) & ~2047u), wr32(info + 8u, o->b), wr32(info + 16u, 1), wr8(info + 21u, (u8)o->d), n = 24;
    } else if (cls == 14u) { /* FilePositionInformation */
        wr32(info, o->c), n = 8;
    } else if (cls == 34u) { /* FileNetworkOpenInformation */
        wr32(info + 32u, (o->b + 2047u) & ~2047u), wr32(info + 40u, o->b), wr32(info + 48u, o->d ? 0x10u : 0x80u), n = 56;
    } else {
        port_log("file: information class %u not answered\n", cls);
        return 0xC0000003u; /* STATUS_INVALID_INFO_CLASS */
    }
    wr32(iosb, 0), wr32(iosb + 4u, n);
    return 0;
}

/* FileRenameInformation: ReplaceIfExists, RootDirectory, ANSI_STRING. */
static u32 k_rename(XbCpu *c, XbpObj *o)
{
    u32 info = KARG(2), st = 0xC000000Du; /* STATUS_INVALID_PARAMETER */
    char name[120], full[300];
    if (o->type != XBP_OBJ_HFILE) st = 0xC0000022u;
    else if (KARG(3) >= 16u && xbp_ram(info, 16u)) {
        u32 root = rd32(info + 4u), len = rd16(info + 8u);
        XbpObj *dir = root ? xbp_obj(root) : NULL;
        if (len && len < sizeof name && xbp_ram(rd32(info + 12u), len) &&
            xbp_astr(info + 8u, name, sizeof name) == (int)len && strlen(name) == len &&
            (!root || root == 0xFFFFFFFDu || (dir && dir->type == XBP_OBJ_HFILE && dir->d))) {
            for (char *q = name; *q; q++)
                if (*q == '/') *q = '\\';
            if (!root && name[0] != '\\' && name[1] != ':') {
                const char *sep = strrchr(o->name, '\\');
                if (!sep) goto done;
                sprintf_s(full, sizeof full, "%.*s%s", (int)(sep + 1 - o->name), o->name, name);
            } else {
                /* XAPI uses the DOS devices directory as the root of a drive path. */
                resolve(name, root, full, sizeof full);
            }
            return xbp_hdd_rename(o, full, KARG(1), rd8(info) != 0);
        }
    }
done:
    if (KARG(1)) wr32(KARG(1), st), wr32(KARG(1) + 4u, 0);
    return st;
}

static u32 k_set_info(XbCpu *c)
{
    XbpObj *o = xbp_obj(KARG(0));
    u32 r;
    if (o && KARG(4) == 10u) return k_rename(c, o);
    if (hdd(c, &r, 3)) return r;
    if (!o) return 0xC0000008u;
    if (KARG(4) == 14u) o->c = rd32(KARG(2));
    wr32(KARG(1), 0), wr32(KARG(1) + 4u, 0);
    return 0;
}

static u32 k_volume_info(XbCpu *c)
{
    u32 info = KARG(2), r;
    if (hdd(c, &r, 5)) return r;
    if (KARG(4) != 3u) return 0xC0000003u;
    wr32(info, 0x00400000u), wr32(info + 4u, 0), wr32(info + 8u, 0x00100000u), wr32(info + 12u, 0);
    wr32(info + 16u, 1), wr32(info + 20u, 2048);
    wr32(KARG(1), 0), wr32(KARG(1) + 4u, 24);
    return 0;
}

static u32 k_link(XbCpu *c)
{
    if (s_nlinks >= LINKS) return 0xC0000017u;
    xbp_astr(KARG(0), s_link[s_nlinks], sizeof s_link[0]);
    xbp_astr(KARG(1), s_target[s_nlinks], sizeof s_target[0]);
    port_log("link %s -> %s\n", s_link[s_nlinks], s_target[s_nlinks]);
    s_nlinks++;
    return 0;
}

static u32 k_open_link(XbCpu *c)
{
    char name[120];
    xbp_astr(rd32(KARG(1) + 4u), name, sizeof name);
    for (u32 i = 0; i < s_nlinks; i++)
        if (!_stricmp(name, s_link[i])) {
            u32 h = xbp_obj_new(XBP_OBJ_LINK, 0);
            xbp_obj(h)->a = i;
            wr32(KARG(0), h);
            return 0;
        }
    return 0xC0000034u; /* STATUS_OBJECT_NAME_NOT_FOUND */
}

static u32 k_query_link(XbCpu *c)
{
    XbpObj *o = xbp_obj(KARG(0));
    u32 s = KARG(1), n, cap;
    if (!o || o->type != XBP_OBJ_LINK) return 0xC0000008u;
    n = (u32)strlen(s_target[o->a]), cap = rd16(s + 2u);
    if (KARG(2)) wr32(KARG(2), n);
    if (cap < n) return 0xC0000023u; /* STATUS_BUFFER_TOO_SMALL */
    for (u32 i = 0; i < n; i++) wr8(rd32(s + 4u) + i, (u8)s_target[o->a][i]);
    wr16(s, n);
    return 0;
}

/* SCSI_PASS_THROUGH_DIRECT (+0x0C length, +0x14 data, +0x1C the CDB) to the DVD drive: MODE SENSE of page 0x3E, the
 * Xbox authentication page, answers an authenticated disc in its game partition (XapiVerifyMediaInDrive boots to the
 * dashboard otherwise: PartitionArea, CDFValid and Authentication all set); every other command answers zeros. */
static u32 scsi(u32 sptd, u32 iosb)
{
    u32 len = rd32(sptd + 0x0Cu), buf = rd32(sptd + 0x14u), op = rd8(sptd + 0x1Cu), page = rd8(sptd + 0x1Eu) & 0x3Fu;
    for (u32 k = 0; buf && k < len && k < 0x10000u; k++) wr8(buf + k, 0);
    if (op == 0x5Au && page == 0x3Eu && buf && len >= 13u) {
        wr8(buf + 1u, (u8)(len - 2u)), wr8(buf + 8u, 0x3Eu), wr8(buf + 9u, (u8)(len - 10u));
        wr8(buf + 10u, 1u), wr8(buf + 11u, 1u), wr8(buf + 12u, 1u);
    }
    wr8(sptd + 2u, 0);
    if (iosb) wr32(iosb, 0), wr32(iosb + 4u, len);
    return 0;
}

/* NtDeviceIoControlFile(h, event, apc, ctx, iosb, code, in, in_len, out, out_len) on the disc: the tray is closed and
 * the disc is there (CHECK_VERIFY), its geometry is 2048-byte sectors, and the DVD security pass-through succeeds. */
static u32 k_ioctl(XbCpu *c)
{
    static u32 seen[16], nseen;
    u32 code = KARG(5), out = KARG(8), out_len = KARG(9), iosb = KARG(4), info = 0, i;
    XbpObj *o = xbp_obj(KARG(0));
    if (o && o->type == XBP_OBJ_HFILE) return xbp_hdd_ioctl(c, o);
    for (i = 0; i < nseen && seen[i] != code; i++) {}
    if (i == nseen && nseen < 16u) seen[nseen++] = code, port_log("file: device control %08x (out %u bytes)\n", code, out_len);
    if (code == 0x4D014u) return scsi(KARG(6), iosb);
    if ((code == 0x2404Cu || code == 0x70000u) && out && out_len >= 24u) { /* GET_DRIVE_GEOMETRY: DISK_GEOMETRY */
        wr32(out, xbp_disc_sectors()), wr32(out + 4u, 0), wr32(out + 8u, 0x0Bu);
        wr32(out + 12u, 1u), wr32(out + 16u, 1u), wr32(out + 20u, 2048u), info = 24u;
    } else if (out && out_len) {
        for (u32 k = 0; k < out_len && k < 0x1000u; k++) wr8(out + k, 0);
    }
    if (iosb) wr32(iosb, 0), wr32(iosb + 4u, info);
    return 0;
}

/* IoCreateDevice(DriverObject, DeviceExtensionSize, DeviceName, DeviceType, Exclusive, *DeviceObject): a zeroed
 * DEVICE_OBJECT (0x50 bytes: Type 3, Size, DriverObject at 8, DeviceExtension at 0x18, DeviceType at 0x1C, StackSize
 * at 0x1E) with its extension after it. XAPI's USB drivers make theirs; nothing is attached behind them. */
static u32 k_create_device(XbCpu *c)
{
    u32 ext = KARG(1), p = xbp_alloc(0x50u + ext, 0x1000u, 0, XBP_KRES, 1), d;
    if (p == 0xFFFFFFFFu) return 0xC000009Au; /* STATUS_INSUFFICIENT_RESOURCES */
    d = XBP_KSEG | p;
    for (u32 k = 0; k < 0x50u + ext; k++) wr8(d + k, 0);
    wr16(d, 3u), wr16(d + 2u, 0x50u), wr32(d + 8u, KARG(0)), wr32(d + 0x18u, ext ? d + 0x50u : 0);
    wr8(d + 0x1Cu, (u8)KARG(3)), wr8(d + 0x1Eu, 1u), wr32(d + 0x20u, 512u);
    wr32(KARG(5), d);
    return 0;
}

static u32 k_no_more(XbCpu *c) { (void)c; return 0x80000006u; }          /* STATUS_NO_MORE_FILES */
static u32 k_bad_request(XbCpu *c) { (void)c; return 0xC0000010u; }      /* STATUS_INVALID_DEVICE_REQUEST */
static u32 k_not_found(XbCpu *c) { (void)c; return 0xC0000034u; }
static u32 k_zero(XbCpu *c) { (void)c; return 0; }

void xbp_kio_register(void)
{
    static const struct { u16 o; XbpK h; } k[] = {
        {65, k_create_device}, {67, k_link}, {68, k_zero}, {190, k_create_file}, {196, k_ioctl}, {198, k_zero}, {200, k_bad_request},
        {202, k_open_file}, {203, k_open_link}, {207, k_list}, {210, k_full_info}, {211, k_query_info}, {215, k_query_link},
        {218, k_volume_info}, {219, k_read_file}, {226, k_set_info}, {236, k_write_file}, {243, k_not_found}};
    for (u32 i = 0; i < sizeof k / sizeof k[0]; i++) xbp_k_set(k[i].o, k[i].h);
}

void xbp_kio_report(void)
{
    u32 reads;
    u64 bytes;
    xbp_disc_io_counts(&reads, &bytes);
    xbp_hdd_report();
    port_log("files: %u opens, %u not found, %u reads, %llu bytes\n", s_opens, s_misses, reads, (unsigned long long)bytes);
    for (u32 i = 0; i < s_misses && i < 8u; i++) port_log("  not found: %s\n", s_missed[i]);
}
