/* Dreamcast-only adapter. The shared base owns the window, surface, input devices and game recording. */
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

static void menu_music(const void *wav, unsigned bytes) {
    static AudioOut *out;
    SDL_AudioSpec spec;
    Uint8 *samples;
    Uint32 size;
    if (out) {
        audio_out_close(out);
        out = NULL;
    }
    if (!wav || !SDL_LoadWAV_IO(SDL_IOFromConstMem(wav, bytes), true, &spec, &samples, &size))
        return;
    if (spec.format == SDL_AUDIO_S16 && spec.channels == 2 && spec.freq > 0) {
        out = audio_out_open((u32)spec.freq);
        if (out) {
            audio_out_put(out, samples, size);
            audio_out_flush(out);
            audio_out_start(out);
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
    pg_native_mouse_mode(PG_MOUSE_POINTER);
    if (!dc_frontend_run_gpu(&host, g_gfx.dev, show_menu, why, sizeof why))
        port_log("Dreamcast menu: %s; starting game\n", why);
    pg_native_mouse_mode(PG_MOUSE_LAYOUT);
}
