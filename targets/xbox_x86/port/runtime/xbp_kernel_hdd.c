/* The Xbox hard disk over a host folder: "\Device\Harddisk0\partitionN\x" is <hdd>\partitionN\x, where <hdd> is the
 * "hdd" folder beside the run's log (partition1 is E:, the title's saves and data; 2 is C:; 3 to 5 are the X:, Y: and
 * Z: caches). Files and folders are real host ones, so a save outlives the run; the volume answers the console's
 * 16 KB clusters (XapiValidateDiskPartition checks them). A partition opened without a path is its raw device, a
 * host file <hdd>\partitionN.raw that reads zeros past its end (partition0 holds the cache partitions' table that
 * XMountUtilityDrive reads and writes; a cache partition is formatted through it). xbp_kernel_io.c sends a path or an
 * object here when it is on the hard disk.
 *
 * Nearest existing: runtime/xbp_kernel_io.c (the disc, read only, from the ISO's XDVDFS) - the hard disk is written,
 * created and listed, so it keeps host handles and its own table. */
#include <windows.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

#define SLOTS 256u
static HANDLE s_file[SLOTS], s_find[SLOTS];
static u8 s_delete[SLOTS];
static char s_root[MAX_PATH], s_mask[SLOTS][64];
static u32 s_opens, s_creates, s_writes;
static u64 s_written;

static const char k_prefix[] = "\\Device\\Harddisk0\\partition";

int xbp_hdd_path(const char *full) { return !_strnicmp(full, k_prefix, sizeof k_prefix - 1u); }

static void host(const char *full, char *out, u32 cap)
{
    if (!s_root[0]) {
        const char *log = port_log_path(), *cut = strrchr(log, '\\'), *cut2 = strrchr(log, '/');
        size_t n = cut2 > cut ? (size_t)(cut2 - log) : cut ? (size_t)(cut - log) : 0;
        sprintf_s(s_root, sizeof s_root, "%.*s%shdd", (int)n, log, n ? "\\" : "");
        CreateDirectoryA(s_root, NULL);
    }
    sprintf_s(out, cap, "%s\\partition%c", s_root, full[sizeof k_prefix - 1u]);
    CreateDirectoryA(out, NULL);
    sprintf_s(out, cap, "%s\\partition%s", s_root, full + sizeof k_prefix - 1u);
    for (char *q = out; *q; q++)
        if (*q == '/') *q = '\\';
}

static u32 status(DWORD e)
{
    if (e == ERROR_FILE_NOT_FOUND) return 0xC0000034u;                      /* OBJECT_NAME_NOT_FOUND */
    if (e == ERROR_PATH_NOT_FOUND) return 0xC000003Au;                      /* OBJECT_PATH_NOT_FOUND */
    if (e == ERROR_FILE_EXISTS || e == ERROR_ALREADY_EXISTS) return 0xC0000035u; /* OBJECT_NAME_COLLISION */
    if (e == ERROR_ACCESS_DENIED || e == ERROR_SHARING_VIOLATION) return 0xC0000022u;
    if (e == ERROR_DIR_NOT_EMPTY) return 0xC0000101u;
    return 0xC0000001u;
}

static u32 fail(u32 iosb, u32 st)
{
    if (iosb) wr32(iosb, st), wr32(iosb + 4u, 0);
    return st;
}

/* NtCreateFile / NtOpenFile: disposition 0 supersede, 1 open, 2 create, 3 open-if, 4 overwrite, 5 overwrite-if;
 * option 1 a directory, 0x40 not a directory. */
