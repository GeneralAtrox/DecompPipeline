/* Fast forward (base.h port_speed*; the user, 2026-11-17, about Dragon Force: "Button to accelerate the game."). While the
 * keyboard's Tab or the controller button the player chose (Input > Controls > Fast forward; R3 until then) is held, or
 * after one press with Game > Fast forward: toggle, a console that offers it (PORT_CONSOLE_SPEED) runs its game
 * port_speed() times as fast on the real clock: 2x, 3x (the default), 4x or as fast as the computer goes, chosen in
 * Game > Fast forward speed. Both are the base's own options (port_speed_options, game_options.c: the menu entries, the
 * settings keys fast-forward and fast-forward-toggle and their flags), live and never recorded; the button is
 * bind-fast-forward.
 *
 * The game's logic is not touched: the console runs its machine's own clock that much faster (port_speed_clock), so the
 * game sees the same time pass between two of its ticks as at normal speed, only sooner; more of its ticks then come
 * between two shown frames. Nothing of it is recorded (the button's bit in a pad is one the game does not read, Tab is no
 * pad's), and it is never on in a check, a replay, a fixed-clock run, online play or wherever the console refuses it
 * (port_speed_allow), so a replay plays exactly as one of a run without it.
 *
 * --fast-forward 2x|3x|4x|max, --fast-forward-toggle on|off (the options'), --fast-forward-test VB+N (a test aid: held from
 * vertical blank VB for N blanks, in a run where it is allowed). Each start and end is logged, with the blanks a second it
 * reached, which is how a run measures it.
 *
 * Nearest existing: clock.c host_fast_begin/host_fast_end (a stretch the player does not see, on the virtual clock) and the
 * Saturn kit's black-screen blanks (sat_sys.c sat_black_frame): both run blanks without waiting, but only where nothing is
 * seen or heard and without the player's say; this is the player's, at a chosen speed, with the picture shown.
 *
 * Game speed (the user, 2026-12-10: "run the game at X game speed. So if i want to set it to 1% speed or 100%", above 100 a
 * bonus): Game > Game speed's presets, 1 % to 400 %, or --game-speed N for any whole percent 1..400 ("37" or "37%"). The
 * game's clock runs at N % of the real one: pace.c's waits take 100/N times as long, and port_speed_clock counts N % of the
 * real time with the remainder kept, so 1 % never rounds to nothing and a change of speed never turns the clock back. A live
 * option like fast forward's: never recorded, and 100 in a check, a replay, a fixed-clock or scripted run, online play and
 * wherever port_speed_allow(0) said no; fast forward, while on, goes at its own speed instead. Away from 100 the sound is
 * dropped (audio_out.c): a console mixes it per tick, so it would come at N % of the device's rate, a buzz of gaps. The
 * menu offers it once the console's waits follow it (port_game_speed_paced: pace.c and port_speed_clock); a console that
 * keeps its own clock (GameCube, the original Xbox) does not, and the entry stays greyed there. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "base.h"
#include "console.h"
#include "game_log.h"
#include "host.h"
#include "session.h"

static const u32 k_speeds[PORT_SPEED_CHOICES] = {2u, 3u, 4u, PORT_SPEED_FREE};
static const char *const k_words[PORT_SPEED_CHOICES] = {"2x", "3x", "4x", "max"};
static const char *const k_labels[PORT_SPEED_CHOICES] = {"&2x", "&3x", "&4x", "&As fast as it goes"};
static const u32 k_pcts[] = {1u, 5u, 10u, 25u, 50u, 75u, 100u, 150u, 200u, 300u, 400u};
#define PCTS 11u
#define PCT_NORMAL 6u
static const char *const k_pct_words[PCTS] = {"1", "5", "10", "25", "50", "75", "100", "150", "200", "300", "400"};
static const char *const k_pct_labels[PCTS] = {"&1%",  "&5%",  "1&0%", "&25%", "50%", "&75%", "100% (&normal)",
                                               "150%", "200%", "&300%", "&400%"};
static int offered(void) { return port_speed_offered(); }
static int game_speed_offered(void);
static const PortOption k_options[] = {
    {"game-speed", "Game", "Game &speed (100% is normal)", PORT_MENU_CHOICE, k_pct_labels, k_pct_words, PCTS, PCT_NORMAL,
     PCT_NORMAL, 0u, game_speed_offered},
    {"fast-forward", "Game", "Fast &forward speed (hold Tab or its button)", PORT_MENU_CHOICE, k_labels, k_words,
     PORT_SPEED_CHOICES, 1u, 1u, 0u, offered},
    {"fast-forward-toggle", "Game", "Fast forward: &toggle (one press on, the next off)", PORT_MENU_CHECK, NULL, NULL, 0u, 0u, 0u,
     0u, offered},
};
const PortOptions port_speed_options = {k_options, 3u}; /* the base's own (game_options.c lists them first) */
static int g_ix_choice = -1, g_ix_toggle = -1, g_was_toggle, g_allowed;
static volatile LONG g_key, g_pad, g_latched, g_gen;
static u32 g_test_from, g_test_n;
static int g_on;
static u32 g_on_vb;
static u64 g_on_us;
static const char *g_why = "";
static int g_ix_pct = -1, g_refused, g_paced; /* refused: port_speed_allow(0); paced: the console's waits follow Game speed */
static u32 g_custom;                          /* --game-speed's percent when it is no preset's, until the menu picks one */
static unsigned g_custom_picks;
static volatile LONG g_pct_shown = 100;

