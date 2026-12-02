/* A game's own art read back from VDP1: a textured command's dots as the screen shows them (sat_vdp1.c's texel, then
 * VDP2's sprite colour, sat_vdp2.c sat_v2_word_rgb), for a game that shows its art some other way (Dragon Force's map
 * hand as the system's pointer, df_mouse.c). Apart from sat_vdp1.c and sat_vdp2.c so their tests link without the other.
 *
 * Nearest existing: sat_text.c (keeps lettering's composed dots for Clearer text; it needs the drawn picture, this the
 * texture alone, before or without a draw). */
#include "sat.h"
#include "sat_vdp.h"

/* a textured command's picture as VDP2 shows it: w x h of 0xFF000000 | RGB, 0 where clear (sat_vdp.h) */
int sat_v1_sprite_argb(u32 cmd, u32 *out, int cap, int *w, int *h)
{
    u32 a = (cmd + 0xau) & 0x7fffeu, size = ((u32)sat_v1_vram[a] << 8) | sat_v1_vram[a + 1u], rgb;
    int tw = (int)((size >> 8) & 0x3fu) * 8, th = (int)(size & 0xffu);
    if (!tw || !th || tw * th > cap) return 0;
    for (int v = 0; v < th; v++)
        for (int u = 0, end = 0; u < tw; u++) {
            int c = end ? -1 : sat_v1_texel_at(cmd, u, v);
            if (c == -2) end = 1, c = -1;
            out[v * tw + u] = c >= 0 && sat_v2_word_rgb((u32)c, &rgb) ? 0xff000000u | rgb : 0u;
        }
    *w = tw, *h = th;
    return 1;
}
