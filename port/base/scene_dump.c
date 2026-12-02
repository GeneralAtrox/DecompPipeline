/* "Copy agent prompt" (scene_dump.h): the JSON an agent gets, with the frame and the session recording beside it.
 *   task          the game and the scene fields its map names for the task, on one line
 *   problem       empty: the user says what is wrong
 *   how_to_reach  first, with a state: the port.exe command that loads the dump's save state and dumps this frame again (in
 *                 seconds; a Dreamcast's state replays: PORT_CONSOLE_STATE_REPLAY); then the command that replays the session from boot to this frame (session.c), the proof
 *   scene         the vertical blank, the frame, the pad reads, and the map's fields read from guest RAM
 *   files         what to read and edit in this scene (the map's rules), relative to files.root
 *   capture       the files written; build: the version, the executable, the arguments and the launcher
 *   host          the input devices, the output, the frame rate, and the log's warnings and last lines
 * Options: --scene-dump-at V (a dump at vertical blank V), --scene-dir DIR (where; default scene_dumps in the data
 * folder), --stop-at V (exit, code 0, once the frame at vertical blank V is presented and dumped: replays),
 * --watch-ram A@V1:V2 (A hex: logs each write to guest word A, with the stack, in vertical blanks V1 to V2; the same
 * debug-register watch as --lockstep-watch, for a replay that has no lockstep: tools/lockstep.py names the stack),
 * --poke-ram A=V@V1:V2 (A hex, V a byte: writes V to guest address A on each frame of vertical blanks V1 to V2, a test's
 * way to a late scene, such as a stage the game would take a playthrough to reach; both sides of a compare pass it),
 * --scene-state off (no save state with a dump).
 *
 * The dump's save state (U142, base/save_state.h): a dump first asks for <id>.state, written compressed at the kit's next
 * safe point, then dumps the next frame presented, so loading the state and running to that vertical blank shows the
 * dumped frame again. A kit without states (no provider, a build without save_state_slots.c), Game > Save states off,
 * --scene-state off, or no safe point in SCENE_STATE_WAIT blanks: the dump is taken without one and says why. The state
 * is evidence for the fix: the card that closes the dump's U entry deletes it (tools/scene_dump_states.py --delete). */
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "base.h"
#include "console.h"
#include "frame_capture.h"
#include "host.h"
#include "scene_host.h"
#include "scene_json.h"
#include "session.h"

#define PATH_CAP 520u
#define SCENE_STATE_WAIT 60u /* vertical blanks a dump waits for its state's safe point */

/* base/save_state.h: a build without save_state_slots.c takes these (no state with a dump) */
int save_state_file_request(const char *path), save_state_file_status(u32 *vblank, u32 *bytes);
void save_state_file_cancel(void);
int scene_state_none_request(const char *path) { (void)path; return 0; }
int scene_state_none_status(u32 *vblank, u32 *bytes) { (void)vblank; (void)bytes; return -2; } void scene_state_none_cancel(void) {}
#if defined(_M_IX86)
#pragma comment(linker, "/alternatename:_save_state_file_request=_scene_state_none_request")
#pragma comment(linker, "/alternatename:_save_state_file_status=_scene_state_none_status")
#pragma comment(linker, "/alternatename:_save_state_file_cancel=_scene_state_none_cancel")
#else
#pragma comment(linker, "/alternatename:save_state_file_request=scene_state_none_request")
#pragma comment(linker, "/alternatename:save_state_file_status=scene_state_none_status")
#pragma comment(linker, "/alternatename:save_state_file_cancel=scene_state_none_cancel")
#endif

static int g_requested, g_state_off, g_waiting; /* g_state_off: --scene-state off; g_waiting: a dump waits for its state */
static u32 g_at, g_stop, g_wait_vb;
static u32 g_watch_word, g_watch_from, g_watch_to, g_watch_on; /* --watch-ram */
static u32 g_poke_addr, g_poke_value, g_poke_from, g_poke_to, g_poked; /* --poke-ram */
static char g_dir[PATH_CAP];
static clock_t g_wait_t0;
static char g_base[PATH_CAP];        /* the waiting dump's path, without the extension */
typedef struct {
    int have;                        /* 1: <base>.state written */
    u32 vblank, bytes; const char *why; /* none: why */
} DumpState;

