/* Draw the cockpit, controls and editors directly into the native framebuffer. */
#include <stdio.h>
#include "menu_state.h"
#include "scene.h"
#include "globe_motion.h"
#include "reset_motion.h"
#include "pal.h"
#include "sat_disc.h"
const char *menu_label(int index);
static void plate(int x, int y, int w, int h, u32 color, int lit)
{
    scene_box(x - 1, y - 1, w + 2, h + 2, lit ? 0xf8eaae : 0x627891);
    for (int i = 0; i < h; ++i)
        scene_box(x, y + i, w, 1, scene_blend(color, 0x071426, .58f * i / h));
}
/* Distances per PAL field. The upper and lower shells move in a 1:2 ratio. */
static void cockpit(int field, int view, u32 *hd, int hd_cockpit)
{
    int top = field > 4 ? field - 4 : 0, y = top * 2;
    pal_sprite(PAL_LED, 93, 30 - top, 0, 0);
    pal_sprite(PAL_LED, 165, 30 - top, 1, 0);
    if (!hd_cockpit) {
        pal_sprite(PAL_HEADER, 37, -top, 0, 0);
        pal_sprite(PAL_HEADER, 165, -top, 1, 0);
        pal_sprite(PAL_HULL, 5, 128 + y, 0, 0);
        pal_sprite(PAL_HULL, 165, 128 + y, 1, 0);
    }
    if (!hd) scene_meters(y);
    char text[100];
    if (sat_disc_present() && pal_has_editors() && lcd_theme(view)) {
        int face = lcd_theme(view) == 2 ? PAL_PURPLE_FACE : PAL_YELLOW_FACE;
        pal_sprite(face,69,4-top,0,0);
        pal_sprite(face,165,4-top,1,0);
    }
    if (view >= PITCH)
        return;
    if (!sat_disc_present())
        {
            if (!prefs.language) pal_text(hd,"Drive empty",165,63-top,0xffffe8,0);
            else scene_text(165, 71 - top, 13, 0x72ff9d, menu_label(39));
        }
    else if (cd.state != STOPPED && pal_has_editors()) {
        u64 now=host_ticks(1000000);
        u64 elapsed=cd_symbol_started ? (now-cd_symbol_started)/20028 : 360;
        /* Play alternates symbol and number for 180 fields each, then clears.
           Pause flashes in 30-field intervals and shows the number for the last 60 fields of each 240-field cycle. */
        unsigned phase=(unsigned)(elapsed%240);
        int number=cd.state==CUED || now<cd_message_until ||
                   (cd.state==PLAYING && elapsed>=180 && elapsed<360) ||
                   (cd.state==PAUSED && phase>=180);
        if (number) {
            int x=cd.track<10?153:141;
            if (cd.track>=10) { pal_sprite(PAL_TRACK_NUMBER+cd.track/10,x,64-top,0,0); x+=24; }
            pal_sprite(PAL_TRACK_NUMBER+cd.track%10,x,64-top,0,0);
        } else if (cd.state==PLAYING && elapsed<180) pal_sprite(PAL_PLAY_SYMBOL,149,64-top,0,0);
        else if (cd.state==PAUSED && phase%60<30) pal_sprite(PAL_PAUSE_SYMBOL,149,64-top,0,0);
    }
    else if (cd.state != STOPPED) {
        if (cd.state == CUED || host_ticks(1000000) < cd_message_until || field > 12)
            snprintf(text, sizeof text, "%d", cd.track);
        else
            snprintf(text, sizeof text, "%s", cd.state == PLAYING ? "▶" : "Ⅱ");
        scene_text(165, 60 - top, 28, 0x50ff91, text);
    }
}
int scene_button_offset(int cell, int field)
{
    /* Measured from the VDP1 centered sprite positions. Each free-falling
       control accelerates by two pixels per field until it parks off screen. */
    static const unsigned char start[] = {79, 78, 73, 42, 45, 44, 41, 32, 35};
    static const int limit[] = {272, 240, 210};
    int n = field - start[cell];
    if (n <= 0) return 0;
    int y = n * (n + 1);
    return y < limit[cell / 3] ? y : limit[cell / 3];
}

