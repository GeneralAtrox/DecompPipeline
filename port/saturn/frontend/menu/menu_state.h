#pragma once
#include "base.h"

enum {
    SETTINGS = 9,
    HIDDEN = 14,
    ADVANCED = 15,
    CLOCK = 24,
    LANGUAGE = 30,
    OTHER = 37,
    PITCH = 41,
    PROGRAM,
    SURROUND,
    RESET, MEMORY
};
enum { STOPPED, PLAYING, PAUSED, CUED };
typedef struct {
    int state, track, repeat, scan, remaining, shuffle, pitch, vocals, surround, ab;
    int choice, count, order[99], reset_yes;
    u32 fad;
    unsigned level[2];
} CdPanel;
extern CdPanel cd;
extern int pressed_cell, press_field;
extern int ship_revealed;
enum { RESET_READY = 31, RESET_CLOSING = 32, RESET_FINISHED = 55 };
extern int reset_field;
extern int globe_field; /* -1 while the two control panels are stationary. */
typedef struct {
    int language, labels_off, mono, silent;
    s64 offset;
} MenuPrefs;
extern MenuPrefs prefs;
void cd_open(void);
void cd_tick(void);
void cd_close(void);
void cd_action(int cell);
void cd_dialog(int view, int direction, int confirm, int back);
void cd_seek(int direction);
unsigned cd_seconds(void);
void system_editor(int view);
void memory_enter(void);
int memory_pointer(int x,int y);
int memory_input(int dx,int dy,int ok,int back);
void settings_open(void);
void settings_close(void);
void settings_language(int language);
void settings_edit(int view, int change, int undo);
void settings_commit(int view);
void settings_enter(int view);
int settings_clock_field(int view);
int settings_clock_value(int field);
extern u64 cd_message_until, cd_symbol_started;
void cd_dsp_reset(void);
void cd_dsp(s16 *pcm,int frames);
extern int sat_standalone,sat_quitting;

int lcd_theme(int view);
void lcd_text(u32 *hd, int view, int top);
