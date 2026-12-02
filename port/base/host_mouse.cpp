// The mouse's events from the window (host_window.cpp handle): the mouse is player 1's, by the keyboard and mouse layout
// (input_kbm.c), or the game's own (input_kbm_mouse.c, native_game.h pg_native_mouse_mode); and SDL's text input for the
// game's text field (host_text.cpp). Apart from host_window.cpp only for its 400-line cap.
// Keep the pointer in the picture (Input > Keyboard and mouse, keep-pointer, on by default; the user, 2026-11-25: "does not
// capture the mouse"): while the game's own pointer has the mouse (PG_MOUSE_POINTER, captured) in a live run, the window
// focused and not minimised, the pointer stays inside the picture, so a game that scrolls at the picture's edge goes on
// scrolling. SDL keeps the clip (SDL_SetWindowMouseRect): set again after a move, a resize, full screen and the focus
// regained, let go while the window is not focused. Alt held, a title bar menu (F10, Alt+letter, Esc) or Alt+Tab lets it go.
#include <windows.h>
#include <SDL3/SDL.h>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <vector>
#include "host.h"
#include "host_internal.hpp"
#include "present.h"

namespace {

// The pointer from window coordinates to the game's 640x480 screen, through where the picture sits at any shape
// (present_aspect.c gfx_screen_point); for the menu pointer (input_kbm_pointer.c).
void pointer_at(SDL_WindowID id, float x, float y)
{
    SDL_Window *w = SDL_GetWindowFromID(id);
    int ww = 0, wh = 0;
    if (!w || !SDL_GetWindowSize(w, &ww, &wh) || ww <= 0 || wh <= 0 || !g_gfx.frame_w || !g_gfx.frame_h) return;
    GfxFrameShape s = {g_gfx.frame_w, g_gfx.frame_h, g_gfx.frame_x, g_gfx.frame_y, g_gfx.wide_k, g_gfx.tall_k};
    f32 at[2];
    gfx_screen_point(x * static_cast<f32>(g_gfx.out_w) / static_cast<f32>(ww),
                     y * static_cast<f32>(g_gfx.out_h) / static_cast<f32>(wh), &s, at);
    input_kbm_mouse_position(at[0], at[1]);
}

// The game's pointer (console.h pg_native_cursor): asked for from the game's thread, made and set here at each poll.
std::mutex g_cur_mx;
std::vector<u32> g_cur_art;
int g_cur_w, g_cur_h, g_cur_hx, g_cur_hy, g_cur_want = PG_CURSOR_SYSTEM;
f32 g_cur_dot = 1.0f;
unsigned g_cur_gen; // the art's version
SDL_Cursor *g_cur_made, *g_cur_hand;
int g_cur_shown = -1, g_cur_k, g_cur_hidden;
unsigned g_cur_made_gen;
bool g_keep = true, g_kept; // keep-pointer; the clip set now
SDL_Rect g_kept_at;
int g_cur_said; // w << 20 | h << 8 | k last logged: a game's pointer states (Idle, IsHovered, IsClickedDown) are remade on each change

// the art's dot in output pixels: the 640x480 screen's scale in the frame, a whole number, at least 1
int cursor_scale(f32 dot)
{
    if (!g_gfx.frame_w || !g_gfx.frame_h) return 1;
    u32 r[4];
    gfx_screen_rect(g_gfx.frame_w, g_gfx.frame_h, g_gfx.wide_k, g_gfx.tall_k, r);
    int k = static_cast<int>(std::lround(dot * static_cast<f32>(r[2]) / 640.0f));
    return k < 1 ? 1 : k > 16 ? 16 : k;
}

SDL_Cursor *cursor_make(int k)
{
    SDL_Surface *s = SDL_CreateSurface(g_cur_w * k, g_cur_h * k, SDL_PIXELFORMAT_ARGB8888);
    if (!s) return nullptr;
    for (int y = 0; y < g_cur_h * k; y++) {
        u32 *row = reinterpret_cast<u32 *>(static_cast<u8 *>(s->pixels) + static_cast<size_t>(y) * static_cast<size_t>(s->pitch));
        for (int x = 0; x < g_cur_w * k; x++) {
            u32 c = g_cur_art[static_cast<size_t>(y / k) * static_cast<size_t>(g_cur_w) + static_cast<size_t>(x / k)];
            row[x] = c >> 24 ? c | 0xff000000u : 0u;
        }
    }
    SDL_Cursor *c = SDL_CreateColorCursor(s, g_cur_hx * k + k / 2, g_cur_hy * k + k / 2);
    SDL_DestroySurface(s);
    return c;
}

void cursor_sync()
{
    int want, k = 1;
    {
        std::lock_guard<std::mutex> lk(g_cur_mx);
        want = input_kbm_game_mouse_on() && input_kbm_game_captured() ? g_cur_want : PG_CURSOR_SYSTEM;
        if (want == PG_CURSOR_IMAGE && g_cur_art.empty()) want = PG_CURSOR_HAND;
        if (want == PG_CURSOR_IMAGE) k = cursor_scale(g_cur_dot);
        if (want == g_cur_shown && (want != PG_CURSOR_IMAGE || (k == g_cur_k && g_cur_gen == g_cur_made_gen))) return;
        if (want == PG_CURSOR_IMAGE) {
            SDL_Cursor *c = cursor_make(k);
            if (!c) {
                want = PG_CURSOR_HAND;
            } else {
                SDL_SetCursor(c);
                if (g_cur_made) SDL_DestroyCursor(g_cur_made);
                g_cur_made = c, g_cur_k = k, g_cur_made_gen = g_cur_gen;
                if (g_cur_said != (g_cur_w << 20 | g_cur_h << 8 | k)) // once a size: not on every click (Dragon Force U137)
                    g_cur_said = g_cur_w << 20 | g_cur_h << 8 | k, port_log("input: the game's pointer, %dx%d dots at %d pixels a dot\n", g_cur_w, g_cur_h, k);
            }
        }
    }
    if (want == PG_CURSOR_HAND) {
        if (!g_cur_hand) g_cur_hand = SDL_CreateSystemCursor(SDL_SYSTEM_CURSOR_POINTER);
        if (g_cur_hand) SDL_SetCursor(g_cur_hand);
    } else if (want == PG_CURSOR_SYSTEM) {
        SDL_SetCursor(SDL_GetDefaultCursor());
    }
    if ((want == PG_CURSOR_HIDDEN) != (g_cur_hidden != 0)) {
        g_cur_hidden = want == PG_CURSOR_HIDDEN;
        if (g_cur_hidden) SDL_HideCursor();
        else SDL_ShowCursor();
    }
    g_cur_shown = want;
}

void clip_sync(SDL_Window *w) // keep-pointer: the picture in window coordinates, or none
{
    SDL_Rect r{};
    int ww = 0, wh = 0;
    bool want = g_keep && input_live() && input_kbm_game_mouse_on() && input_kbm_game_captured() && !(SDL_GetModState() & SDL_KMOD_ALT) &&
                (SDL_GetWindowFlags(w) & (SDL_WINDOW_INPUT_FOCUS | SDL_WINDOW_MINIMIZED)) == SDL_WINDOW_INPUT_FOCUS &&
                SDL_GetWindowSize(w, &ww, &wh) && ww > 0 && wh > 0 && g_gfx.out_w && g_gfx.out_h && g_gfx.frame_w && g_gfx.frame_h;
    if (want) {
        float kx = static_cast<float>(ww) / static_cast<float>(g_gfx.out_w), ky = static_cast<float>(wh) / static_cast<float>(g_gfx.out_h);
        r = {static_cast<int>(std::lround(static_cast<float>(g_gfx.frame_x) * kx)), static_cast<int>(std::lround(static_cast<float>(g_gfx.frame_y) * ky)),
             static_cast<int>(std::lround(static_cast<float>(g_gfx.frame_w) * kx)), static_cast<int>(std::lround(static_cast<float>(g_gfx.frame_h) * ky))};
        want = r.w > 0 && r.h > 0;
    }
    if (want == g_kept && (!want || std::memcmp(&r, &g_kept_at, sizeof r) == 0)) return;
    static bool once = (std::atexit([] { ClipCursor(nullptr); }), true); // and at exit, whatever SDL does
    (void)once;
    if (want != g_kept) port_log("input: the pointer %s\n", want ? "kept in the picture" : "let go (keep-pointer)");
    SDL_SetWindowMouseRect(w, want ? &r : nullptr);
    g_kept = want, g_kept_at = r;
}

} // namespace