int scene_dump_option(const char *arg, const char *value)
{
    if (!value) return 0;
    if (!strcmp(arg, "--scene-dump-at")) g_at = (u32)strtoul(value, NULL, 10);
    else if (!strcmp(arg, "--scene-dir")) strcpy_s(g_dir, sizeof g_dir, value);
    else if (!strcmp(arg, "--stop-at")) g_stop = (u32)strtoul(value, NULL, 10);
    else if (!strcmp(arg, "--scene-state")) g_state_off = !strcmp(value, "off");
    else if (!strcmp(arg, "--watch-ram")) {
        if (sscanf_s(value, "%x@%u:%u", &g_watch_word, &g_watch_from, &g_watch_to) != 3) exit(2);
    } else if (!strcmp(arg, "--poke-ram")) {
        if (sscanf_s(value, "%x=%u@%u:%u", &g_poke_addr, &g_poke_value, &g_poke_from, &g_poke_to) != 4 || g_poke_value > 0xffu)
            exit(2);
    } else return 0;
    return 2;
}

void scene_dump_request(void) { g_requested = 1; }

/* An argument for the replay command: this run's option and value, if it had one (a file: absolute, for any folder). */
void scene_carry(Json *c, const char *opt, int file)
{
    char full[PATH_CAP];
    const char *v = host_arg(opt);
    if (v) json_f(c, file ? " %s \"%s\"" : " %s %s", opt, file ? scene_full_path(v, full, sizeof full) : v);
}

/* The command that replays the recording rec to the frame presented at vertical blank stop, as plain text (the caller
 * frees it); the game log (game_log.c) prints it after a crash. */
char *scene_replay_command(const char *rec, const char *rdir, u32 frame, u32 stop)
{
    Json c = {0};
    char exe[PATH_CAP];
    scene_exe_path(exe, sizeof exe);
    json_f(&c, "\"%s\"", exe);
    PortView v;
    console_view(&v);
    console_replay_args(&c, 0); /* the console's own options before the replay (the disc) */
    json_f(&c, " --replay \"%s\"%s --present tick --headless --size %ux%u", rec, port_console.no_replay ? "" : " --fixed-clock 1",
           v.out_w, v.out_h);
    if (v.warp) json_put(&c, " --warp");
    console_replay_args(&c, 1); /* and after it */
    json_f(&c, " --record off --seconds %u --stop-at %u --log \"%s\\port.log\" --dump-dir \"%s\" --dump-frames %u",
           stop / (port_console.replay_fps ? port_console.replay_fps : 150u) + 60u, stop, rdir, rdir, frame);
    return c.p;
}

/* The command that loads the dump's state and dumps the frame at vertical blank vb again into rdir (the state route) */
static char *scene_state_command(const char *state, const char *rdir, u32 vb)
{
    Json c = {0};
    char exe[PATH_CAP];
    PortView v;
    scene_exe_path(exe, sizeof exe);
    console_view(&v);
    json_f(&c, "\"%s\"", exe);
    console_replay_args(&c, 0);
    json_f(&c, " --state-load \"1:%s\"%s --present tick --headless --size %ux%u", state, port_console.no_replay ? "" : " --fixed-clock 1",
           v.out_w, v.out_h);
    if (v.warp) json_put(&c, " --warp");
    console_replay_args(&c, 1);
    json_f(&c, " --record off --seconds %u --scene-state off --scene-dir \"%s\" --scene-dump-at %u --stop-at %u --log \"%s\\state.log\"",
           port_console.flags & PORT_CONSOLE_STATE_REPLAY ? vb / (port_console.replay_fps ? port_console.replay_fps : 150u) + 60u : 120u,
           rdir, vb, vb, rdir);
    return c.p;
}

