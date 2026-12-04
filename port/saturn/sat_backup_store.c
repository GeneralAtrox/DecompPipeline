/* Saturn backup files shared by the player and game. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <windows.h>
#include <errno.h>
#include "backup_menu.h"
#include "backup_store.h"
#ifdef SATURN_STANDALONE
#include "base.h"
#else
#include "sat.h"
#include "sat_sys.h"
#include "sat_game.h"
#include "autoload.h"
#include "console.h"
#endif

Dev bup_dev[2];
int bup_cart; /* the cartridge is plugged in (this run's "memory-cartridge" value, read at BUP_Init) */
static int g_named, g_in_dir; /* --save named the file; the files are in --save-dir's folder */

static u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }
void bup_put32(u8 *p, u32 v) { p[0] = (u8)(v >> 24), p[1] = (u8)(v >> 16), p[2] = (u8)(v >> 8), p[3] = (u8)v; }

void bup_dev_defaults(void)
{
    if (bup_dev[0].total) return;
    bup_dev[0].total = 512u, bup_dev[0].block = 64u;
    bup_dev[1].total = 1024u, bup_dev[1].block = 512u;
    snprintf(bup_dev[0].path, sizeof bup_dev[0].path, "saturn_backup.bin");
    snprintf(bup_dev[1].path, sizeof bup_dev[1].path, "saturn_backup_cart.bin");
}
Dev *bup_dev_of(u32 dev)
{
    bup_dev_defaults();
    return dev == DEV_INT ? &bup_dev[0] : dev == DEV_CART && bup_cart ? &bup_dev[1] : NULL;
}
u32 bup_blocks_of(const Dev *d, u32 size) { return 1u + (size + d->block - 1u) / d->block; }
u32 bup_blocks_used(const Dev *d)
{
    u32 n = HEADER_BLOCKS;
    for (int i = 0; i < d->n; i++) n += bup_blocks_of(d, d->file[i].size);
    return n;
}

/* the cartridge's file sits beside the internal one: its name with "_cart" before the extension */
static void cart_path(const char *internal, char *out, size_t cap)
{
    const char *base = internal, *dot;
    size_t head;
    for (const char *p = internal; *p; p++)
        if (*p == '/' || *p == '\\') base = p + 1;
    dot = strrchr(base, '.');
    head = dot ? (size_t)(dot - internal) : strlen(internal);
    snprintf(out, cap, "%.*s_cart%s", (int)head, internal, dot ? dot : "");
}
void sat_bup_path(const char *path)
{
    bup_dev_defaults();
    snprintf(bup_dev[0].path, sizeof bup_dev[0].path, "%s", path);
    cart_path(path, bup_dev[1].path, sizeof bup_dev[1].path);
    g_named = 1, g_in_dir = 0;
}
/* --save-dir DIR (a launcher's USERDATA\saves, base/host_main.cpp): the files there, unless --save names one */
void sat_bup_save_dir(const char *dir)
{
    bup_dev_defaults();
    if (g_named) return;
    snprintf(bup_dev[0].path, sizeof bup_dev[0].path, "%s\\saturn_backup.bin", dir);
    cart_path(bup_dev[0].path, bup_dev[1].path, sizeof bup_dev[1].path);
    g_in_dir = 1;
}
static void make_folder(const char *file) /* the save's folder (the data folder's saves) */
{
    char dir[1024], *slash = (snprintf(dir, sizeof dir, "%s", file), strrchr(dir, '\\'));
    if (slash) *slash = 0, CreateDirectoryA(dir, NULL);
}
/* A save where older builds kept it (the current folder: a Start Game.bat's .work\auto) is copied once to the --save-dir
 * folder when that has none, so nobody loses one. The old file is left as it was. */
#ifndef SATURN_STANDALONE
void bup_carry_over(const Dev *d)
{
    const char *old = d == &bup_dev[0] ? "saturn_backup.bin" : "saturn_backup_cart.bin";
    if (d != &bup_dev[0] && d != &bup_dev[1]) return;
    if (!g_in_dir || GetFileAttributesA(d->path) != INVALID_FILE_ATTRIBUTES || GetFileAttributesA(old) == INVALID_FILE_ATTRIBUTES) return;
    make_folder(d->path);
    if (CopyFileA(old, d->path, TRUE)) port_log("bup: %s from the current folder copied to %s, the save's place now\n", old, d->path);
}
#endif
const char *sat_bup_where(void)
{
    bup_dev_defaults();
    return bup_dev[0].path;
}

/* Replace a complete device image only after every record reaches disk. */
int bup_save_all(Dev *d)
{
    if (d->loaded < 0) return 0;
    char tmp[1100];
    snprintf(tmp,sizeof tmp,"%s.%lu.tmp",d->path,(unsigned long)GetCurrentProcessId());
    if (g_in_dir) make_folder(d->path);
    FILE *f = fopen(tmp,"wb");
    if (!f) return 0;
    u8 hdr[8] = {'S','B','U','P'};
    bup_put32(hdr+4,(u32)d->n);
    int ok = fwrite(hdr,1,8,f) == 8;
    for (int i=0; ok && i<d->n; ++i) {
        const File *e = &d->file[i];
        u8 len[4];
        bup_put32(len,e->size);
        ok = fwrite(e->dir,1,DIR_SIZE,f)==DIR_SIZE && fwrite(len,1,4,f)==4 &&
             fwrite(e->data,1,e->size,f)==e->size;
    }
    if (fclose(f)) ok=0;
    if (ok) ok = MoveFileExA(tmp,d->path,MOVEFILE_REPLACE_EXISTING|MOVEFILE_WRITE_THROUGH)!=0;
    if (!ok) DeleteFileA(tmp);
    return ok;
}