u32 xbp_hdd_open(const char *full, u32 ph, u32 iosb, u32 disp, u32 opts)
{
    static const DWORD how[6] = {CREATE_ALWAYS, OPEN_EXISTING, CREATE_NEW, OPEN_ALWAYS, TRUNCATE_EXISTING, CREATE_ALWAYS};
    char p[MAX_PATH + 64];
    DWORD at;
    u32 h, slot, info = 1u; /* FILE_OPENED */
    HANDLE f = INVALID_HANDLE_VALUE;
    host(full, p, sizeof p);
    at = GetFileAttributesA(p);
    s_opens++;
    if (!full[sizeof k_prefix] && full[sizeof k_prefix - 1u]) { /* "...partitionN": the raw device */
        strcat_s(p, sizeof p, ".raw");
        at = INVALID_FILE_ATTRIBUTES, disp = 3u, opts = 0x40u;
    }
    for (slot = 1; slot < SLOTS && (s_file[slot] || s_find[slot] || s_mask[slot][0]); slot++) {}
    if (slot == SLOTS) xbp_stop("files", "more than 255 hard disk files open", 0);
    if (disp > 5u) return fail(iosb, 0xC000000Du);
    if ((opts & 1u) || (at != INVALID_FILE_ATTRIBUTES && (at & FILE_ATTRIBUTE_DIRECTORY) && !(opts & 0x40u))) {
        if (at == INVALID_FILE_ATTRIBUTES) {
            if (disp != 2u && disp != 3u) return fail(iosb, status(GetLastError()));
            if (!CreateDirectoryA(p, NULL)) return fail(iosb, status(GetLastError()));
            info = 2u, s_creates++;
        } else if (!(at & FILE_ATTRIBUTE_DIRECTORY)) {
            return fail(iosb, 0xC0000103u); /* NOT_A_DIRECTORY */
        } else if (disp == 2u) {
            return fail(iosb, 0xC0000035u);
        }
        strcpy_s(s_mask[slot], sizeof s_mask[0], "*");
    } else {
        if (at != INVALID_FILE_ATTRIBUTES && (at & FILE_ATTRIBUTE_DIRECTORY)) return fail(iosb, 0xC00000BAu); /* IS_A_DIR */
        f = CreateFileA(p, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
                        how[disp], FILE_ATTRIBUTE_NORMAL, NULL);
        if (f == INVALID_HANDLE_VALUE) return fail(iosb, status(GetLastError()));
        if (at == INVALID_FILE_ATTRIBUTES) info = 2u, s_creates++;
        else if (disp == 0u || disp == 4u || disp == 5u) info = 3u;
        s_file[slot] = f;
    }
    h = xbp_obj_new(XBP_OBJ_HFILE, 0);
    xbp_obj(h)->a = slot, xbp_obj(h)->b = !full[sizeof k_prefix], xbp_obj(h)->c = 0, xbp_obj(h)->d = f == INVALID_HANDLE_VALUE;
    strcpy_s(xbp_obj(h)->name, sizeof xbp_obj(h)->name, full);
    wr32(ph, h);
    if (iosb) wr32(iosb, 0), wr32(iosb + 4u, info);
    return 0;
}

void xbp_hdd_close(XbpObj *o)
{
    u32 s = o->a < SLOTS ? o->a : 0;
    char p[MAX_PATH + 64];
    if (s_file[s]) CloseHandle(s_file[s]);
    if (s_find[s] && s_find[s] != INVALID_HANDLE_VALUE) FindClose(s_find[s]);
    if (s_delete[s]) {
        host(o->name, p, sizeof p);
        if (o->d) RemoveDirectoryA(p);
        else DeleteFileA(p);
    }
    s_file[s] = s_find[s] = NULL, s_delete[s] = 0, s_mask[s][0] = 0;
}

static u64 where(XbpObj *o, u32 poff)
{
    if (poff && rd32(poff + 4u) != 0xFFFFFFFFu) return (u64)rd32(poff) | (u64)rd32(poff + 4u) << 32;
    return o->c;
}

/* NtReadFile / NtWriteFile(h, event, apc, ctx, iosb, buffer, length, offset) */
u32 xbp_hdd_rw(XbCpu *c, XbpObj *o, int write)
{
    HANDLE f = s_file[o->a < SLOTS ? o->a : 0];
    u32 iosb = KARG(4), buf = KARG(5), len = KARG(6);
    u64 off = where(o, KARG(7));
    LARGE_INTEGER li;
    DWORD got = 0;
    u8 *mem = xbp_ram(buf, len);
    if (!f) return fail(iosb, 0xC0000010u);
    if (!mem && len) xbp_stop("fault", "a hard disk transfer outside guest RAM", buf);
    li.QuadPart = (LONGLONG)off;
    SetFilePointerEx(f, li, NULL, FILE_BEGIN);
    if (!(write ? WriteFile(f, mem, len, &got, NULL) : ReadFile(f, mem, len, &got, NULL))) return fail(iosb, status(GetLastError()));
    if (!write && o->b && got < len) memset(mem + got, 0, len - got), got = len; /* a raw partition: zeros */
    if (!write && !got && len) return fail(iosb, 0xC0000011u); /* END_OF_FILE */
    o->c = (u32)(off + got);
    if (write) s_writes++, s_written += got;
    if (KARG(1)) xbp_event_signal(KARG(1));
    wr32(iosb, 0), wr32(iosb + 4u, got);
    xbp_apc_io(c, iosb);
    return 0;
}

