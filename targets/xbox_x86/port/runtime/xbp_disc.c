/* The disc's file system (XDVDFS) read straight from the user's image: a plain XISO, or a whole-disc image whose game
 * partition starts later. Each directory is a binary tree of entries (left and right offsets in 4-byte units, the
 * file's first sector and size, attributes, name); a lookup walks every entry of the table and compares names without
 * regard to case. Read only.
 *
 * Nearest existing: targets/xbox360_ppc/tools/xiso.py (the same file system in Python, for onboarding); the run needs
 * it in C, from the disc image the launcher hands it. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xbp.h"

static FILE *s_f;
static u64 s_part;
static XbpDiscEnt s_root;
static const u64 k_parts[] = {0, 0x18300000ull, 0x0FD90000ull, 0x02080000ull};

static int at(u64 off, void *dst, u32 n)
{
    return s_f && !_fseeki64(s_f, (__int64)off, SEEK_SET) && fread(dst, 1, n, s_f) == n;
}

int xbp_disc_open(const char *iso)
{
    char magic[20];
    u32 v[2];
    if (fopen_s(&s_f, iso, "rb") || !s_f) return 0;
    for (u32 i = 0; i < sizeof k_parts / sizeof k_parts[0]; i++) {
        if (at(k_parts[i] + 0x10000u, magic, 20) && !memcmp(magic, "MICROSOFT*XBOX*MEDIA", 20) &&
            at(k_parts[i] + 0x10014u, v, 8)) {
            s_part = k_parts[i];
            s_root.sector = v[0], s_root.size = v[1], s_root.dir = 1;
            return 1;
        }
    }
    return 0;
}

u32 xbp_disc_sectors(void)
{
    u64 end = 0;
    if (s_f && !_fseeki64(s_f, 0, SEEK_END)) end = (u64)_ftelli64(s_f);
    return end > s_part ? (u32)((end - s_part) / 2048u) : 0;
}

static int lookup(const XbpDiscEnt *d, const char *name, u32 len, XbpDiscEnt *out)
{
    u8 *t;
    u32 todo[256], n = 0, found = 0, guard = 0;
    if (!d->dir || !d->size || d->size > 0x01000000u || !(t = (u8 *)malloc(d->size))) return 0;
    if (!at(s_part + (u64)d->sector * 2048u, t, d->size)) {
        free(t);
        return 0;
    }
    todo[n++] = 0;
    while (n && !found && guard++ < 65536u) {
        u32 o = todo[--n];
        u16 l, r;
        if (o + 14u > d->size) continue;
        memcpy(&l, t + o, 2), memcpy(&r, t + o + 2, 2);
        if (l == 0xFFFFu) continue;
        if (o + 14u + t[o + 13] <= d->size && t[o + 13] == len && !_strnicmp((const char *)t + o + 14, name, len)) {
            memcpy(&out->sector, t + o + 4, 4), memcpy(&out->size, t + o + 8, 4);
            out->dir = (t[o + 12] & 0x10u) != 0;
            found = 1;
        }
        if (l && n < 256u) todo[n++] = 4u * l;
        if (r && n < 256u) todo[n++] = 4u * r;
    }
    free(t);
    return (int)found;
}

/* The index-th entry of directory d, in the order its tree is walked (the same every run): its name and place */
int xbp_disc_entry(const XbpDiscEnt *d, u32 index, char *name, u32 cap, XbpDiscEnt *out)
{
    u8 *t;
    u32 todo[256], n = 0, seen = 0, guard = 0;
    int found = 0;
    if (!d->dir || !d->size || d->size > 0x01000000u || !(t = (u8 *)malloc(d->size))) return 0;
    if (!at(s_part + (u64)d->sector * 2048u, t, d->size)) {
        free(t);
        return 0;
    }
    todo[n++] = 0;
    while (n && !found && guard++ < 65536u) {
        u32 o = todo[--n];
        u16 l, r;
        if (o + 14u > d->size) continue;
        memcpy(&l, t + o, 2), memcpy(&r, t + o + 2, 2);
        if (l == 0xFFFFu) continue;
        if (r && n < 256u) todo[n++] = 4u * r;
        if (l && n < 256u) todo[n++] = 4u * l;
        if (o + 14u + t[o + 13] > d->size || seen++ != index) continue;
        u32 len = t[o + 13] < cap ? t[o + 13] : cap - 1u;
        memcpy(name, t + o + 14, len), name[len] = 0;
        memcpy(&out->sector, t + o + 4, 4), memcpy(&out->size, t + o + 8, 4);
        out->dir = (t[o + 12] & 0x10u) != 0;
        found = 1;
    }
    free(t);
    return found;
}

int xbp_disc_find(const char *path, XbpDiscEnt *e)
{
    XbpDiscEnt cur = s_root;
    while (*path) {
        u32 len = 0;
        while (*path == '\\' || *path == '/') path++;
        while (path[len] && path[len] != '\\' && path[len] != '/') len++;
        if (!len) break;
        if (!lookup(&cur, path, len, &cur)) return 0;
        path += len;
    }
    *e = cur;
    return 1;
}

u32 xbp_disc_read(const XbpDiscEnt *e, u32 off, void *dst, u32 n)
{
    if (off >= e->size) return 0;
    if (n > e->size - off) n = e->size - off;
    return at(s_part + (u64)e->sector * 2048u + off, dst, n) ? n : 0;
}

u8 *xbp_disc_slurp(const char *path, u32 *size)
{
    XbpDiscEnt e;
    u8 *b;
    if (!xbp_disc_find(path, &e) || e.dir || !(b = (u8 *)malloc(e.size ? e.size : 1u))) return NULL;
    if (xbp_disc_read(&e, 0, b, e.size) != e.size) {
        free(b);
        return NULL;
    }
    *size = e.size;
    return b;
}