void bup_unload(Dev *d)
{
    while (d->n) free(d->file[--d->n].data);
    d->loaded=0;
}

void bup_load_all(Dev *d)
{
    if (d->loaded) return;
#ifndef SATURN_STANDALONE
    bup_carry_over(d);
#endif
    FILE *f=fopen(d->path,"rb");
    d->loaded=1;
    if (!f) {
        if (errno!=ENOENT) d->loaded=-1;
#ifndef SATURN_STANDALONE
        else if (d==&bup_dev[1]) bup_save_all(d);
#endif
        return;
    }
    u8 hdr[8];
    int ok=fread(hdr,1,8,f)==8 && !memcmp(hdr,"SBUP",4) && be32(hdr+4)<=MAX_FILES;
    u32 count=ok ? be32(hdr+4) : 0;
    for (u32 i=0; ok && i<count; ++i) {
        File *e=&d->file[d->n];
        u8 len[4];
        ok=fread(e->dir,1,DIR_SIZE,f)==DIR_SIZE && fread(len,1,4,f)==4;
        if (!ok) break;
        e->size=be32(len);
        if (e->size > d->block*d->total) { ok=0; break; }
        e->data=malloc(e->size ? e->size : 1);
        ++d->n;
        ok=e->data && fread(e->data,1,e->size,f)==e->size && bup_blocks_used(d)<=d->total;
    }
    ok=ok && fgetc(f)==EOF && !ferror(f);
    fclose(f);
    if (!ok) { bup_unload(d); d->loaded=-1; }
}

static int same_contents(const Dev *a,const Dev *b)
{
    if (a->loaded<=0 || b->loaded<=0 || a->n!=b->n) return 0;
    for (int i=0;i<a->n;++i) {
        const File *x=&a->file[i], *y=&b->file[i];
        if (x->size!=y->size || memcmp(x->dir,y->dir,DIR_SIZE) ||
            memcmp(x->data,y->data,x->size)) return 0;
    }
    return 1;
}

void backup_menu_open(void)
{
    bup_dev_defaults();
#ifdef SATURN_STANDALONE
    bup_cart=1;
#else
    bup_cart=port_option("memory-cartridge")>0;
#endif
    for (int i=0;i<=bup_cart;++i) { bup_unload(&bup_dev[i]); bup_load_all(&bup_dev[i]); }
}

int backup_count(int device)
{
    Dev *d=bup_dev_of((u32)device);
    return d && d->loaded==1 ? d->n : -1;
}
unsigned backup_free(int device)
{
    Dev *d=bup_dev_of((u32)device);
    return d && d->loaded==1 ? d->total-bup_blocks_used(d) : 0;
}
unsigned backup_info(int device,int index,char name[12],char comment[12])
{
    if (index<0 || index>=backup_count(device)) { *name=*comment=0; return 0; }
    Dev *d=&bup_dev[device];
    File *e=&d->file[index];
    memcpy(name,e->dir,11); name[11]=0;
    memcpy(comment,e->dir+12,11); comment[11]=0;
    return bup_blocks_of(d,e->size);
}

HANDLE bup_lock_devices(void)
{
    char lockname[1100];
    snprintf(lockname,sizeof lockname,"%s.lock",bup_dev[0].path);
    if (g_in_dir) make_folder(lockname);
    return CreateFileA(lockname,GENERIC_WRITE,0,NULL,OPEN_ALWAYS,FILE_FLAG_DELETE_ON_CLOSE,NULL);
}

int bup_matches_disk(const Dev *device)
{
    Dev fresh=*device;
    fresh.n=fresh.loaded=0;
    bup_load_all(&fresh);
    int same=same_contents(&fresh,device);
    bup_unload(&fresh);
    return same;
}

int backup_change(int device,int op,int index,int overwrite)
{
    if (device<0 || device>1 || op<0 || op>2 || backup_count(device)<0 ||
        (op!=BACKUP_CLEAR && (index<0 || index>=backup_count(device)))) return BACKUP_FAILED;
    int target=op==BACKUP_COPY ? 1-device : device;
    if (backup_count(target)<0) return BACKUP_FAILED;
    Dev *dst=&bup_dev[target], *src=&bup_dev[device];
    HANDLE lock=bup_lock_devices();
    if (lock==INVALID_HANDLE_VALUE) return BACKUP_FAILED;
    int result=BACKUP_FAILED;
    /* Re-read both devices before acting on the records the user selected. */
    for (int i=0;i<2;++i) {
        if (i!=device && i!=target) continue;
        if (!bup_matches_disk(&bup_dev[i])) goto done;
    }
    Dev next=*dst; /* borrowed payloads, only the proposed directory changes */
    if (op==BACKUP_CLEAR) next.n=0;
    else if (op==BACKUP_REMOVE) {
        --next.n;
        memmove(next.file+index,next.file+index+1,(next.n-index)*sizeof(File));
    } else {
        File *item=&src->file[index];
        int i=0;
        while (i<next.n && memcmp(next.file[i].dir,item->dir,11)) ++i;
        if (i<next.n && !overwrite) { result=BACKUP_EXISTS; goto done; }
        if (i==MAX_FILES) { result=BACKUP_FULL; goto done; }
        if (i==next.n) ++next.n;
        next.file[i]=*item;
        unsigned blocks=bup_blocks_of(&next,item->size);
        next.file[i].dir[32]=(u8)(blocks>>8); next.file[i].dir[33]=(u8)blocks;
        if (bup_blocks_used(&next)>next.total) { result=BACKUP_FULL; goto done; }
    }
    if (bup_save_all(&next)) { bup_unload(dst); bup_load_all(dst); result=dst->loaded==1 ? BACKUP_OK : BACKUP_FAILED; }
done:
    CloseHandle(lock);
    return result;
}
