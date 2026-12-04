/* Saturn player navigation, shared by the embedded and standalone frontends. */
#include "scene.h"
#include "pal.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "present_cpu.h"
#include "host.h"
#include "native_game.h"
#include "startup.h"
#include "sat_disc.h"
#include "menu_state.h"

static int view, seek_cell, searched;
static u32 held;
static u64 repeat_at, seek_at;
static float last_x, last_y;
static int panel_field;
int ship_revealed;
int pressed_cell = -1, press_field;
static u64 pressed_at;
static u32 seek_button;
static void press_orb(int cell, u64 now)
{
    pressed_cell = cell;
    pressed_at = now;
    press_field = 0;
}
int globe_field = -1;
static u64 globe_started, reset_started;
int reset_field = RESET_READY;
static void switch_controls(int from)
{
    view = from;
    globe_started = host_ticks(1000000);
    globe_field = 0;
    scene_sound(from == 8 ? SOUND_GLOBE_OPEN : SOUND_GLOBE_CLOSE);
}
static int bounded(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }
static int cycle(int n, int count) { return (n + count) % count; }

static int hit(float mx, float my)
{
    float x = mx * 330 / 640, y = my * 256 / 480;
    if (view < SETTINGS || (view >= ADVANCED && view < CLOCK)) {
        for (int i = 0; i < 9; ++i) {
            float dx = x - (129 + 37 * (i % 3)), dy = y - (145 + 34 * (i / 3) + scene_button_offset(i, panel_field));
            if (dx * dx + dy * dy <= 289) return (view < SETTINGS ? 0 : ADVANCED) + i;
        }
    } else if (view >= SETTINGS && view < HIDDEN) {
        if (x >= 54 && x < 276 && y >= 67 && y < 174) return SETTINGS + (int)((y - 67) / 27);
        if (x >= 144 && x < 188 && y >= 186 && y < 216) return 13;
    } else if (view >= CLOCK && view < LANGUAGE) {
        if (y >= 72 && y < 104 && x >= 66 && x < 282) {
            if (prefs.language == 5) return CLOCK + (x < 147 ? 0 : x < 194 ? 1 : 2);
            return CLOCK + (x < 138 ? 0 : x < 193 ? 1 : 2);
        }
        if (y >= 120 && y < 152 && x >= 192 && x < 281) return CLOCK + (x < 239 ? 3 : 4);
        if (y >= 183 && y <= 217 && x >= 140 && x < 191) return CLOCK + 5;
    } else if (view >= LANGUAGE && view < OTHER) {
        if (x >= 32 && x < 294 && y >= 55 && y < 124) return LANGUAGE + (x >= 165 ? 3 : 0) + (int)((y - 55) / 24);
        if (y >= 199 && y <= 231 && x >= 139 && x < 191) return LANGUAGE + 6;
    } else if (view >= OTHER && view < PITCH) {
        if (x >= 28 && x < 300 && y >= 67 && y < 187) return OTHER + (int)((y - 67) / 40);
        if (y >= 199 && y <= 233 && x >= 140 && x < 190) return OTHER + 3;
    }
    return -1;
}