static void times(u32 at, const FILETIME *t3)
{
    for (u32 i = 0; i < 4u; i++) {
        const FILETIME *t = &t3[i < 3u ? i : 2u];
        wr32(at + 8u * i, t->dwLowDateTime), wr32(at + 8u * i + 4u, t->dwHighDateTime);
    }
}

static void full_info(u32 info, const WIN32_FILE_ATTRIBUTE_DATA *d)
{
    FILETIME t3[] = {d->ftCreationTime, d->ftLastAccessTime, d->ftLastWriteTime};
    u64 size = (u64)d->nFileSizeLow | (u64)d->nFileSizeHigh << 32;
    u64 alloc = (size + 0x3FFFu) & ~0x3FFFull;
    times(info, t3);
    wr32(info + 32u, (u32)alloc), wr32(info + 36u, (u32)(alloc >> 32));
    wr32(info + 40u, (u32)size), wr32(info + 44u, (u32)(size >> 32));
    wr32(info + 48u, d->dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY ? 0x10u : 0x80u), wr32(info + 52u, 0);
}

u32 xbp_hdd_full_info(const char *full, u32 info)
{
    WIN32_FILE_ATTRIBUTE_DATA d;
    char p[MAX_PATH + 64];
    host(full, p, sizeof p);
    if (!GetFileAttributesExA(p, GetFileExInfoStandard, &d)) return status(GetLastError());
    full_info(info, &d);
    return 0;
}

/* NtQueryInformationFile(h, iosb, info, length, class): 4 basic, 5 standard, 14 position, 34 network open */
u32 xbp_hdd_query(XbCpu *c, XbpObj *o)
{
    WIN32_FILE_ATTRIBUTE_DATA d;
    char p[MAX_PATH + 64];
    u32 iosb = KARG(1), info = KARG(2), len = KARG(3), cls = KARG(4), n = 0;
    u64 size, alloc;
    FILETIME t3[3];
    host(o->name, p, sizeof p);
    if (!GetFileAttributesExA(p, GetFileExInfoStandard, &d)) return fail(iosb, status(GetLastError()));
    size = (u64)d.nFileSizeLow | (u64)d.nFileSizeHigh << 32, alloc = (size + 0x3FFFu) & ~0x3FFFull;
    t3[0] = d.ftCreationTime, t3[1] = d.ftLastAccessTime, t3[2] = d.ftLastWriteTime;
    for (u32 i = 0; i < len && i < 64u; i += 4u) wr32(info + i, 0);
    if (cls == 4u) times(info, t3), wr32(info + 32u, o->d ? 0x10u : 0x80u), n = 40;
    else if (cls == 5u) {
        wr32(info, (u32)alloc), wr32(info + 4u, (u32)(alloc >> 32)), wr32(info + 8u, (u32)size);
        wr32(info + 12u, (u32)(size >> 32)), wr32(info + 16u, 1), wr8(info + 20u, s_delete[o->a % SLOTS]);
        wr8(info + 21u, (u8)o->d), n = 24;
    } else if (cls == 14u) wr32(info, o->c), n = 8;
    else if (cls == 34u) full_info(info, &d), n = 56;
    else {
        port_log("hdd: information class %u not answered\n", cls);
        return fail(iosb, 0xC0000003u);
    }
    wr32(iosb, 0), wr32(iosb + 4u, n);
    return 0;
}

