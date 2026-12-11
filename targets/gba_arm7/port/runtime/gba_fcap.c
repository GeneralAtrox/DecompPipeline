#include "gba_capture.h"
#include "frame_capture.h"

#include <stdlib.h>
#include <string.h>

typedef struct Capture {
    uint8_t *pack;
    size_t used;
    const uint8_t *previous[3];
    unsigned lines;
} Capture;

static Capture s_capture;

static void capture_line(void *user, const GbaLine *line, unsigned y)
{
    static const size_t lens[] = {GBA_VRAM, GBA_PRAM, GBA_OAM};
    const uint8_t *data[] = {line->vram, line->pram, line->oam};
    Capture *c = user;
    uint8_t *row = c->pack + c->used, *next = row + GBA_PACK_LINE;

    row[0] = 0;
    memcpy(row + 1, line->io, GBA_LCD_IO);
    for (unsigned b = 0; b < 2; ++b)
        for (unsigned axis = 0; axis < 2; ++axis)
            gba_put32(row + 1 + GBA_LCD_IO + 8 * b + 4 * axis, (uint32_t)line->origin[b][axis]);
    for (unsigned i = 0; i < 3; ++i) {
        if (!c->previous[i] || memcmp(c->previous[i], data[i], lens[i])) {
            row[0] |= (uint8_t)(1u << i);
            memcpy(next, data[i], lens[i]);
            c->previous[i] = next;
            next += lens[i];
        }
    }
    c->used = (size_t)(next - c->pack);
    ++c->lines;
    fcap_rec("\"k\":\"scanline\",\"line\":%u,\"dispcnt\":%u,\"banks_changed\":%u",
             y, gba_le16(line->io), row[0]);
}

void gba_capture_begin(Gba *g)
{
    if (!g_fcap_on) return;
    memset(&s_capture, 0, sizeof s_capture);
    s_capture.pack = malloc(GBA_PACK_MAX);
    if (!s_capture.pack) {
        port_log("gba: cannot allocate frame capture\n");
        return;
    }
    memcpy(s_capture.pack, GBA_PACK_MAGIC, GBA_PACK_HEADER);
    s_capture.used = GBA_PACK_HEADER;
    g->capture = capture_line;
    g->capture_user = &s_capture;
}

void gba_capture_end(Gba *g)
{
    if (!g->capture) return;
    if (s_capture.lines == GBA_H) {
        if (!fcap_blob("gba_scanlines.bin", s_capture.pack, s_capture.used))
            port_log("gba: cannot write scanline replay pack\n");
        fcap_final_rgba(GBA_W, GBA_H, (const u8 *)g->rgba, GBA_W * 4);
    }
    free(s_capture.pack);
    g->capture = NULL;
    g->capture_user = NULL;
}