static int (*mount_disc)(void);
static void panel(u32 press, int dx, int dy, int ok, int back)
{
    if (view == HIDDEN) {
        if (ok || back || dx || dy) view = 2;
        return;
    }
    if (view < SETTINGS || (view >= ADVANCED && view < CLOCK)) {
        int base = view < SETTINGS ? 0 : ADVANCED, cell = view - base;
        view = base + bounded(cell % 3 + dx, 0, 2) + 3 * bounded(cell / 3 + dy, 0, 2);
        if (press & HOST_PAD_Z) cd_action(4);
        if (press & HOST_PAD_X) cd_action(6);
        if (press & HOST_PAD_Y) cd_action(7);
        if ((press & HOST_PAD_START) && base == 0) {
            if (mount_disc || sat_disc_audio_only())
                cd_action(4);
            else
                view = -1;
            return;
        }
        if (back && base) {
            switch_controls(23);
            return;
        }
        if (!ok) return;
        if (view >= 15 && view <= 17 && pal_has_editors()) {
            reset_started = host_ticks(1000000);
            reset_field = 0;
        }
        switch (view) {
        case 0:
            if (mount_disc) mount_disc();
            else if (!sat_disc_audio_only()) view = -1;
            break;
        case 1:
            view = SETTINGS;
            break;
        case 2:
            ship_revealed = 1;
            view = HIDDEN;
            break;
        case 8:
        case 23:
            switch_controls(view);
            break;
        case 3:
        case 5:
            break; /* tap/hold is resolved on release */
        case 15:
            view = PITCH;
            break;
        case 16:
            view = PROGRAM;
            cd_action(16);
            break;
        case 17:
            view = SURROUND;
            break;
        case 21:
            view = RESET;
            reset_started = host_ticks(1000000);
            reset_field = !pal_has_reset_panel() ? RESET_READY : 0;
            cd_action(21);
            break;
        default:
            cd_action(view);
            break;
        }
    } else if (view < PITCH) {
        if (view < HIDDEN) {
            view = SETTINGS + cycle(view - SETTINGS + dy, 5);
            if (back || (ok && view == 13))
                view = 1;
            else if (ok && view == 9) {
                settings_enter(CLOCK);
                view = CLOCK;
            } else if (ok && view == 10)
                view = LANGUAGE + prefs.language;
            else if (ok && view == 11 && pal_has_editors()) {
                memory_enter(); view=MEMORY;
            } else if (ok && view == 12) {
                settings_enter(OTHER);
                view = OTHER;
            }
        } else if (view < LANGUAGE) {
            view = CLOCK + cycle(view - CLOCK + dx, 6);
            if (view == CLOCK + 5 && ok) {
                settings_commit(view);
                view = 9;
            } else if (view < CLOCK + 5 && (dy || back))
                settings_edit(view, -dy, back);
        } else if (view < OTHER) {
            int row = view - LANGUAGE;
            if (dx && row < 6) row = (row + 3) % 6;
            view = LANGUAGE + cycle(row + dy, 7);
            if (ok && view == LANGUAGE + 6)
                view = 10;
            else if (ok) {
                settings_language(view - LANGUAGE);
                view = LANGUAGE + 6;
            } else if (back)
                view = LANGUAGE + 6;
        } else {
            view = OTHER + cycle(view - OTHER + dy, 4);
            if (ok && view == OTHER + 3) {
                settings_commit(view);
                view = 12;
            } else if ((ok || dx || back) && view < OTHER + 3)
                settings_edit(view, 1, back);
        }
    } else {
        if (press & HOST_PAD_Z) cd_action(4);
        cd_dialog(view, dx, ok, back);
        if ((view == RESET && pal_has_reset_panel() && (ok || back || (press & HOST_PAD_START))) ||
            (view >= PITCH && view <= SURROUND && pal_has_editors() && (press & HOST_PAD_START))) {
            reset_field = RESET_CLOSING;
            reset_started = host_ticks(1000000);
            return;
        }
        if ((press & HOST_PAD_START) || (view == RESET && (ok || back)))
            view = view == PITCH ? 15 : view == PROGRAM ? 16 : view == SURROUND ? 17 : 21;
    }
}

