#include "menu_state.h"
#include "pal.h"
#include "lcd_layout.h"
#include "sat_disc.h"

static void digits(u32 *hd, int base, int x, int y, unsigned value)
{
    pal_lcd_sprite(hd, base + value / 10 % 10, x, y);
    pal_lcd_sprite(hd, base + value % 10, x + 8, y);
}

int lcd_theme(int view)
{
    return view == PROGRAM || cd.count ? 2 : cd.remaining >= 2;
}

void lcd_text(u32 *hd, int view, int top)
{
    if (!sat_disc_present()) return;
    int program = view == PROGRAM;
    unsigned track = program ? (unsigned)cd.count : cd.track ? (unsigned)cd.track :
                     cd.count ? (unsigned)cd.count : sat_disc_ntracks();
    unsigned seconds = program && !cd.count ? 0 : cd_seconds();
    int y = 10-top, numbers = PAL_DIGIT, colon = PAL_COLON;
    if (pal_has_editors()) {
        int theme = lcd_theme(view), base = PAL_LCD_WORDS + theme*PAL_LCD_STRIDE;
        int mode = cd.track && !program ? 1+cd.remaining : 0;
        const struct LcdWord *words = lcd_words[prefs.language][mode];
        /* The first word is singular while playing and plural for the disc summary. */
        for (int i = 0; i < 5 && words[i].x; ++i)
            pal_lcd_sprite(hd,base+words[i].tile,words[i].x,words[i].y-top);
        numbers = PAL_LCD_NUMBERS + theme*PAL_LCD_STRIDE;
        colon = numbers + 10;
        if (prefs.language == 5 && mode >= 3)
            pal_lcd_sprite(hd,numbers+11,199,y);
    } else {
        pal_lcd_sprite(hd,PAL_TRACK,82,y);
        pal_lcd_sprite(hd,PAL_TIME,164,y);
    }
    if (track < 10) pal_lcd_sprite(hd,numbers+track,118,y);
    else digits(hd,numbers,118,y,track);
    digits(hd,numbers,207,y,seconds/60);
    pal_lcd_sprite(hd,colon,223,y);
    digits(hd,numbers,231,y,seconds%60);
}