static unsigned choice(void)
{
    int c;
    if (g_ix_choice < 0) g_ix_choice = port_option_find("fast-forward");
    c = port_option_at(g_ix_choice);
    return c >= 0 && c < (int)PORT_SPEED_CHOICES ? (unsigned)c : 1u;
}
static int toggled(void) /* a change in the menu lets go of a press latched before it */
{
    int t;
    if (g_ix_toggle < 0) g_ix_toggle = port_option_find("fast-forward-toggle");
    t = port_option_at(g_ix_toggle) == 1;
    if (t != g_was_toggle) g_was_toggle = t, g_latched = 0;
    return t;
}

int port_speed_option(const char *arg, const char *value)
{
    if (!value) return 0;
    if (!strcmp(arg, "--fast-forward-test")) {
        char *end;
        g_test_from = (u32)strtoul(value, &end, 10);
        g_test_n = *end == '+' ? (u32)strtoul(end + 1, NULL, 10) : 600u;
        return 2;
    }
    return 0;
}

static int pct_ix(void)
{
    if (g_ix_pct < 0) g_ix_pct = port_option_find("game-speed");
    return g_ix_pct;
}

/* --game-speed VALUE (game_options.c; the settings' game-speed= too): a preset's index; else -1, a percent no preset has
 * kept until the menu picks one, or a bad value logged and the speed left as it was. */
int port_game_speed_arg(const char *value)
{
    char *end;
    unsigned long n = strtoul(value, &end, 10);
    if (end != value && *end == '%') end++;
    if (end == value || *end || n < 1u || n > 400u) {
        port_log("speed: --game-speed %s: not a whole percent from 1 to 400, left as it was\n", value);
        return -1;
    }
    g_custom = 0;
    for (unsigned i = 0; i < PCTS; i++)
        if (k_pcts[i] == n) return (int)i;
    g_custom = (u32)n, g_custom_picks = port_option_picks(pct_ix());
    return -1;
}

static u32 chosen(void)
{
    int c = port_option_at(pct_ix());
    if (g_custom && port_option_picks(pct_ix()) == g_custom_picks) return g_custom;
    return c >= 0 && c < (int)PCTS ? k_pcts[c] : 100u;
}
static int speed_live(void) { return !g_refused && !host_fixed_clock() && !session_replaying() && !input_scripted(); }
static int game_speed_offered(void) { return g_paced && speed_live(); }
static u32 shown_pct(void) { return speed_live() ? chosen() : 100u; }
u32 port_game_speed(void) { return g_on ? 100u : shown_pct(); }
u32 port_game_speed_paced(void)
{
    g_paced = 1;
    return port_game_speed();
}

void port_speed_allow(int on)
{
    g_refused = !on;
    g_allowed = on && (port_console.flags & PORT_CONSOLE_SPEED) && !host_fixed_clock() && !session_replaying();
    port_log("speed: fast forward %s (%s, Tab or %s held%s)\n", g_allowed ? "offered" : "not offered in this run",
             k_words[choice()], port_speed_button(), toggled() ? ", toggled" : "");
}

int port_speed_offered(void) { return (port_console.flags & PORT_CONSOLE_SPEED) != 0; }

/* The controller's button as the player set it ("R3", "R3+BACK", "none"). */
const char *port_speed_button(void)
{
    static char text[64];
    return input_bind_text(INPUT_BIND_SPEED, text, sizeof text);
}

static void press(volatile LONG *flag, int down, const char *why)
{
    int was = g_key || g_pad;
    if ((*flag != 0) == (down != 0)) return;
    *flag = down != 0;
    if (down) g_why = why;
    if (toggled() && down && !was) g_latched = !g_latched;
}