static void poll_view(void)
{
    int before = view, target = -1;
    HostPad pad = {0};
    PgNativeMouse mouse = {0};
    host_frontend_pad(&pad);
    u32 down = pad.buttons;
    if (pad.x < -48) down |= HOST_PAD_LEFT;
    if (pad.x > 48) down |= HOST_PAD_RIGHT;
    if (pad.y < -48) down |= HOST_PAD_UP;
    if (pad.y > 48) down |= HOST_PAD_DOWN;
    u64 now = host_ticks(1000000);
    if (pressed_cell >= 0) {
        press_field = (int)((now - pressed_at) / 20028);
        if (press_field >= 20) pressed_cell = -1;
    }
    u32 press = down & ~held, dirs = down & (HOST_PAD_LEFT | HOST_PAD_RIGHT | HOST_PAD_UP | HOST_PAD_DOWN);
    if (!dirs || (press & dirs))
        repeat_at = now + 350000;
    else if (now >= repeat_at) {
        press |= dirs;
        repeat_at = now + 110000;
    }
    held = down;
    if (view >= PITCH && view <= RESET && reset_field != RESET_READY) {
        input_kbm_game_mouse(&mouse);
        cd_tick();
        int field = (int)((now-reset_started)/20028);
        if (reset_field >= RESET_CLOSING) {
            reset_field = RESET_CLOSING + field;
            if (reset_field >= RESET_FINISHED) {
                reset_field = RESET_READY;
                view = view == RESET ? 21 : 15 + (view-PITCH);
            }
        } else {
            reset_field = field < RESET_READY ? field : RESET_READY;
        }
        return;
    }
    if (globe_field >= 0) {
        input_kbm_game_mouse(&mouse);
        cd_tick();
        globe_field = (int)((now - globe_started) / 20028);
        if (globe_field >= GLOBE_FIELDS) {
            view = view == 8 ? ADVANCED + 4 : 4;
            globe_field = -1;
        }
        return;
    }
    float prior_x = last_x, prior_y = last_y;
    int left = 0, mouseheld = 0, back = !!(press & HOST_PAD_B);
    if (input_kbm_game_mouse(&mouse) && mouse.captured && !input_kbm_menu_is_open()) {
        target = hit(mouse.x, mouse.y);
        left = !!(mouse.pressed & 1);
        mouseheld = !!(mouse.buttons & 1);
        if (target >= 0 && (mouse.x != last_x || mouse.y != last_y || left)) view = target;
        last_x = mouse.x;
        last_y = mouse.y;
        if (mouse.pressed & 2) back = 1;
    }
    int dx = !!(press & HOST_PAD_RIGHT) - !!(press & HOST_PAD_LEFT);
    int dy = !!(press & HOST_PAD_DOWN) - !!(press & HOST_PAD_UP);
    int ok = !!(press & (HOST_PAD_A | HOST_PAD_C)) || (left && (target >= 0 || before == HIDDEN));
    if (before == MEMORY) {
        int over=0;
        if (mouse.captured && mouse.wheel) dy=mouse.wheel>0 ? -1 : 1;
        if (mouse.captured && (left || prior_x!=mouse.x || prior_y!=mouse.y))
            over=memory_pointer((int)(mouse.x*330/640),(int)(mouse.y*256/480));
        ok=!!(press & (HOST_PAD_A|HOST_PAD_C)) || (left && over);
        if (memory_input(dx,dy,ok,back)) view=11;
        if (dx || dy || ok || back) scene_sound(ok||back ? SOUND_CONFIRM : SOUND_MOVE);
        cd_tick();
        return;
    }
    if (before == RESET && pal_has_reset_panel()) {
        float x = mouse.x * 330 / 640, y = mouse.y * 256 / 480;
        if (mouse.captured && y >= 65 && y < 86 &&
            ((x >= 95 && x < 138) || (x >= 191 && x < 234))) {
            if (left || mouse.x != prior_x || mouse.y != prior_y) dx = x < 165 ? -1 : 1;
            if (left) ok = 1;
        }
    } else if (left && before >= PITCH && mouse.y * 256 / 480 >= 58 && mouse.y * 256 / 480 < 119) {
        float x = mouse.x * 330 / 640;
        if (x >= 71 && x < 259) {
            if (before == RESET) {
                dx = x < 165 ? -1 : 1;
                ok = 1;
            } else if (before == PITCH && x >= 190)
                ok = 1;
            else if (before == PROGRAM) {
                int slot = bounded((int)((x - 85) / 16), 0, 9);
                cd_dialog(PROGRAM, 10 * ((cd.choice - 1) / 10) + slot + 1 - cd.choice, 0, 0);
                ok = 1;
            } else
                dx = x < (before == PITCH ? 132 : 165) ? -1 : 1;
        }
    }
    if (view >= CLOCK && view < CLOCK + 5 && target == view) {
        float y = mouse.y * 256 / 480;
        if (mouse.wheel)
            dy = mouse.wheel > 0 ? -1 : 1;
        else if (left)
            dy = y < (view < CLOCK + 3 ? 88 : 136) ? -1 : 1;
    }
    cd_tick();
    int on_controls = view < SETTINGS || (view >= ADVANCED && view < CLOCK);
    int shoulder = on_controls && (press & (HOST_PAD_LB | HOST_PAD_RB));
    if (seek_cell) {
        int active = seek_button ? !!(down & seek_button) :
                     view == seek_cell && ((down & (HOST_PAD_A | HOST_PAD_C)) || mouseheld);
        if (!active || !on_controls) {
            if (on_controls && (seek_button || view == seek_cell) && !searched) cd_action(seek_cell);
            seek_cell = 0;
        }
    }
    if (shoulder || ((view == 3 || view == 5) && ok)) {
        seek_button = shoulder ? (press & HOST_PAD_LB ? HOST_PAD_LB : HOST_PAD_RB) : 0;
        seek_cell = shoulder ? (seek_button == HOST_PAD_LB ? 3 : 5) : view;
        searched = 0;
        seek_at = now + 350000;
    }
    if (seek_cell && now >= seek_at) {
        cd_seek(seek_cell == 3 ? -1 : 1);
        seek_at = now + 100000;
        /* A held search ends without a further skip. */
        searched = 1;
    }
    if (before >= PITCH && before < RESET && mouse.captured && (mouse.pressed & 2)) {
        press |= HOST_PAD_START;
        back = 0;
    }
    if (left && target >= OTHER && target < OTHER+3) {
        int row=target-OTHER, y=(int)(mouse.y*256/480)-72-row*40;
        const int value[]={prefs.labels_off,prefs.mono,prefs.silent};
        if (y>=18 && y<36 && value[row]==(mouse.x*330/640>=165)) ok=0;
    }
    int activated = view;
    panel(press, dx, dy, ok, back);
    if (on_controls && view == activated && globe_field < 0) {
        int shortcut = shoulder ? seek_cell : press & HOST_PAD_X ? 6 : press & HOST_PAD_Y ? 7 :
                       press & (HOST_PAD_Z | HOST_PAD_START) ? 4 : -1;
        if (ok) press_orb(activated, now);
        else if (shortcut >= 0 && view < SETTINGS) press_orb(shortcut, now);
    }
    if (globe_field >= 0) return;
    if (view != before && (view == HIDDEN || before == HIDDEN))
        scene_sound(view == HIDDEN ? SOUND_HIDE : SOUND_SHOW);
    else if (ok || back || view != before || dx || dy)
        scene_sound(ok || back ? SOUND_CONFIRM : SOUND_MOVE);
}