u32 xbp_hdd_rename(XbpObj *o, const char *dest, u32 iosb, int replace)
{
    char src_path[MAX_PATH + 64], dst_path[MAX_PATH + 64];
    size_t prefix = sizeof k_prefix - 1u;
    const char *p;
    if (!xbp_hdd_path(dest) || dest[prefix] != o->name[prefix])
        return fail(iosb, 0xC00000D4u); /* STATUS_NOT_SAME_DEVICE */
    if (o->b || dest[prefix + 1u] != '\\' || strlen(dest) >= sizeof o->name)
        return fail(iosb, 0xC0000033u); /* STATUS_OBJECT_NAME_INVALID */
    for (p = dest + prefix + 2u; *p;) {
        size_t n = strcspn(p, "\\");
        if (!n || p[n - 1u] == '.' || p[n - 1u] == ' ' || strcspn(p, ":*?\"<>|") < n)
            return fail(iosb, 0xC0000033u);
        p += n;
        if (*p) p++;
    }
    if (p[-1] == '\\') return fail(iosb, 0xC0000033u);
    host(o->name, src_path, sizeof src_path);
    host(dest, dst_path, sizeof dst_path);
    if (!MoveFileExA(src_path, dst_path, replace ? MOVEFILE_REPLACE_EXISTING : 0))
        return fail(iosb, status(GetLastError()));
    strcpy_s(o->name, sizeof o->name, dest);
    return fail(iosb, 0);
}

/* NtSetInformationFile(h, iosb, info, length, class): 13 delete on close, 14 position, 19/20 allocation and end */
u32 xbp_hdd_set(XbCpu *c, XbpObj *o)
{
    HANDLE f = s_file[o->a % SLOTS];
    u32 info = KARG(2), cls = KARG(4);
    LARGE_INTEGER li;
    if (cls == 13u) s_delete[o->a % SLOTS] = (u8)rd8(info);
    else if (cls == 14u) o->c = rd32(info);
    else if (cls == 20u && f) {
        li.QuadPart = (LONGLONG)((u64)rd32(info) | (u64)rd32(info + 4u) << 32);
        if (!SetFilePointerEx(f, li, NULL, FILE_BEGIN) || !SetEndOfFile(f)) return fail(KARG(1), status(GetLastError()));
    } else if (cls != 19u) port_log("hdd: set information class %u ignored (%s)\n", cls, o->name);
    wr32(KARG(1), 0), wr32(KARG(1) + 4u, 0);
    return 0;
}

/* NtQueryDirectoryFile(h, event, apc, ctx, iosb, info, length, class, mask, restart): one FILE_DIRECTORY_INFORMATION
 * (class 1; the name in single bytes) per call. */
u32 xbp_hdd_list(XbCpu *c, XbpObj *o)
{
    u32 s = o->a % SLOTS, iosb = KARG(4), info = KARG(5), len = KARG(6), first = 0;
    WIN32_FIND_DATAA fd;
    char p[MAX_PATH + 64], m[64];
    if (KARG(8) && xbp_astr(KARG(8), m, sizeof m) > 0) strcpy_s(s_mask[s], sizeof s_mask[0], m);
    if (KARG(9) && s_find[s] && s_find[s] != INVALID_HANDLE_VALUE) FindClose(s_find[s]), s_find[s] = NULL;
    if (!s_find[s]) {
        char base[MAX_PATH + 64];
        host(o->name, base, sizeof base);
        sprintf_s(p, sizeof p, "%s\\%s", base, s_mask[s][0] ? s_mask[s] : "*");
        s_find[s] = FindFirstFileA(p, &fd), first = 1;
        if (s_find[s] == INVALID_HANDLE_VALUE) return fail(iosb, 0xC000000Fu); /* NO_SUCH_FILE */
    } else if (s_find[s] == INVALID_HANDLE_VALUE || !FindNextFileA(s_find[s], &fd)) {
        return fail(iosb, 0x80000006u); /* NO_MORE_FILES */
    }
    while (!strcmp(fd.cFileName, ".") || !strcmp(fd.cFileName, "..")) {
        if (!FindNextFileA(s_find[s], &fd)) return fail(iosb, first ? 0xC000000Fu : 0x80000006u);
    }
    u32 nl = (u32)strlen(fd.cFileName);
    if (len < 64u + nl) return fail(iosb, 0x80000005u); /* BUFFER_OVERFLOW */
    for (u32 i = 0; i < 64u; i += 4u) wr32(info + i, 0);
    FILETIME t3[3] = {fd.ftCreationTime, fd.ftLastAccessTime, fd.ftLastWriteTime};
    times(info + 8u, t3);
    u64 size = (u64)fd.nFileSizeLow | (u64)fd.nFileSizeHigh << 32;
    wr32(info + 40u, (u32)size), wr32(info + 44u, (u32)(size >> 32));
    wr32(info + 48u, (u32)((size + 0x3FFFu) & ~0x3FFFull)), wr32(info + 52u, (u32)(((size + 0x3FFFu) & ~0x3FFFull) >> 32));
    wr32(info + 56u, fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY ? 0x10u : 0x80u), wr32(info + 60u, nl);
    for (u32 i = 0; i < nl; i++) wr8(info + 64u + i, (u8)fd.cFileName[i]);
    wr32(iosb, 0), wr32(iosb + 4u, 64u + nl);
    return 0;
}

