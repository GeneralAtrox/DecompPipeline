/* Pack metadata shared by the standalone loader and command line.
 * Nearest existing: gc_gx_fcap.h - exposes renderer hooks without replay input state. */
#ifndef GC_REPLAY_PACK_H
#define GC_REPLAY_PACK_H
#include "gc_gx_fcap.h"

typedef struct GxReplayPack {
    u8 *stream;
    u32 size, frame, capture_offset;
    struct Update *updates;
    const char *out;
} GxReplayPack;

int gx_replay_load(const char *dir, GxReplayPack *pack);
void gx_replay_free(GxReplayPack *pack);
int gx_replay_update(u32 offset, void *ctx);

#endif