void sat_frontend_menu(int (*choose_disc)(void))
{
    if (!pal_available()) {
        port_log("Saturn frontend: missing or invalid SaturnPAL.dat\n");
        return;
    }
    if(sat_quitting || !scene_open()) return;
    view = seek_cell = 0;
    held = ~0u;
    repeat_at = seek_at = 0;
    last_x = last_y = -1;
    panel_field=0;
    ship_revealed=0;
    globe_field=-1;
    pressed_cell=-1;
    mount_disc = choose_disc;
    sat_standalone = choose_disc != NULL;
    settings_open();
    cd_open();
    scene_meter_reset();
    pg_native_mouse_mode(PG_MOUSE_POINTER);
    u64 start=host_ticks(1000000), previous=start;
    s64 panel_us=0;
    u32 *hd = NULL;
    while(view>=0 && !sat_quitting) {
        u64 now=host_ticks(1000000);
        s64 elapsed = (s64)(now - previous);
        panel_us += view == HIDDEN ? elapsed : -elapsed;
        if (panel_us < 0) panel_us = 0;
        if (panel_us > PANEL_FIELDS * 20028) panel_us = PANEL_FIELDS * 20028;
        panel_field = 2 * (int)(panel_us / 40056);
        gfx_pump();
        poll_view();
        if(view<0 || sat_quitting) break;
        if (sat_menu_hd && !hd) {
            hd = calloc(SCENE_W * SCENE_H * MENU_HD_SCALE * MENU_HD_SCALE, sizeof *hd);
            if (!hd) sat_menu_hd = 0;
        } else if (!sat_menu_hd && hd) {
            free(hd);
            hd = NULL;
        }
        scene_menu_hd(view, (float)(now-start)/1000000.f, panel_field, hd);
        int scale = hd ? MENU_HD_SCALE : 1;
        cpu_present(hd ? hd : scene_pixels(), SCENE_W * scale, SCENE_H * scale);
        previous=now;
        u64 spent=host_ticks(1000000)-now;
        if(spent<16667) pace_sleep_us(16667-spent);
    }
    free(hd);
    scene_sound(-1);
    cd_close();
    settings_close();
    scene_close();
    pg_native_mouse_mode(PG_MOUSE_LAYOUT);
}
