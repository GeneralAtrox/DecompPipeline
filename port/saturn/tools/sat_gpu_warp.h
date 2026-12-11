/* sat_gpu_warp.c: the kit's GPU renderer on a WARP device for sat_gpu_replay.exe --gpu (no window).
 *
 * Nearest existing: sat_gpu.h - the GPU renderer's own calls; these make its device and read its VDP1 target back. */
#ifndef SAT_GPU_WARP_H
#define SAT_GPU_WARP_H

#include "sat.h"

int sat_gpu_warp_open(void);                                /* the WARP device into g_gfx; 0 if none */
int sat_gpu_warp_arm(int nopt, const char *const *opt);     /* the device, --vdp1 gpu, --vdp2 gpu (sync) and opt's pairs; the shaders compiled */
int sat_gpu_warp_v1_back(u8 *fb);                           /* the GPU's VDP1 target for fb into fb; 1 if the GPU drew it */
int sat_gpu_warp_on(void);
extern int sat_gpu_warp_hw;                                 /* --hw: the machine's GPU instead of WARP */

#endif