static void strings(Json *j, char *const *list, int n)
{
    json_put(j, "[");
    for (int i = 0; i < n; i++) {
        if (i) json_put(j, ", ");
        json_str(j, list[i], 2048);
    }
    json_put(j, "]");
}

static void document(Json *j, const char *base, u32 frame, int bmp, int rec, const DumpState *st)
{
    char exe[PATH_CAP], env[PATH_CAP], path[PATH_CAP], rdir[PATH_CAP];
    int argc = 0;
    char *const *argv = host_args(&argc);
    PortView v;
    scene_exe_path(exe, sizeof exe);
    sprintf_s(rdir, sizeof rdir, "%s_replay", base);
    json_put(j, "{\n  \"format\": \"dcport_scene_dump_v1\",\n  \"task\": ");
    Json task = {0};
    json_f(&task, "%s", port_console.game);
    for (u32 i = 0; i < scene_task_count; i++) {
        const SceneField *f = scene_field(scene_task_keys[i]);
        if (!f) continue;
        json_f(&task, "%s%s ", i ? "; " : ": ", f->key);
        scene_field_value(&task, f, 1);
    }
    json_str(j, task.p, 4096);
    free(task.p);
    json_put(j, ",\n  \"problem\": \"\",\n  \"how_to_reach\": [\n    ");
    if (st->have) {
        sprintf_s(path, sizeof path, "%s.state", base);
        char *cmd = scene_state_command(path, rdir, port_vblank_count());
        json_str(j, cmd, 8192);
        free(cmd);
        json_f(j, ",\n    \"That loads this dump's save state (capture.state, made at vertical blank %u, just before this frame)%s runs "
                  "without a window to vertical blank %u, where it dumps the frame again into the _replay folder (a .json and a .bmp: "
                  "compare the .bmp with capture.screenshot), and stops (exit code 0)%s. It loads on any build of this game "
                  "with the same translated code, so a rebuilt game.exe with a fix in native or kit code takes it (the log notes the other "
                  "build); another game or disc, other translated code or another state format refuse it, and the log says why. Nothing "
                  "is pressed after the state's moment, and the game's native code starts from boot, not from the state. The replay "
                  "below is the proof.\",\n    ", st->vblank, port_console.flags & PORT_CONSOLE_STATE_REPLAY ? ": this console's state is the session's recording from boot, replayed on the "
                  "fixed clock to that moment (as long as the replay below takes), where the log's 'state: check' line says whether the "
                  "machine matches the hashes the state holds. It then" : " and", port_vblank_count(), port_console.flags & PORT_CONSOLE_STATE_REPLAY ? "" : ", in seconds");
    } else if (st->why) {
        json_f(j, "\"No save state with this dump (%s): the replay below reaches the frame.\",\n    ", st->why);
    }
    if (rec) {
        sprintf_s(path, sizeof path, "%s.ptrec", base);
        char *cmd = scene_replay_command(path, rdir, frame, port_vblank_count());
        json_str(j, cmd, 8192);
        free(cmd);
        if (port_console.no_replay)
            json_f(j, ",\n    \"The fixed-clock replay cannot reach this frame yet for %s: %s. So that command replays this session's recording "
                      "(the .ptrec) on the real clock, without a window, to frame %u, and writes it as frame_%06u.png in the _replay folder. It "
                      "reaches the frame, but the picture is near this scene, not the same pixel for pixel. It stops there (exit code 0); add "
                      "--scene-dump-at %u for a dump of that run.\"",
                   port_console.game, port_console.no_replay, frame, frame, port_vblank_count());
        else
        json_f(j, ",\n    \"That replays this session from boot (the .ptrec recording) on the fixed clock, without a "
                  "window, to frame %u (vertical blank %u), and writes it as frame_%06u.png in the _replay folder: "
                  "it matches capture.screenshot (the .bmp) pixel for pixel. It stops there (exit code 0); add "
                  "--scene-dump-at %u for this dump again, or drop --headless and --stop-at and add --live-input on to watch and play on (the real keyboard and pads are read only then).\"",
               frame, port_vblank_count(), frame, port_vblank_count());
    } else {
        json_put(j, "\"No session recording (--record off, or it was cut short): reach the scene by playing.\"");
    }
    json_put(j, ",\n    ");
    json_str(j, "Play it live: build.command_line.", 64);
    json_put(j, "\n  ],\n  \"scene\": {\n");
    json_f(j, "    \"vblank\": %u,\n    \"frame\": %u,\n    \"pad_reads\": %u,\n    \"replaying\": %s", port_vblank_count(),
           frame, session_reads(), session_replaying() ? "true" : "false");
    for (u32 i = 0; i < scene_field_count; i++) {
        json_f(j, ",\n    \"%s\": ", scene_fields[i].key);
        scene_field_value(j, &scene_fields[i], 0);
    }
    console_scene_extra(j); /* the console's own state (a Saturn's VDP registers) */
    json_put(j, "\n  },\n  \"files\": {\n    \"root\": ");
    json_str(j, scene_root, PATH_CAP);
    json_put(j, ",\n    \"read\": ");
    scene_file_list(j, 0);
    json_put(j, ",\n    \"edit\": ");
    scene_file_list(j, 1);
    json_put(j, ",\n    \"note\": \"edit is a suggestion: trim it. Never hand-edit decompiled (readable) C.\"\n  },\n");
    json_put(j, "  \"capture\": {\n    \"json\": ");
    sprintf_s(path, sizeof path, "%s.json", base);
    json_str(j, path, PATH_CAP);
    sprintf_s(path, sizeof path, "%s.bmp", base);
    json_put(j, ",\n    \"screenshot\": ");
    json_str(j, bmp ? path : "", PATH_CAP);
    sprintf_s(path, sizeof path, "%s.ptrec", base);
    json_put(j, ",\n    \"recording\": ");
    json_str(j, rec ? path : "", PATH_CAP);
    sprintf_s(path, sizeof path, "%s.state", base);
    json_put(j, ",\n    \"state\": ");
    json_str(j, st->have ? path : "", PATH_CAP);
    if (st->have)
        json_f(j, ",\n    \"state_vblank\": %u,\n    \"state_bytes\": %u,\n    \"state_note\": \"evidence for the fix: the card that "
                  "closes this dump's U entry deletes it (tools/scene_dump_states.py --delete); the .json, .ptrec and .bmp stay\"",
               st->vblank, st->bytes);
    json_put(j, ",\n    \"replay_folder\": ");
    json_str(j, rdir, PATH_CAP);
    if (port_console.flags & PORT_CONSOLE_FCAP) {
        sprintf_s(path, sizeof path, "%s_frame", base);
        json_put(j, ",\n    \"frame_capture\": ");
        json_str(j, path, PATH_CAP);
        json_put(j, ",\n    \"frame_capture_note\": \"the next frame recorded draw by draw (frame_capture.h): every draw, skipped draw and why, "
                    "clear, resolve with a picture of the target, target switch and present, in order. Read it first with python "
                    "port/tools/frame_capture_view.py <folder>\"");
    }
    json_put(j, ",\n    \"log\": ");
    json_str(j, port_log_path()[0] ? scene_full_path(port_log_path(), path, sizeof path) : "", PATH_CAP);
    json_put(j, "\n  },\n  \"build\": {\n    \"version\": ");
    json_str(j, port_console.version, 256);
    json_put(j, ",\n    \"exe\": ");
    json_str(j, exe, PATH_CAP);
    json_put(j, ",\n    \"command_line\": ");
    json_str(j, scene_command_line(), 8192);
    json_put(j, ",\n    \"arguments\": ");
    strings(j, argv + 1, argc - 1); /* the defaults, the saved settings, then the command line (host_main.cpp) */
    json_put(j, ",\n    \"launcher\": ");
    json_str(j, scene_env("PHANGRADE_SETTINGS", env, sizeof env) ? "Phangrade" : "", 16);
    json_put(j, "\n  },\n  \"host\": {\n    \"input_devices\": [");
    for (int i = 0; i < input_device_count(); i++) {
        if (i) json_put(j, ", ");
        json_str(j, input_device_desc(i), 256);
    }
    console_view(&v);
    json_f(j, "],\n    \"output\": \"%ux%u\",\n    \"frame_size\": \"%ux%u\",\n    \"window\": ", v.out_w, v.out_h,
           v.frame_w, v.frame_h);
    json_str(j, v.headless ? "headless" : host_window_state(), 32);
    json_f(j, ",\n    \"present\": \"%s\",\n    \"frames_a_second\": %.1f,\n", v.interp ? "interp" : "tick",
           (double)v.presented_fps);
    scene_log_lists(j, port_log_path(), "    ");
    json_put(j, "\n  }\n}\n");
}

