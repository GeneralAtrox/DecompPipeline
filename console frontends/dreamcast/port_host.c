/* Dreamcast-only adapter. The shared base owns the window, surface, input devices and game recording. */
#include <stdlib.h>
#include <string.h>
#include <SDL3/SDL_audio.h>
#include "audio_out.h"
#include "port_host.h"
#include "frontend.h"
#include "base.h"
#include "host.h"
#include "native_game.h"
#include "present_cpu.h"
#include "present.h"
#include "session.h"

int dc_menu_requested(int argc, char **argv) {
    int requested = 0;
    for (int i = 1; i < argc; ++i) {
        const char *arg = argv[i];
        if (!strcmp(arg, "--dreamcast-menu"))
            requested = 1;
        if (!strcmp(arg, "--headless") || !strcmp(arg, "--no-window") || !strcmp(arg, "--replay") ||
            !strcmp(arg, "--input") || !strcmp(arg, "--fast-until") || !strncmp(arg, "--lockstep", 10))
            return 0;
    }
    return requested && !host_fixed_clock() && !session_replaying() && input_live() && host_window_hwnd();
}

static u64 frame_start;

static void poll_menu(DcMenuInput *input) {
    HostPad p;
    PgNativeMouse m;
    frame_start = host_ticks(1000000);
    gfx_pump();
    host_frontend_pad(&p);
    if (p.buttons & HOST_PAD_LEFT || p.x < -48)
        input->buttons |= DC_LEFT;
    if (p.buttons & HOST_PAD_RIGHT || p.x > 48)
        input->buttons |= DC_RIGHT;
    if (p.buttons & HOST_PAD_UP || p.y < -48)
        input->buttons |= DC_UP;
    if (p.buttons & HOST_PAD_DOWN || p.y > 48)
        input->buttons |= DC_DOWN;
    if (p.buttons & (HOST_PAD_A | HOST_PAD_START))
        input->buttons |= DC_CONFIRM;
    if (p.buttons & HOST_PAD_B)
        input->buttons |= DC_BACK;
    if (input_kbm_game_mouse(&m) && m.captured && !input_kbm_menu_is_open()) {
        input->pointer_active = 1;
        input->mouse_x = m.x < 0 ? -1 : (int)m.x;
        input->mouse_y = m.y < 0 ? -1 : (int)m.y;
        input->mouse_held = m.buttons;
        input->mouse_pressed = m.pressed;
    }
}
static void wait_for_next_frame(void) {
    u64 elapsed = host_ticks(1000000) - frame_start;
    if (elapsed < 16683)
        pace_sleep_us(16683 - elapsed);
}

static void show_intro(const unsigned *xrgb) {
    cpu_present(xrgb, 640, 480);
    wait_for_next_frame();
}

static void show_menu(ID3D11Texture2D *frame) {
    cpu_present_post_gpu(frame, 640, 480, 640, 480, 0, 640);
    wait_for_next_frame();
}

/* Short BIOS cues can overlap. Reuse idle outputs so moving the pointer does
   not cut off the previous note. The host volume applies to every voice. */
static AudioOut *voices[4];
static unsigned rates[4];
static unsigned next_voice;
static void stop_menu_audio(void) {
    for (unsigned i = 0; i < 4; ++i) {
        audio_out_close(voices[i]);
        voices[i] = NULL;
    }
    next_voice = 0;
}

static void menu_music(const void *wav, unsigned bytes) {
    SDL_AudioSpec spec;
    Uint8 *samples;
    Uint32 size;
    if (!wav) {
        stop_menu_audio();
        return;
    }
    if (!SDL_LoadWAV_IO(SDL_IOFromConstMem(wav, bytes), true, &spec, &samples, &size))
        return;
    if (spec.format == SDL_AUDIO_S16 && spec.channels == 2 && spec.freq > 0) {
        unsigned slot = next_voice;
        for (unsigned i = 0; i < 4; ++i) {
            unsigned candidate = (next_voice + i) % 4;
            if (voices[candidate] && !audio_out_queued(voices[candidate])) {
                slot = candidate;
                break;
            }
            if (!voices[candidate] && voices[slot]) slot = candidate;
        }
        if (voices[slot] && rates[slot] != (unsigned)spec.freq) {
            audio_out_close(voices[slot]);
            voices[slot] = NULL;
        }
        if (!voices[slot]) {
            rates[slot] = (unsigned)spec.freq;
            voices[slot] = audio_out_open(rates[slot]);
        }
        if (voices[slot]) {
            audio_out_clear(voices[slot]);
            audio_out_put(voices[slot], samples, size);
            audio_out_flush(voices[slot]);
            audio_out_start(voices[slot]);
            next_voice = (slot + 1) % 4;
        }
    }
    SDL_free(samples);
}

void dc_menu_before_game(void) {
    const char *audio = host_arg("--audio");
    DcFrontendHost host = {poll_menu, show_intro, 1, audio && !strcmp(audio, "off") ? NULL : menu_music};
    char why[200] = "";
    if (!cpu_present_init_pipeline()) {
        port_log("Dreamcast menu: presenter unavailable; starting game\n");
        return;
    }
    static int registered;
    if (!registered) registered = atexit(stop_menu_audio) == 0;
    pg_native_mouse_mode(PG_MOUSE_POINTER);
    if (!dc_frontend_run_gpu(&host, g_gfx.dev, show_menu, why, sizeof why))
        port_log("Dreamcast menu: %s; starting game\n", why);
    pg_native_mouse_mode(PG_MOUSE_LAYOUT);
}
