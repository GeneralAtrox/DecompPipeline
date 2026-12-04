#pragma once
#include "base.h"
static inline int scene_min(int a,int b) { return a<b?a:b; }
static inline int scene_max(int a,int b) { return a>b?a:b; }
enum { SCENE_W = 330, SCENE_H = 256, INTRO_HD_SCALE = 4 };
int scene_open(void);
void scene_close(void);
void scene_clear(u32 color);
void scene_box(int x, int y, int w, int h, u32 color);
void scene_oval(int x, int y, int rx, int ry, u32 color);
void scene_text_begin(int hd);
void scene_caption(int x, int y, int size, u32 color, const char *text);
void scene_text(int x, int y, int size, u32 color, const char *text);
u32 scene_blend(u32 a, u32 b, float factor);
u32 *scene_draw_pixels(void);
const u32 *scene_pixels(void);
void scene_space(float time, int fly);
void scene_meter_reset(void);
void scene_meter_update(float seconds, int disc, int state, const unsigned level[2]);
void scene_meters(int panel_y);
enum { GLOBE_FIELDS = 62, PANEL_FIELDS = 112, MENU_HD_SCALE = 4, MENU_CLEAR = 0x010101 };
void scene_composite_hd(u32 *out);
void scene_menu_hd(int view, float time, int field, u32 *hd);
void scene_meters_at(u32 *out, int scale, int panel_y);
int scene_button_offset(int cell, int field);
void scene_startup_frame(int frame, u32 *hd);
void scene_sound(int cue);
enum { SOUND_MOVE, SOUND_CONFIRM, SOUND_HIDE, SOUND_SHOW, SOUND_BOOT, SOUND_GLOBE_OPEN, SOUND_GLOBE_CLOSE };
