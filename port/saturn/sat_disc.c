/* The game disc: a cue sheet of per-track .bin files (MODE1/2352 data, raw audio) and the ISO 9660 tree on track 1.
 * Nearest existing: the Dreamcast kit's GD-ROM reader (port/dc) - GDI, 2048-byte sectors, no frame addresses. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sat_disc.h"
#ifdef SATURN_STANDALONE
#include <windows.h>
#endif
#include "work_count.h"
#ifndef SATURN_STANDALONE
#include "sat_sys.h"
#endif

enum { MAXFILES = 99, PREGAP = 150 };
typedef struct {
    FILE *f;
    u32 lba, nsect; /* where the file's first sector sits on the disc */
} Part;
static Part g_part[MAXFILES];
static SatTrack g_track[MAXFILES + 1];
static u32 g_nparts, g_ntracks, g_end;

static u32 frames(const char *mm_ss_ff)
{
    unsigned m = 0, s = 0, f = 0;
    sscanf(mm_ss_ff, "%u:%u:%u", &m, &s, &f);
    return (m * 60u + s) * 75u + f;
}

static FILE *open_track_file(const char *path, const char *mode)
{
#ifdef SATURN_STANDALONE
    wchar_t name[1100];
    if(MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,path,-1,name,1100))
        return _wfopen(name, mode[1]=='b' ? L"rb" : L"r");
#endif
    return fopen(path, mode);
}

int sat_disc_open(const char *cue)
{
    char line[600], dir[520], path[1100];
    const char *slash;
    FILE *c;
    u32 lba = 0;
    for (u32 i = 0; i < g_nparts; i++) fclose(g_part[i].f); /* opened again (setup's copy, play's code image): afresh */
    memset(g_part, 0, sizeof g_part), memset(g_track, 0, sizeof g_track);
    g_nparts = g_ntracks = g_end = 0;
    if (!cue || !*cue) return 1;
    c = open_track_file(cue, "r");
    if (!c) return 1;
    slash = strrchr(cue, '\\');
    if (!slash) slash = strrchr(cue, '/');
    snprintf(dir, sizeof dir, "%.*s", slash ? (int)(slash - cue + 1) : 0, cue);
    while (fgets(line, sizeof line, c)) {
        char *q = strchr(line, '"');
        if (strstr(line, "FILE") && q) {
            char *e = strrchr(line, '"');
            if (e<=q || g_nparts==MAXFILES) goto invalid;
            Part *p = &g_part[g_nparts];
            long long size;
            *e = 0;
            const char *name=q+1;
            int absolute=name[0]==47 || name[0]==92 || (name[0] && name[1]==58);
            if(snprintf(path,sizeof path,"%s%s",absolute?"":dir,name)>=(int)sizeof path) goto invalid;
            p->f = open_track_file(path, "rb");
            if (!p->f) goto invalid;
            _fseeki64(p->f, 0, SEEK_END);
            size = _ftelli64(p->f);
            p->lba = lba;
            p->nsect = (u32)(size / SAT_SECTOR);
            lba += p->nsect;
            g_nparts++;
        } else if (strstr(line, "TRACK")) {
            unsigned n = 0;
            char mode[32] = "";
            sscanf(strstr(line, "TRACK") + 5, "%u %31s", &n, mode);
            if (!g_nparts || n!=g_ntracks+1 || n>MAXFILES) goto invalid;
            {
                g_ntracks = n;
                g_track[n].ctrl = strcmp(mode, "AUDIO") == 0 ? 0x01 : 0x41;
            }
        } else if (strstr(line, "INDEX") && g_ntracks) {
            unsigned n = 0;
            char t[32] = "";
            sscanf(strstr(line, "INDEX") + 5, "%u %31s", &n, t);
            if (n == 0) g_track[g_ntracks].index0 = g_part[g_nparts - 1].lba + frames(t) + PREGAP;
            if (n == 1) g_track[g_ntracks].fad = g_part[g_nparts - 1].lba + frames(t) + PREGAP;
        }
    }
    g_end = lba + PREGAP;
    for(u32 i=1;i<=g_ntracks;++i)
        if(g_track[i].fad<PREGAP || g_track[i].fad>=g_end ||
           (i>1 && g_track[i].fad<=g_track[i-1].fad)) goto invalid;
    if(!g_ntracks) goto invalid;
    fclose(c);
    return 0;
invalid:
    fclose(c);
    while(g_nparts) fclose(g_part[--g_nparts].f);
    g_ntracks=g_end=0;
    return 1;
}

int sat_disc_present(void) { return g_nparts != 0; }
int sat_disc_audio_only(void)
{
    if (!g_nparts || !g_ntracks) return 0;
    for (u32 i=1;i<=g_ntracks;++i) if (g_track[i].ctrl!=0x01) return 0;
    return 1;
}
u32 sat_disc_ntracks(void) { return g_ntracks; }
const SatTrack *sat_disc_track(u32 tno) { return tno >= 1 && tno <= g_ntracks ? &g_track[tno] : NULL; }
u32 sat_disc_leadout(void) { return g_end; }

