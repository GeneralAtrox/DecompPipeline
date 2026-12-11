/* frame_capture.c: the frame after a scene dump, recorded draw by draw for an agent (Copy agent prompt: scene_dump.c arms it).
 *
 * Console-free. The console kit supplies the records: one JSON object a line (frame.jsonl) for each draw, skipped draw (with its reason),
 * clear, resolve, target switch and present, in the order they happen, and PNG pictures of render targets where it chooses (at each
 * resolve). The base numbers the records, keeps them in memory while the frame runs and writes them at the frame's end with the final
 * picture (console_capture_bmp) and summary.json; port/tools/frame_capture_view.py prints what drew, what was skipped and why.
 * Off (the normal case) a record costs the test of g_fcap_on. The folder is <dump>_frame beside the dump's .json, which names it.
 * PORT_CONSOLE_FCAP enables capture, including --fcap-pack DIR:FRAME when the kit wires the option and pre-draw poll.
 * The final picture is the console's BMP capture plus an RGBA PNG when the kit submits its final readback.
 *
 * Nearest existing: the console kits' frame dumps (--dump-frames, XB_DUMP, XB_DUMP_STAGES) - pictures only, every N frames, no draw records. */
#ifndef FRAME_CAPTURE_H
#define FRAME_CAPTURE_H

#include "base.h"

#ifdef __cplusplus
extern "C" {
#endif

extern int g_fcap_on;   /* 1 while a frame is recorded */

void fcap_arm(const char *dir);   /* scene_dump.c: record the frame after this one into dir (made by the caller) */
void fcap_frame_end(u32 frame);   /* scene_dump_poll, once a frame: ends a recorded frame and writes it */
int fcap_option(const char *arg, const char *value); /* --fcap-pack DIR:FRAME; 2 when accepted, 0 otherwise */
void fcap_poll_frame(u32 frame); /* before the first draw, using the same frame number as fcap_frame_end */
int fcap_final_rgba(unsigned w, unsigned h, const u8 *rgba, unsigned pitch); /* final readback, before end or inside BMP capture */
/* One record: fmt gives the object's members without braces ("\"k\":\"draw\",\"prim\":%u"); the base adds the sequence number "n" */
void fcap_rec(const char *fmt, ...);
/* A picture for the record that follows, w x h RGBA bytes rows pitch bytes apart, written now as dir\name.png. Returns 1 if written */
int fcap_png(const char *name, unsigned w, unsigned h, const u8 *rgba, unsigned pitch);
/* The number the next record gets (a kit choosing draws by number, as frame_capture_view.py prints them) */
unsigned fcap_next(void);
/* n raw bytes into dir\name now (a kit's own data for a chosen record: a draw's vertices and constants). Returns 1 if written; at most 200 a frame */
int fcap_blob(const char *name, const void *data, size_t n);
/* A PNG of w x h RGBA rows (stored, not compressed) into path; 1 if written. For tests and any kit */
int fcap_write_png(const char *path, unsigned w, unsigned h, const u8 *rgba, unsigned pitch);

#ifdef __cplusplus
}
#endif
#endif