static void program_number(int number, int x, int y, int selected)
{
    int palette = selected ? 20 : 0;
    if (number < 10) pal_sprite(PAL_PROGRAM_DIGITS + palette + number,x,y,0,0);
    else {
        pal_sprite(PAL_PROGRAM_SMALL + palette + number/10,x+1,y,0,0);
        pal_sprite(PAL_PROGRAM_SMALL + palette + number%10,x+8,y,0,0);
    }
}

static void audio_controls(int view)
{
    /* English and Japanese use the same alphabet and layout in these dialogs. */
    static const unsigned char left[5][5] = {
        {86,102,106,205,197}, {102,130,134,205,205}, {118,130,134,201,205},
        {106,134,134,205,197}, {118,134,134,209,209}
    };
    int language = prefs.language == 5 ? 0 : prefs.language;
    int base = PAL_PITCH_TITLE + 7*language;
    const unsigned char *x = left[language];
    if (view == PROGRAM) {
        int first = (cd.choice-1)/10*10+1, seq = cd.count ? (cd.count-1)/10*10 : 0;
        int tracks = (int)sat_disc_ntracks();
        pal_sprite(PAL_PROGRAM_GRID,85,65,0,0);
        if (tracks) pal_sprite(PAL_PROGRAM_SELECT,85+16*((cd.choice-1)%10),65,0,0);
        for (int i = 0; i < 10; ++i) {
            if (first+i <= tracks) program_number(first+i,85+16*i,65,first+i==cd.choice);
            if (seq+i < cd.count) program_number(cd.order[seq+i],85+16*i,81,0);
        }
        if (first+10 <= tracks) pal_sprite(PAL_PROGRAM_ARROW,245,65,0,0);
        if (first > 1) pal_sprite(PAL_PROGRAM_ARROW,69,65,1,0);
        if (cd.count-seq < 10) pal_sprite(PAL_PROGRAM_ARROW,85+16*(cd.count-seq),81,0,0);
        pal_sprite(base+1,x[1],99,0,0);
    } else if (view == PITCH) {
        pal_sprite(PAL_SLIDER,128+3*cd.pitch,78,0,0);
        pal_sprite(base,x[0],99,0,0);
        pal_sprite(base+3+2*!!cd.vocals,x[3],73,0,0);
        pal_sprite(base+4+2*!!cd.vocals,x[4],89,0,0);
    } else {
        pal_sprite(PAL_SLIDER,125+cd.surround*72/20,78,0,0);
        pal_sprite(base+2,x[2],99,0,0);
    }
}

static void audio_panel(int view, const struct ResetPose *pose)
{
    int face = view == PITCH ? PAL_PITCH_PANEL : view == SURROUND ? PAL_SURROUND_PANEL : PAL_RESET_PANEL;
    if (pose->rails >= 0) {
        const short (*edges)[4] = reset_rails[pose->rails];
        for (int i = 0; i < 4; ++i) {
            int l = 165 + edges[i][0], t = 128 + edges[i][1];
            int r = 165 + edges[i][2], b = 128 + edges[i][3];
            const int xy[] = {l,t,r,t,r,b,l,b};
            pal_panel_quad(i == 0 || i == 3 ? PAL_RESET_SIDE : PAL_RESET_RAIL, xy);
        }
    }
    if (pose->fold < 0) return;
    if (pose->fold) {
        const short *p = reset_fold[pose->fold];
        int xy[] = {165+p[0],128+p[1],164-p[0],128+p[1],
                    165+p[4],128+p[3],165+p[2],128+p[3]};
        pal_panel_quad(face, xy);
        return;
    }
    pal_sprite(face,61,57,0,0);
    if (view != RESET) { audio_controls(view); return; }
    pal_sprite(PAL_RESET_CAP,95,65,0,0);
    pal_sprite(PAL_RESET_CAP,191,65,0,0);
    if (!prefs.language) {
        pal_sprite(PAL_RESET_QUESTION,90,99,0,0);
        pal_sprite(cd.reset_yes ? PAL_RESET_YES_LIT : PAL_RESET_YES,105,66,0,0);
        pal_sprite(cd.reset_yes ? PAL_RESET_NO : PAL_RESET_NO_LIT,205,66,0,0);
    } else if (pal_has_editors()) {
        static const unsigned char positions[][3]={{90,105,201},{82,109,205},{114,109,197},{102,109,205}};
        int language=prefs.language;
        int id=language==5 ? PAL_RESET_QUESTION : PAL_LOCAL_RESET+(language-1)*5;
        const unsigned char *pos=language==5 ? NULL : positions[language-1];
        if (language==3) pal_sprite(PAL_COUNT-1,114,83,0,0);
        pal_sprite(id,pos?pos[0]:90,99,0,0);
        pal_sprite(id+1+!!cd.reset_yes,pos?pos[1]:105,language==4 ? 67 : 66,0,0);
        pal_sprite(id+3+!cd.reset_yes,pos?pos[2]:205,66,0,0);
    } else {
        char question[128];
        snprintf(question,sizeof question,"%s?",menu_label(21));
        scene_text(165,98,13,0xe8df30,question);
        scene_text(116,66,13,cd.reset_yes ? 0xe8df30 : 0x282838,menu_label(37));
        scene_text(212,66,13,cd.reset_yes ? 0x282838 : 0xe8df30,menu_label(38));
    }
}

