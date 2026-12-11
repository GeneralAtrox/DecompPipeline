/* Platform layer: CRI's ADX file system (ADXF, cri_adxf.h) over the kit's gdFs (sdk/gdfs.c), for a game that opens
 * and reads its disc files through ADXF rather than gdFs. Reads are synchronous, as gdFs's are: a no-wait read is
 * done when the call returns, so the status goes straight from "stop" to "read end". AFS partitions (an archive file
 * of sector-aligned files: "AFS", a count, then offset and size pairs) are read with their files through the disc.
 *
 * Needs from the game's headers: none. ADXF and GDFS come from the game's headers when they declare them, else from
 * port/sdk/sdk_types.h through game.h (sdk_auto.type_lines); the function names as the game's registry has them.
 * Needs kit modules: gdfs. */
#include "game.h"
#include "platform.h"

/* cri_adxf.h's values (the game compares against these numbers) */
#define ADXF_STAT_STOP 1
#define ADXF_STAT_READING 2
#define ADXF_STAT_READEND 3
#define ADXF_STAT_ERROR 4
#define ADXF_SEEK_SET 0
#define ADXF_SEEK_CUR 1
#define ADXF_SEEK_END 2
#define ADXF_ERR_PRM (-3) /* a bad parameter or handle */
#define ADXF_MAX_OPEN 16
#define GD_SECTOR 2048
#define ADXF_MAX_PART 16
#define AFS_MAX_FILES 65536 /* the 1998 library refuses a larger count (-4) */

struct AdxFs {
    int used;
    GDFS fs;       /* a file opened by name; NULL for a file of an AFS partition, read at lba */
    u32 lba;       /* the AFS file's first sector */
    s32 pos;       /* its position in sectors */
    s32 stat;
    s32 size;      /* bytes */
    s32 req_sct;   /* the last read's sectors asked for */
    s32 read_sct;  /* and read */
};

static struct AdxFs g_adxf[ADXF_MAX_OPEN];

struct AfsPart {
    u32 lba;      /* the archive's first sector */
    s32 count;    /* files */
    u32 *entry;   /* offset and size (bytes) of each file */
};

static struct AfsPart g_part[ADXF_MAX_PART];

/* The partitions' tables, whole sectors each, from one static pool (no C library heap: a game's own headers may
 * declare the C library's names their own way); a partition loaded again takes fresh room. */
#define AFS_POOL_WORDS 0x20000u
static u32 g_pool[AFS_POOL_WORDS], g_pool_used, g_head[GD_SECTOR / 4];

static int valid(ADXF f) { return f && f >= g_adxf && f < g_adxf + ADXF_MAX_OPEN && f->used; }

static ADXF take(GDFS fs, u32 lba, s32 size)
{
    for (int i = 0; i < ADXF_MAX_OPEN; i++) {
        ADXF f = &g_adxf[i];
        if (f->used) continue;
        f->used = 1;
        f->fs = fs;
        f->lba = lba;
        f->pos = 0;
        f->stat = ADXF_STAT_STOP;
        f->size = size;
        f->req_sct = f->read_sct = 0;
        return f;
    }
    port_log("adxf: no free handle\n");
    return NULL;
}

ADXF ADXF_Open(const char *fileName, void *atr)
{
    GDFS fs;
    ADXF f;
    s32 size = 0;
    (void)atr;
    fs = gdFsOpen(fileName, NULL);
    if (!fs) {
        port_log("adxf: can't find '%s' (ADXF_Open)\n", fileName ? fileName : "(null)");
        return NULL;
    }
    gdFsGetFileSize(fs, &size);
    f = take(fs, 0, size);
    if (!f) gdFsClose(fs);
    return f;
}

/* The partition's information size: the 1998 library's (ADXF 5.42: a 0x16-byte head and a halfword per file and one
 * more, in words), which the game adds to place the next partition's information in its buffer. */
static s32 ptinfo_size(s32 count) { return (((count + 1) * 2 + 0x16) >> 2) << 2; }