/* NtQueryVolumeInformationFile class 3, FILE_FS_SIZE_INFORMATION: 16 KB clusters (32 sectors of 512), 4 GB of
 * which 3 GB is free: fixed, so a run's answers never depend on the host disk. */
u32 xbp_hdd_volume(XbCpu *c)
{
    u32 info = KARG(2);
    if (KARG(4) != 3u) return fail(KARG(1), 0xC0000003u);
    wr32(info, 0x40000u), wr32(info + 4u, 0), wr32(info + 8u, 0x30000u), wr32(info + 12u, 0);
    wr32(info + 16u, 32u), wr32(info + 20u, 512u);
    wr32(KARG(1), 0), wr32(KARG(1) + 4u, 24);
    return 0;
}

/* NtDeviceIoControlFile on a hard disk handle: GET_DRIVE_GEOMETRY (512-byte sectors) and GET_PARTITION_INFO, from the
 * retail disk's layout (partition 1 E:, 2 C:, 3 to 5 the caches; 0 the whole 8 GB disk). */
u32 xbp_hdd_ioctl(XbCpu *c, XbpObj *o)
{
    static const u64 start[6] = {0, 0xABE80000ull, 0x8CA80000ull, 0x80000ull, 0x2EE80000ull, 0x5DC80000ull};
    static const u64 len[6] = {0x1DD156000ull, 0x1312D6000ull, 0x1F400000ull, 0x2EE00000ull, 0x2EE00000ull, 0x2EE00000ull};
    u32 code = KARG(5), out = KARG(8), n = KARG(9), iosb = KARG(4), info = 0;
    u32 k = (u32)(o->name[sizeof k_prefix - 1u] - '0') % 6u;
    for (u32 i = 0; i < n && i < 64u; i++) wr8(out + i, 0);
    if (code == 0x70000u && n >= 24u) { /* DISK_GEOMETRY */
        wr32(out, (u32)(len[k] / 512u)), wr32(out + 4u, (u32)(len[k] / 512u >> 32)), wr32(out + 8u, 12u);
        wr32(out + 12u, 1u), wr32(out + 16u, 1u), wr32(out + 20u, 512u), info = 24u;
    } else if (code == 0x74004u && n >= 32u) { /* PARTITION_INFORMATION */
        wr32(out, (u32)start[k]), wr32(out + 4u, (u32)(start[k] >> 32)), wr32(out + 8u, (u32)len[k]);
        wr32(out + 12u, (u32)(len[k] >> 32)), wr32(out + 20u, k), wr8(out + 24u, 0x0Eu), wr8(out + 26u, 1u), info = 32u;
    } else {
        port_log("hdd: device control %08x answered with zeros (%s)\n", code, o->name);
    }
    if (iosb) wr32(iosb, 0), wr32(iosb + 4u, info);
    return 0;
}

void xbp_hdd_report(void)
{
    if (s_opens)
        port_log("hard disk (%s): %u opens, %u created, %u writes, %llu bytes written\n", s_root, s_opens, s_creates,
                 s_writes, (unsigned long long)s_written);
}