extern "C" void pg_native_cursor_image(const u32 *argb, int w, int h, int hx, int hy, f32 dot)
{
    std::lock_guard<std::mutex> lk(g_cur_mx);
    if (!argb || w <= 0 || h <= 0 || w > 256 || h > 256) {
        g_cur_art.clear();
    } else {
        g_cur_art.assign(argb, argb + static_cast<size_t>(w) * static_cast<size_t>(h));
        g_cur_w = w, g_cur_h = h, g_cur_hx = hx < 0 ? 0 : hx >= w ? w - 1 : hx, g_cur_hy = hy < 0 ? 0 : hy >= h ? h - 1 : hy;
        g_cur_dot = dot > 0.0f ? dot : 1.0f;
    }
    g_cur_gen++;
}

// The output (the window, or --size headless) in the 640x480 screen: r[0..3] its left, top, right and bottom edges, r[4] one
// output pixel there (console.h). From the frame's place and shape, as the pointer is (pointer_at).
extern "C" int pg_native_view_rect(f32 r[5])
{
    if (!g_gfx.frame_w || !g_gfx.frame_h || !g_gfx.out_w || !g_gfx.out_h) return 0;
    GfxFrameShape s = {g_gfx.frame_w, g_gfx.frame_h, g_gfx.frame_x, g_gfx.frame_y, g_gfx.wide_k, g_gfx.tall_k};
    f32 a[2], b[2];
    gfx_screen_point(0.0f, 0.0f, &s, a);
    gfx_screen_point(static_cast<f32>(g_gfx.out_w), static_cast<f32>(g_gfx.out_h), &s, b);
    r[0] = a[0], r[1] = a[1], r[2] = b[0], r[3] = b[1], r[4] = (b[0] - a[0]) / static_cast<f32>(g_gfx.out_w);
    return r[4] > 0.0f;
}