static int guest_ptr(u32 v) { return (v >> 24) == 0x8c || (v >> 24) == 0x0c || (v >> 24) == 0xac; }

/* Reads an AFS archive's table. ADXF 5.42 takes (ptid, fname, ptinfo, most files); later builds (ptid, fname, dir,
 * ptinfo): a fourth argument that is a guest address is the later form. Returns 0, or the library's -1 (no file)
 * or -4 (a count it refuses). The ptinfo buffer gets its size word (+4), all the game reads of it. */
s32 ADXF_LoadPartition(s32 ptid, const char *fname, u32 arg3, u32 arg4)
{
    struct AfsPart *p;
    u8 *ptinfo = (u8 *)(uintptr_t)(guest_ptr(arg4) ? arg4 : arg3);
    s32 most = guest_ptr(arg4) ? AFS_MAX_FILES : (s32)arg4, size = 0, count, sectors;
    u32 *head = g_head, *entry, words;
    GDFS fs;
    if (ptid < 0 || ptid >= ADXF_MAX_PART || !fname) return ADXF_ERR_PRM;
    fs = gdFsOpen(fname, NULL);
    if (!fs) {
        port_log("adxf: can't find '%s' (ADXF_LoadPartition)\n", fname);
        return -1;
    }
    gdFsGetFileSize(fs, &size);
    if (gdFsRead(fs, 1, head) != 0 || head[1] > AFS_MAX_FILES) {
        gdFsClose(fs);
        return -4;
    }
    count = (s32)head[1];
    sectors = (8 + 8 * count + GD_SECTOR - 1) / GD_SECTOR;
    words = (u32)sectors * (GD_SECTOR / 4);
    if (words > AFS_POOL_WORDS - g_pool_used) {
        port_log("adxf: no room for the table of '%s' (%d files)\n", fname, count);
        gdFsClose(fs);
        return -4;
    }
    entry = g_pool + g_pool_used;
    if (gdFsSeek(fs, 0, GDD_SEEK_SET) != 0 || gdFsRead(fs, sectors, entry) != 0) {
        gdFsClose(fs);
        return -1;
    }
    g_pool_used += words;
    p = &g_part[ptid];
    p->entry = entry;
    p->lba = gdfs_lba(fs) - (u32)sectors;
    p->count = count < most ? count : most;
    gdFsClose(fs);
    if (ptinfo) *(s32 *)(ptinfo + 4) = ptinfo_size(p->count);
    port_log("adxf: partition %d: %s, %d files at LBA %u (%d bytes)\n", ptid, fname, p->count, p->lba, size);
    return 0;
}

s32 ADXF_GetPtinfoSize(s32 ptid)
{
    return ptid >= 0 && ptid < ADXF_MAX_PART && g_part[ptid].entry ? ptinfo_size(g_part[ptid].count) : ADXF_ERR_PRM;
}

static const u32 *afs_entry(s32 ptid, s32 flid)
{
    const struct AfsPart *p = ptid >= 0 && ptid < ADXF_MAX_PART ? &g_part[ptid] : NULL;
    return p && p->entry && flid >= 0 && flid < p->count ? &p->entry[2 + 2 * flid] : NULL;
}

/* Guest ADXT starts an AFS stream with the frame address and sector count in the mounted partition. */
s32 ADXF_GetFileRange(s32 ptid, s32 flid, s32 *fad, s32 *sectors)
{
    const u32 *entry = afs_entry(ptid, flid);
    if (!fad || !sectors) return ADXF_ERR_PRM;
    if (!entry) {
        *fad = *sectors = -1;
        return ADXF_ERR_PRM;
    }
    *fad = (s32)(g_part[ptid].lba + entry[0] / GD_SECTOR + GD_FAD_OFFSET);
    *sectors = (s32)(((u64)entry[1] + GD_SECTOR - 1u) / GD_SECTOR);
    return 0;
}