/* The dump's path without its extension: <dir>\\<stamp>, or <stamp>_N for a second dump in one second. 0: no folder. */
static int dump_base(char *base)
{
    char dir[PATH_CAP], stamp[32], path[PATH_CAP];
    FILE *f = NULL;
    sprintf_s(path, sizeof path, "%s", g_dir[0] ? g_dir : host_data_folder());
    if (!g_dir[0]) strcat_s(path, sizeof path, "\\scene_dumps");
    scene_full_path(path, dir, sizeof dir);
    if (!scene_make_dir(dir)) {
        port_log("scene: cannot make the folder %s\n", dir);
        return 0;
    }
    scene_stamp(stamp, sizeof stamp);
    sprintf_s(base, PATH_CAP, "%s\\%s", dir, stamp);
    for (int n = 2; n < 100; n++) { /* two dumps in one second (a .state alone: a dump that wrote its state first) */
        int taken = 0;
        for (int k = 0; k < 2 && !taken; k++) {
            sprintf_s(path, sizeof path, k ? "%s.state" : "%s.json", base);
            if (!fopen_s(&f, path, "rb") && f) taken = 1, fclose(f);
            f = NULL;
        }
        if (!taken) break;
        sprintf_s(base, PATH_CAP, "%s\\%s_%d", dir, stamp, n);
    }
    return 1;
}