extern "C" void pg_native_cursor(int which)
{
    std::lock_guard<std::mutex> lk(g_cur_mx);
    g_cur_want = which >= PG_CURSOR_SYSTEM && which <= PG_CURSOR_HIDDEN ? which : PG_CURSOR_SYSTEM;
}

namespace host {

void mouse_event(const SDL_Event &e)
{
    switch (e.type) {
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
    case SDL_EVENT_MOUSE_BUTTON_UP: { // the mouse is player 1's, by the keyboard and mouse layout (input_kbm.c)
        int which = e.button.button == SDL_BUTTON_LEFT ? 0 : e.button.button == SDL_BUTTON_MIDDLE ? 1 : e.button.button == SDL_BUTTON_RIGHT ? 2 : -1;
        input_kbm_mouse_button(which, e.type == SDL_EVENT_MOUSE_BUTTON_DOWN);
        host::mouse_capture_sync(); // a middle drag (the look) keeps the pointer
        break;
    }
    case SDL_EVENT_MOUSE_MOTION:
        input_kbm_mouse_motion(e.motion.xrel, e.motion.yrel);
        pointer_at(e.motion.windowID, e.motion.x, e.motion.y);
        break;
    case SDL_EVENT_TEXT_INPUT: host_text_input(e.text.text); break;
    case SDL_EVENT_MOUSE_WHEEL: {
        static float part; // a smooth wheel's fractions add up to notches
        part += e.wheel.direction == SDL_MOUSEWHEEL_FLIPPED ? -e.wheel.y : e.wheel.y;
        int notches = static_cast<int>(part);
        part -= static_cast<float>(notches);
        if (notches) input_kbm_mouse_wheel(notches);
        break;
    }
    default: break;
    }
}

// The window keeps the pointer (relative mode) while the layout wants it (a middle drag, mouse steer) or the game's look
// has the mouse; Alt held gives the player the look's mouse.
bool mouse_capture_want(void *sdl_window)
{
    SDL_Window *w = static_cast<SDL_Window *>(sdl_window);
    host_text_sync(w);
    if (input_kbm_game_captured()) input_kbm_game_alt((SDL_GetModState() & SDL_KMOD_ALT) != 0); // the look's only (U133)
    cursor_sync(); // the game's pointer (pg_native_cursor), or the arrow while the player has the mouse
    clip_sync(w); // keep-pointer
    return input_kbm_capture_wanted() != 0 && (SDL_GetWindowFlags(w) & SDL_WINDOW_INPUT_FOCUS) != 0;
}

bool mouse_kept() { return g_kept; }
bool mouse_keep() { return g_keep; }
void mouse_keep_set(bool on) { g_keep = on; }

int mouse_option(const char *arg, const char *value)
{
    if (std::strcmp(arg, "--keep-pointer") || !value) return 0;
    g_keep = std::strcmp(value, "off") != 0 && std::strcmp(value, "0") != 0;
    return 2;
}

} // namespace host
