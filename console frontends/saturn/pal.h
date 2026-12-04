#pragma once
#include "base.h"
enum PalSprite {
    PAL_METAL,
    PAL_PLANET,
    PAL_WORDMARK,
    PAL_COPYRIGHT,
    PAL_HULL,
    PAL_HEADER,
    PAL_GOLD,
    PAL_BLUE,
    PAL_LOWER,
    PAL_ICON,
    PAL_LED = PAL_ICON + 8,
    PAL_SEGA,
    PAL_TRACK,
    PAL_TIME,
    PAL_COLON,
    PAL_DIGIT,
    PAL_FLARE = PAL_DIGIT + 10,
    PAL_SILVER,
    PAL_SHADOW,
    PAL_ADV_BASE,
    PAL_ADV_ICON = PAL_ADV_BASE + 4,
    PAL_GLOBE_FRAME = PAL_ADV_ICON + 8,
    PAL_RESET_PANEL = PAL_GLOBE_FRAME + 6,
    PAL_RESET_SIDE, PAL_RESET_RAIL, PAL_RESET_CAP, PAL_RESET_QUESTION,
    PAL_RESET_YES, PAL_RESET_YES_LIT, PAL_RESET_NO, PAL_RESET_NO_LIT,
    PAL_LCD_WORDS, PAL_LCD_NUMBERS = PAL_LCD_WORDS + 22, PAL_LCD_STRIDE = 34,
    PAL_LCD_YELLOW = PAL_LCD_WORDS + PAL_LCD_STRIDE, PAL_LCD_PURPLE = PAL_LCD_YELLOW + PAL_LCD_STRIDE,
    PAL_YELLOW_FACE = PAL_LCD_PURPLE + PAL_LCD_STRIDE, PAL_PURPLE_FACE,
    PAL_PITCH_PANEL, PAL_SURROUND_PANEL, PAL_SLIDER, PAL_PITCH_TITLE, PAL_SURROUND_TITLE,
    PAL_PROGRAM_TITLE, PAL_MUTE_OFF, PAL_VOCALS_OFF, PAL_MUTE_ON, PAL_VOCALS_ON, PAL_PROGRAM_GRID = PAL_PITCH_TITLE + 5*7,
    PAL_PROGRAM_SELECT, PAL_PROGRAM_ARROW, PAL_PROGRAM_DIGITS, PAL_PROGRAM_SMALL = PAL_PROGRAM_DIGITS + 10,
    PAL_SETTINGS_STRIPE = PAL_PROGRAM_DIGITS + 40, PAL_VERSION, PAL_TIME_CAPTION, PAL_PLAY_SYMBOL = PAL_TIME_CAPTION + 12, PAL_PAUSE_SYMBOL,
    PAL_TRACK_NUMBER, PAL_LOCAL_RESET = PAL_TRACK_NUMBER + 10, PAL_COUNT = PAL_LOCAL_RESET + 4*5+1
};
#include <stddef.h>
void pal_quad(u32 *out, int scale, const int xy[8], const u16 *tex, int w, int h, u16 solid, int shade, int offset);
int pal_intro_load(const u8 *data, size_t size);
int pal_intro(int frame, u32 *hd);
int pal_ship_load(const u8 *data, size_t size);
void pal_ship(float time);
void pal_ship_at(float time, u32 *out, int scale);
void pal_space_hd(float angle, u32 *out);
int pal_text(u32 *hd, const char *text, int center, int y, u32 color, int plate);
unsigned pal_panel_frames(int show);
const s16 *pal_panel_pcm(int sequence);
void pal_shadow_row(u32 *hd, int spacing, int top, int middle);
int pal_has_reset_panel(void);
int pal_has_editors(void);
const char *pal_editor_string(int language, int id);
int pal_editor_text(const char *text, int japanese, int x, int y, u32 color, int draw);
void pal_panel_quad(int id, const int xy[8]);
int pal_hd_orbs_available(void);
void pal_hd_orb(u32 *out, int cell, int x, int y, int size, int grey);
void pal_cursor_at(u32 *pixels, int scale, int x, int y, unsigned tick, int front);
void pal_flash(int frame);
void pal_space(float angle);
int pal_available(void);
const u32 *pal_hd_art(void);
const u32 *pal_hd_metal(void);
void pal_time_caption(u32 *hd, int language, int remaining, int y);
void pal_lcd_sprite(u32 *hd, int id, int x, int y);
void pal_hd_sega_at(u32 *out, int x, int y);
int pal_hd_cockpit_at(u32 *out, int top, int y);
void pal_close_hd_art(void);
void pal_button(int id, int x, int y, int size);
void pal_sprite(int id, int x, int y, int mirror, int color_offset);
enum { PAL_BOOT_SAMPLES = 166683 };
typedef struct {
    s16 coeff[64];
    u16 taps[32];
    s16 sample[PAL_BOOT_SAMPLES];
} PalBootAudio;
const PalBootAudio *pal_boot_audio(void);
void pal_boot_mix(s16 *out, int frames, const PalBootAudio *audio);
