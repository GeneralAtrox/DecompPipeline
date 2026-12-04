#pragma once
#include <windows.h>
#include "base.h"

enum { UNIT_INT = 1, UNIT_CART = 2, DEV_INT = 0, DEV_CART = 1, HEADER_BLOCKS = 2, MAX_FILES = 128, DIR_SIZE = 34 };
typedef struct {
    u8 dir[DIR_SIZE]; /* BupDir as the guest lays it out: name[12] comment[11] language date[4] datasize[4] blocksize[2] */
    u8 *data;
    u32 size;
} File;
typedef struct {
    File file[MAX_FILES];
    int n, loaded;
    char path[1024];
    u32 total, block; /* the memory's blocks and their size in bytes */
} Dev;
extern Dev bup_dev[2];
extern int bup_cart;
void bup_dev_defaults(void);
Dev *bup_dev_of(u32 dev);
u32 bup_blocks_of(const Dev *d, u32 size);
u32 bup_blocks_used(const Dev *d);
void bup_carry_over(const Dev *d);
void bup_put32(u8 *p, u32 v);
void bup_load_all(Dev *d);
void bup_unload(Dev *d);
HANDLE bup_lock_devices(void);
int bup_matches_disk(const Dev *device);
int bup_save_all(Dev *d);