static void dump(u32 frame, const char *base, const DumpState *st, clock_t t0)
{
    char path[PATH_CAP], env[PATH_CAP];
    Json j = {0};
    FILE *f = NULL;
    port_log_flush(); /* the dump quotes the log's tail */
    sprintf_s(path, sizeof path, "%s.bmp", base);
    int bmp = console_capture_bmp(path);
    sprintf_s(path, sizeof path, "%s.ptrec", base);
    char header[1024];
    sprintf_s(header, sizeof header, "%s\nframe %u vblank %u\n", port_console.version, frame, port_vblank_count());
    int rec = session_write(path, header);
    sprintf_s(path, sizeof path, "%s_replay", base);
    if (rec) scene_make_dir(path);
    if (port_console.flags & PORT_CONSOLE_FCAP) { /* the next frame, draw by draw (frame_capture.c) */
        sprintf_s(path, sizeof path, "%s_frame", base);
        if (scene_make_dir(path)) fcap_arm(path);
    }
    document(&j, base, frame, bmp, rec, st);
    sprintf_s(path, sizeof path, "%s.json", base);
    if (!j.p || fopen_s(&f, path, "wb") || !f || fwrite(j.p, 1, j.n, f) != j.n) {
        port_log("scene: cannot write %s\n", path);
    }
    if (f) fclose(f);
    /* The clipboard holds a prompt: one instruction line (as Phangrade's crash prompt leads), the JSON, then
     * Phangrade's context for the run. */
    Json prompt = {0};
    json_f(&prompt, "The game \"%s\" (%s port) shows a problem at the frame captured below. Read the user's "
                    "description of it, then investigate with this scene dump (how_to_reach replays the session to "
                    "this frame).\n\n", port_console.game, port_console.name);
    if (j.p) json_put(&prompt, j.p);
    const char *ctx = scene_env("PHANGRADE_AGENT_CONTEXT", env, sizeof env);
    u32 size = 0;
    char *extra = ctx ? scene_read_file(ctx, 1u << 20, &size) : NULL; /* read now: Phangrade rewrites it */
    if (extra && size) {
        json_put(&prompt, "\nPhangrade context for this run:\n");
        json_put(&prompt, extra);
    }
    free(extra);
    int clip = j.p && prompt.p && scene_clipboard(prompt.p);
    free(prompt.p);
    port_log("scene: dumped %s.json at frame %u (vertical blank %u)%s%s%s; save state: %s%s, %.0f ms from the request\n", base, frame,
             port_vblank_count(), clip ? ", copied to the clipboard" : ", NOT copied to the clipboard", bmp ? "" : ", no frame image",
             rec ? "" : ", no session recording", st->have ? "written" : "none", st->have ? "" : st->why ? st->why : "",
             (double)(clock() - t0) * 1000.0 / CLOCKS_PER_SEC);
    free(j.p);
}