static int disc_read(u32 fad, u8 *raw);
int sat_disc_read(u32 fad, u8 *raw) /* the sampler sees disc time as the kit's (sat_sec) */
{
#ifdef SATURN_STANDALONE
    return disc_read(fad,raw);
#else
    int was = sat_sec, r;
    sat_sec = SAT_SEC_DISC;
    r = disc_read(fad, raw);
    sat_sec = was;
    return r;
#endif
}

static int disc_read(u32 fad, u8 *raw)
{
#ifndef SATURN_STANDALONE
    work_add(WC_DISC_BYTES, SAT_SECTOR);
#endif
    u32 lba;
    if (fad < PREGAP) return 0;
    lba = fad - PREGAP;
    for (u32 i = 0; i < g_nparts; i++) {
        Part *p = &g_part[i];
        if (lba >= p->lba && lba < p->lba + p->nsect) {
            _fseeki64(p->f, (long long)(lba - p->lba) * SAT_SECTOR, SEEK_SET);
            return fread(raw, 1, SAT_SECTOR, p->f) == SAT_SECTOR;
        }
    }
    return 0;
}

static u32 le32(const u8 *p) { return (u32)p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24; }

static void record(const u8 *r, SatFile *out)
{
    u32 n = r[32];
    memset(out, 0, sizeof *out);
    out->dir_lba = le32(r + 2);
    out->fad = out->dir_lba + PREGAP;
    out->size = le32(r + 10);
    out->attr = r[25];
    out->unit = r[26];
    out->gap = r[27];
    if (n >= sizeof out->name) n = sizeof out->name - 1u;
    if (n == 1 && r[33] <= 1) {
        strcpy(out->name, r[33] ? ".." : ".");
    } else {
        memcpy(out->name, r + 33, n);
        out->name[n] = 0;
        if (strchr(out->name, ';')) *strchr(out->name, ';') = 0;
    }
}

int sat_disc_root(SatFile *root)
{
    u8 raw[SAT_SECTOR];
    if (!sat_disc_read(16 + PREGAP, raw)) return 1;
    record(raw + 16 + 156, root);
    return 0;
}

/* bytes of the file at fad, from off: the data track's 2048-byte user data (mode 2 form 1 has 8 more header bytes) */
int sat_disc_file_bytes(u32 fad, u32 off, u32 len, u8 *dst)
{
    u8 raw[SAT_SECTOR];
    while (len) {
        u32 o = off % 2048u, n = 2048u - o < len ? 2048u - o : len;
        if (!sat_disc_read(fad + off / 2048u, raw)) return 0;
        memcpy(dst, raw + (raw[15] == 2 ? 24 : 16) + o, n);
        dst += n, off += n, len -= n;
    }
    return 1;
}

/* the file by its path from the root ("KOKO.CPK", "RP/MV.BIN"): its first frame, *sectors and *bytes (either may be
 * NULL), 0 if it is not on the disc (the movie player's and the level editor's) */
u32 sat_disc_find(const char *path, u32 *sectors, u32 *bytes)
{
    static SatFile dir[SAT_MAX_FILES];
    SatFile root;
    int n;
    if (sat_disc_root(&root)) return 0;
    n = sat_disc_dir(root.dir_lba, root.size, dir, SAT_MAX_FILES);
    while (*path == '/') path++;
    for (;;) {
        const char *slash = strchr(path, '/');
        size_t len = slash ? (size_t)(slash - path) : strlen(path);
        int i;
        for (i = 0; i < n; i++)
            if (!_strnicmp(dir[i].name, path, len) && (dir[i].name[len] == 0 || dir[i].name[len] == ';')) break;
        if (i == n) return 0;
        if (!slash) {
            if (sectors) *sectors = (dir[i].size + 2047u) / 2048u;
            if (bytes) *bytes = dir[i].size;
            return dir[i].fad;
        }
        root = dir[i];
        n = sat_disc_dir(root.dir_lba, root.size, dir, SAT_MAX_FILES);
        path = slash + 1;
    }
}

int sat_disc_dir(u32 dir_lba, u32 size, SatFile *out, int max)
{
    int n = 0;
    for (u32 off = 0; off < size && n < max; off += 2048u) {
        u8 raw[SAT_SECTOR];
        u32 pos = 0;
        if (!sat_disc_read(dir_lba + off / 2048u + PREGAP, raw)) break;
        while (pos < 2048u && raw[16 + pos] && n < max) {
            record(raw + 16 + pos, &out[n++]);
            pos += raw[16 + pos];
        }
    }
    return n;
}
