/* The boot ROM's system calls (bios_dc.c, bios_gd.c): what the two files share. */
#ifndef BIOS_DC_H
#define BIOS_DC_H

#include "port.h"
#include "tx_rt.h"

u8 *bios_ram(u32 addr, u32 bytes); /* the host bytes of guest RAM [addr, addr + bytes); NULL when not all RAM */
int bios_first(u32 vector, u32 selector); /* 1 the first time a vector is called with this selector (it is logged) */
u32 bios_gd(const PortTcArgs *a); /* the GD-ROM vector's call (bios_gd.c): r4..r7 as the caller left them */
#ifdef PORT_GUEST_GDFS_SERVER
void bios_gd_vblank(void);
#endif

#endif