/* A file of a loaded partition, by its index. */
ADXF ADXF_OpenAfs(s32 ptid, s32 flid)
{
    const u32 *entry = afs_entry(ptid, flid);
    if (!entry) {
        port_log("adxf: no file %d in partition %d (ADXF_OpenAfs)\n", flid, ptid);
        return NULL;
    }
    u32 ofs = entry[0];
    if (ofs % GD_SECTOR) port_log("adxf: partition %d file %d at %u is not sector-aligned\n", ptid, flid, ofs);
    return take(NULL, g_part[ptid].lba + ofs / GD_SECTOR, (s32)entry[1]);
}

static s32 tell(ADXF f) { return f->fs ? gdFsTell(f->fs) : f->pos; }

static int read_at(ADXF f, s32 n, void *buf)
{
    if (f->fs) return gdFsRead(f->fs, n, buf) == 0;
    if (!host_disc_read(f->lba + (u32)f->pos, (u32)n, buf)) return 0;
    f->pos += n;
    return 1;
}

void ADXF_Close(ADXF adxf)
{
    if (!valid(adxf)) return;
    if (adxf->fs) gdFsClose(adxf->fs);
    adxf->used = 0;
}

/* Reads up to nsct sectors from the position into buf; returns the sectors taken (clipped at the end of the file). */
s32 ADXF_ReadNw32(ADXF adxf, s32 nsct, void *buf)
{
    s32 pos, left;
    if (!valid(adxf) || nsct < 0 || !buf) return ADXF_ERR_PRM;
    pos = tell(adxf);
    left = (adxf->size + GD_SECTOR - 1) / GD_SECTOR - pos;
    adxf->req_sct = nsct < left ? nsct : left;
    adxf->read_sct = 0;
    if (adxf->req_sct > 0 && !read_at(adxf, adxf->req_sct, buf)) {
        adxf->stat = ADXF_STAT_ERROR;
        return ADXF_ERR_PRM;
    }
    adxf->read_sct = adxf->req_sct;
    adxf->stat = ADXF_STAT_READEND;
    return adxf->req_sct;
}

s32 ADXF_Stop(ADXF adxf)
{
    if (!valid(adxf)) return ADXF_ERR_PRM;
    adxf->stat = ADXF_STAT_STOP;
    return 0;
}

s32 ADXF_Seek(ADXF adxf, s32 pos, s32 type)
{
    s32 origin = type == ADXF_SEEK_CUR ? GDD_SEEK_CUR : type == ADXF_SEEK_END ? GDD_SEEK_END : GDD_SEEK_SET;
    s32 to, end;
    if (!valid(adxf)) return ADXF_ERR_PRM;
    if (adxf->fs) {
        if (gdFsSeek(adxf->fs, pos, origin) != 0) return ADXF_ERR_PRM;
        return gdFsTell(adxf->fs);
    }
    end = (adxf->size + GD_SECTOR - 1) / GD_SECTOR;
    to = origin == GDD_SEEK_CUR ? adxf->pos + pos : origin == GDD_SEEK_END ? end + pos : pos;
    if (to < 0 || to > end) return ADXF_ERR_PRM;
    adxf->pos = to;
    return to;
}

s32 ADXF_Tell(ADXF adxf) { return valid(adxf) ? tell(adxf) : ADXF_ERR_PRM; }

s32 ADXF_GetFsizeSct(ADXF adxf) { return valid(adxf) ? (adxf->size + GD_SECTOR - 1) / GD_SECTOR : ADXF_ERR_PRM; }

s32 ADXF_GetFsizeByte(ADXF adxf) { return valid(adxf) ? adxf->size : ADXF_ERR_PRM; }

s32 ADXF_GetNumReqSct(ADXF adxf, s32 *seekpos)
{
    if (!valid(adxf)) return ADXF_ERR_PRM;
    if (seekpos) *seekpos = tell(adxf) - adxf->read_sct;
    return adxf->req_sct;
}

s32 ADXF_GetNumReadSct(ADXF adxf) { return valid(adxf) ? adxf->read_sct : ADXF_ERR_PRM; }

s32 ADXF_GetStat(ADXF adxf) { return valid(adxf) ? adxf->stat : ADXF_STAT_ERROR; }