static void buttons(int view, float time, int field, int hiding, u32 *hd, const struct ResetPose *reset)
{
    int adv = view >= ADVANCED;
    int cell = view - (adv ? ADVANCED : 0);
    int cursor_x = 128 + cell % 3 * 37;
    int cursor_y = 144 + cell / 3 * 34 + scene_button_offset(cell, field);
    int y = field > 4 ? 2 * (field - 4) : 0;
    int cursor = !reset && globe_field < 0 && (!hiding || field < 4 || field >= 22);
    unsigned tick = (unsigned)(time * (1000000.f / (2 * 20028)));
    int hd_orbs = hd && pal_hd_orbs_available();
    const unsigned char (*rows)[3] = reset ? reset_rows[reset->rows] : NULL;
    if (field < 26) pal_shadow_row(hd, 37, 212, 0);
    if (rows && rows[1][1] >= 181)
        pal_shadow_row(hd, rows[1][0], rows[1][1] + 9, 1);
    if (cursor) pal_cursor_at(hd_orbs ? hd : scene_draw_pixels(), hd_orbs ? MENU_HD_SCALE : 1, cursor_x, cursor_y, tick, 0);
    const struct OrbPose *motion = globe_field < 0 ? NULL : globe_poses[globe_fields[adv][globe_field]];
    for (int slot = 0; slot < 9; ++slot) {
        int active = pressed_cell >= 0 && (pressed_cell >= ADVANCED) == adv ?
                     pressed_cell - (adv ? ADVANCED : 0) : -1;
        int i = !motion && active >= 0 ? (slot == 8 ? active : slot + (slot >= active)) : slot;
        int advanced = adv;
        static const unsigned char pulse[] = {64, 62, 60, 58, 56, 50, 42, 34};
        int size = hiding && i == 2 && field >= 4 && field < 20 ? pulse[(field - 4) / 2] : 32;
        int x = 128 + i % 3 * 37, cy = 144 + i / 3 * 34 + scene_button_offset(i, field);
        if (!reset && !motion && i == active && !hiding) {
            /* Stop-button zoom measured on PAL fields after A was pressed. */
            static const unsigned char zoom[20] = {
                32,32,64,64,64,62,62,60,60,58,58,56,54,54,46,42,38,34,34,32
            };
            size = zoom[press_field];
        }
        if (motion) {
            size = motion[slot].size;
            if (!size) continue;
            int id = motion[slot].cell;
            i = id == 16 ? 8 : id % 8;
            advanced = id >= 8;
            x = 165 + motion[slot].x;
            cy = 128 + motion[slot].y;
        }
        int base = advanced ? PAL_ADV_BASE + (i == 7 ? 3 : i / 3) : PAL_GOLD + i / 3;
        if (reset) {
            if (i < 6) {
                const unsigned char *row = rows[i/3];
                x = 165 + (i%3 - 1)*row[0];
                cy = row[1];
                size = row[2];
            }
            if (reset_field >= 2 && reset_field < RESET_FINISHED - 1) base = PAL_ADV_BASE + 3;
            if (reset_field == 2 && i == cell) size = 64;
        }
        if (i == 8)
            base = PAL_GLOBE_FRAME + globe_rotation[tick % sizeof globe_rotation];
        if (hd_orbs) {
            int cell_index = i == 8 ? 16 + base - PAL_GLOBE_FRAME : (advanced ? 8 : 0) + i;
            pal_hd_orb(hd, cell_index, x, cy, size, reset && base == PAL_ADV_BASE + 3);
            continue;
        }
        pal_button(base, x, cy, size);
        if (i < 8)
            pal_button((advanced ? PAL_ADV_ICON : PAL_ICON) + i, x, cy, size);
    }
    if (cursor) pal_cursor_at(hd_orbs ? hd : scene_draw_pixels(), hd_orbs ? MENU_HD_SCALE : 1, cursor_x, cursor_y, tick, 1);
    if (hd) pal_hd_sega_at(hd,271*MENU_HD_SCALE,(230+y)*MENU_HD_SCALE);
    else pal_sprite(PAL_SEGA,269,231+y,0,0);
    if (!prefs.labels_off && field < 4 && !motion && !reset) {
        int label = view;
        if (view == 0 && sat_standalone)
            label = 14;
        if (view == 6 && cd.repeat)
            label = 44 + cd.repeat;
        if (view == 19 && cd.remaining)
            label = cd.remaining == 1 ? 35 : cd.remaining == 2 ? 48 : 49;
        if (view==19 && pal_has_editors()) pal_time_caption(hd,prefs.language,cd.remaining,232+y);
        else if (!pal_text(hd, menu_label(label), 165, 232 + y, 0, 1)) {
            if (hd) scene_caption(165, 231 + y, 14, 0x15202f, menu_label(label));
            else scene_text(165, 231 + y, 14, 0x15202f, menu_label(label));
        }
    }
    if (reset) return;
    char status[128] = "";
    snprintf(status, sizeof status, "%s  %s  %s  %s", cd.scan ? menu_label(44) : "",
             cd.shuffle ? menu_label(20) : "", cd.repeat ? menu_label(44 + cd.repeat) : "",
             cd.ab == 2 ? "A–B"
             : cd.ab    ? "A"
                        : "");
    scene_text(165, 105 + y, 11, 0xffdc41, status);
}
static void item(int x, int y, int w, const char *s, int selected)
{
    plate(x - w / 2, y, w, 20, selected ? 0x52658d : 0x244f6b, selected);
    scene_text(x, y + 1, 14, selected ? 0xffefb3 : 0xdfe8f4, s);
}
static void editors(int view)
{
    static const char *const languages[] = {"English", "Français", "Italiano",
                                            "Deutsch", "Español",  "日本語"};
    for (int i = 0; i < 256; ++i)
        scene_box(0, i, 330, 1, scene_blend(0x101224, 0x4b4d68, (i % 16) / 16.f));
    int title = view < HIDDEN ? 1 : view < LANGUAGE ? 9 : view < OTHER ? 10 : 12;
    item(165, 26, 194, menu_label(title), 0);
    if (view < HIDDEN) {
        for (int i = 0; i < 4; ++i)
            item(165, 69 + 27 * i, 221, menu_label(9 + i), view == 9 + i);
        item(165, 190, 55, menu_label(13), view == 13);
    } else if (view < LANGUAGE) {
        char number[16];
        const int pos[] = {106, 165, 231, 210, 258};
        for (int i = 0; i < 5; ++i) {
            int field = settings_clock_field(CLOCK + i), value = settings_clock_value(field);
            if (prefs.language == 5 && field == 3)
                value = (value + 11) % 12 + 1;
            snprintf(number, sizeof number, i == 4 ? "%02d" : "%d", value);
            item(pos[i], i < 3 ? 80 : 128, i == 2 ? 66 : 47, number, view == CLOCK + i);
        }
        if (prefs.language == 5)
            scene_text(163, 128, 14, 0xffffff, settings_clock_value(3) >= 12 ? "午後" : "午前");
        item(165, 188, 55, menu_label(13), view == CLOCK + 5);
    } else if (view < OTHER) {
        for (int i = 0; i < 6; ++i)
            item(96 + 138 * (i / 3), 55 + 24 * (i % 3), 120, languages[i], view == LANGUAGE + i);
        item(165, 202, 55, menu_label(13), view == LANGUAGE + 6);
    } else {
        int choices[] = {prefs.labels_off, prefs.mono, prefs.silent};
        for (int i = 0; i < 3; ++i) {
            char text[120];
            snprintf(text, sizeof text, "%s     %s", menu_label(24 + i), menu_label(27 + 2 * i + choices[i]));
            item(165, 72 + 40 * i, 256, text, view == OTHER + i);
        }
        item(165, 203, 55, menu_label(13), view == OTHER + 3);
    }
}
static void dialog(int view)
{
    char text[96];
    plate(68, 47, 194, 76, 0x384755, 1);
    scene_text(165, 48, 12, 0xf1f1e9,
               menu_label(view == PITCH      ? 15
                          : view == PROGRAM  ? 16
                          : view == SURROUND ? 17
                                             : 21));
    if (view == PROGRAM) {
        int first = (cd.choice - 1) / 10 * 10 + 1, seq = cd.count ? (cd.count - 1) / 10 * 10 : 0;
        for (int j = 0; j < 10; ++j) {
            int x = 92 + 16 * j;
            if (first + j <= (int)sat_disc_ntracks()) {
                snprintf(text, sizeof text, "%d", first + j);
                scene_text(x, 64, 11, cd.choice == first + j ? 0x56ff73 : 0xc0c5da, text);
            }
            if (seq + j < cd.count) {
                snprintf(text, sizeof text, "%d", cd.order[seq + j]);
                scene_text(x, 84, 11, 0xffdb65, text);
            }
        }
    } else if (view == RESET) {
        item(114, 73, 50, menu_label(37), cd.reset_yes);
        item(215, 73, 50, menu_label(38), !cd.reset_yes);
    } else {
        int x = view == PITCH ? 132 + 3 * cd.pitch : 129 + cd.surround * 72 / 20;
        scene_box(view == PITCH ? 94 : 127, 80, 77, 3, 0x142032);
        scene_oval(x, 81, 5, 7, 0xffda76);
        if (view == PITCH)
            scene_text(218, 74, 11, cd.vocals ? 0xffda76 : 0xd6e1f2, menu_label(42));
        snprintf(text, sizeof text, "%+d", view == PITCH ? cd.pitch : cd.surround);
        scene_text(165, 98, 13, 0xffffff, text);
    }
}
void scene_menu_hd(int view, float time, int field, u32 *hd)
{
    if (!pal_available()) return;
    scene_text_begin(hd != NULL);
    scene_meter_update(time, sat_disc_present(), cd.state, cd.level);
    if (view == MEMORY || (view >= SETTINGS && view < HIDDEN) || (view >= CLOCK && view < PITCH)) {
        if (pal_has_editors()) system_editor(view); else editors(view);
        if (hd) scene_composite_hd(hd);
        return;
    }
    int fly = ship_revealed || cd.state == PLAYING || view == HIDDEN;
    if (hd) {
        pal_space_hd(time * .0218166f, hd);
        if (fly) pal_ship_at(time, hd, MENU_HD_SCALE);
        scene_clear(MENU_CLEAR);
    } else {
        scene_space(time, fly);
    }
    if (field >= 110)
        return;
    int top = field > 4 ? field - 4 : 0;
    int hd_cockpit = hd ? pal_hd_cockpit_at(hd, top, 2 * top) : 0;
    const struct ResetPose *reset = (view == RESET ? pal_has_reset_panel() : view >= PITCH && pal_has_editors()) ?
                                    &reset_poses[reset_field] : NULL;
    if (reset) audio_panel(view,reset);
    cockpit(field, view, hd, hd_cockpit);
    if (hd) {
        scene_composite_hd(hd);
        scene_clear(MENU_CLEAR);
    }
    lcd_text(hd,view,top);
    buttons(view == HIDDEN ? 2 : view == RESET ? ADVANCED+6 : view >= PITCH ? ADVANCED+view-PITCH : view, time, field, view == HIDDEN, hd, reset);
    if (view >= PITCH && !reset)
        dialog(view);
    if (hd) {
        scene_composite_hd(hd);
        scene_meters_at(hd, MENU_HD_SCALE, field > 4 ? 2 * (field - 4) : 0);
    }
}