void scene_dump_poll(u32 frame)
{
    if (g_at && port_vblank_count() >= g_at) {
        g_at = 0;
        g_requested = 1;
    }
    if (g_poke_addr) {
        u32 v = port_vblank_count();
        if (v >= g_poke_from && v <= g_poke_to) {
            if (!console_poke(g_poke_addr, (u8)g_poke_value)) {
                port_log("scene: --poke-ram %x is not in the game's memory\n", g_poke_addr);
                g_poke_addr = 0;
            } else if (!g_poked++) {
                port_log("scene: --poke-ram %x=%u from vertical blank %u\n", g_poke_addr, g_poke_value, v);
            }
        }
    }
    if (g_watch_word) {
        u32 v = port_vblank_count();
        if (v >= g_watch_from && v <= g_watch_to) { /* re-armed each frame: the hit limit is per frame */
            console_watch(g_watch_word, v);
            g_watch_on = 1;
        } else if (g_watch_on && v > g_watch_to) {
            console_watch(0, v);
            g_watch_on = 0;
            g_watch_word = 0;
        }
    }
    if (g_fcap_on) fcap_frame_end(frame); /* a frame recorded since the last dump is written now (PORT_CONSOLE_FCAP only) */
    if (port_extra_drawing()) return;
    if (g_requested && !g_waiting) {
        g_requested = 0;
        g_wait_t0 = clock();
        if (dump_base(g_base)) {
            char path[PATH_CAP];
            sprintf_s(path, sizeof path, "%s.state", g_base);
            if (!g_state_off && save_state_file_request(path)) {
                g_waiting = 1, g_wait_vb = port_vblank_count();
            } else {
                DumpState st = {0, 0, 0, g_state_off ? "--scene-state off" : "this build or its settings take no save states"};
                dump(frame, g_base, &st, g_wait_t0);
            }
        }
    }
    if (g_waiting) {
        DumpState st = {0, 0, 0, NULL};
        int s = save_state_file_status(&st.vblank, &st.bytes);
        if (s == 1) {
            st.have = 1, g_waiting = 0;
            dump(frame, g_base, &st, g_wait_t0);
        } else if (s < 0 || port_vblank_count() - g_wait_vb >= SCENE_STATE_WAIT) {
            if (s == 0) save_state_file_cancel();
            st.why = s < 0 ? "the state could not be written: the log says why" : "no moment to write the state in 60 vertical blanks";
            g_waiting = 0;
            dump(frame, g_base, &st, g_wait_t0);
        }
    }
    if (g_stop && port_vblank_count() >= g_stop && !g_requested && !g_waiting) port_exit("--stop-at reached", 0);
}
