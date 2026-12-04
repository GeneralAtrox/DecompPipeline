#pragma once
#include "base.h"
extern int sat_intro_enabled, sat_menu_enabled, sat_intro_sound;
extern int sat_intro_hd, sat_menu_hd;
extern s64 sat_menu_epoch;
void sat_frontend_intro(int sound);
void sat_frontend_menu(int (*choose_disc)(void));
void sat_frontend_quit(void);
void sat_smpc_panel_clock(s64 epoch);
int sat_frontend_option(const char *arg, const char *value);
int sat_frontend_audio_disc(const char *cue, int sound);