void port_speed_key(int down) { press(&g_key, down, "Tab"); }

void port_speed_pads(const HostPad *pad, u32 n)
{
    int held = 0;
    for (u32 p = 0; p < n && !held; p++) held = input_bind_held(INPUT_BIND_SPEED, &pad[p]);
    press(&g_pad, held, "the controller");
}

static void changed(int on, u32 vb)
{
    u64 us = host_ticks(1000000u);
    g_on = on;
    InterlockedIncrement(&g_gen);
    if (on) {
        g_on_vb = vb, g_on_us = us;
        port_log("speed: fast forward on at vertical blank %u (%s, %s)\n", vb, k_words[choice()], g_test_n ? "--fast-forward-test" : g_why);
        game_log_line("speed: fast forward on (%s, %s)", k_words[choice()], g_test_n ? "--fast-forward-test" : g_why);
    } else {
        double ms = (double)(us - g_on_us) / 1000.0, rate = ms > 0 ? (vb - g_on_vb) * 1000.0 / ms : 0;
        port_log("speed: fast forward off at vertical blank %u: %u vertical blanks in %.0f ms, %.1f a second (%.2f times the game's %u)\n",
                 vb, vb - g_on_vb, ms, rate, rate / (port_console.tick_hz ? port_console.tick_hz : 60u), port_console.tick_hz);
        game_log_line("speed: fast forward off (%u vertical blanks in %.0f ms)", vb - g_on_vb, ms);
    }
}

u32 port_speed(void)
{
    u32 vb;
    unsigned c;
    int on, t;
    static unsigned shown = 1u;
    if (!g_allowed) return 1u;
    vb = port_vblank_count();
    t = toggled(), c = choice();
    if (c != shown) shown = c, InterlockedIncrement(&g_gen); /* the title bar's label */
    on = t ? g_latched != 0 : (g_key || g_pad);
    if (g_test_n && vb >= g_test_from && vb - g_test_from < g_test_n) on = 1;
    if (on != g_on) changed(on, vb);
    return on ? k_speeds[c] : 1u;
}

long port_speed_gen(void) /* and logs a change of Game speed (the pump's thread and pace.c's) */
{
    u32 p = shown_pct(), was = (u32)InterlockedExchange(&g_pct_shown, (LONG)p);
    if (p != was) {
        port_log("speed: game speed %u%% (was %u%%)%s\n", p, was, p != 100u ? ", its sound dropped" : "");
        game_log_line("speed: game speed %u%%", p);
        InterlockedIncrement(&g_gen);
    }
    return g_gen;
}

const char *port_speed_label(void)
{
    static char text[32];
    if (!g_on) {
        u32 p = shown_pct();
        if (p == 100u) return "";
        snprintf(text, sizeof text, "Game speed %u%%", p);
        return text;
    }
    switch (choice()) {
    case 0: return "Fast forward 2x";
    case 1: return "Fast forward 3x";
    case 2: return "Fast forward 4x";
    default: return "Fast forward (as fast as it goes)";
    }
}

/* The machine's time from the real clock's: at speed 1 and Game speed 100 % the real time exactly (ahead stays where it
 * was, 0 in a run that never changed speed), at N the time since the last read counted N times; at speed 1 and Game speed
 * P % P hundredths of it, what is under one carried in rem, so a read at 1 % moves nothing but a hundred move one.
 * PORT_SPEED_FREE moves at 1x here, and its kit jumps the clock to the time it would have waited for (c->ahead += the
 * wait). Away from 100 % it never goes back: a kit's own step back of ahead (the Saturn's held loading picture, made for
 * 1x) holds it where it was instead. At 100 % the result is the old one exactly. */
s64 port_speed_clock(PortSpeedClock *c, s64 now, u32 speed)
{
    u32 pct = speed == 1u ? port_game_speed_paced() : 100u;
    s64 d = c->last && now > c->last ? now - c->last : 0, m;
    if (d && speed > 1u && speed != PORT_SPEED_FREE) c->ahead += d * (s64)(speed - 1u);
    else if (d && pct != 100u) {
        s64 num = d * (s64)pct + c->rem;
        c->rem = num % 100, c->ahead += num / 100 - d;
    }
    c->last = now, m = now + c->ahead;
    if (pct != 100u && m < c->shown) c->ahead += c->shown - m, m = c->shown;
    if (m > c->shown) c->shown = m;
    return m;
}
