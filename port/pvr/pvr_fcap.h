/* Dreamcast draw capture and frozen TA scene exchange. */
#ifndef PVR_FCAP_H
#define PVR_FCAP_H

#include "pvr_int.h"
#include "frame_capture.h"

extern int g_pvr_pack_pending;
extern int g_pvr_capture_request;
extern int g_pvr_capture_ok;
extern int g_pvr_fcap_scene;
extern u32 g_pvr_max_draw;

void pvr_capture_scene(const PvrPass *passes, u32 count);
void pvr_capture_list(u32 pass, u32 list);
void pvr_capture_header(const PvrScene *s, const u32 *words);
void pvr_capture_clear(const char *kind, u32 pass, const f32 *rgba, f32 depth);
void pvr_capture_skip(const char *reason, int expected);
int pvr_capture_draw(const PvrScene *s, const PvrBatch *b, int textured, int autosort);
void pvr_capture_texture(char *out, size_t cap, const PvrBatch *b);
int pvr_capture_present(void);

/* DCTA v1, little endian. After this header, each pass has two flags, five byte lengths,
 * then the five original TA streams in list order. No host pointers are serialized. */
typedef struct PvrPackHeader {
    char magic[4];
    u32 version, frame, pass_count;
    PvrState regs;
    u32 palette_format, palette[1024];
} PvrPackHeader;

_Static_assert(sizeof(PvrState) == 344 && sizeof(PvrPackHeader) == 4460, "DCTA v1 layout");

int pvr_gpu_pack_write(const char *dir, const PvrPass *passes, u32 count);
int pvr_gpu_pack_sha256(const u8 *data, u32 size, char hex[65]);
int pvr_gpu_replay(int argc, char **argv);

#endif
