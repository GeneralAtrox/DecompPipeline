/* The Dreamcast's save states (base/save_state.h), replayed from boot. A Saturn state writes the machine down and resumes
 * it in place (its interpreter resumes the open frames); a Dreamcast game is translated to native code whose call stack is
 * the host's (and host fibers, sdk/lib_ctx.c), and the SDK it runs on (Kamui, ADX, GD-ROM, movies) keeps host heap
 * pointers, so nothing can resume an open frame. What the kit already has instead is the session recording (base/session.c):
 * everything the run took from outside, from boot, which replays the run exactly. So a state is that recording, and a
 * load replays it:
 *   REPLAY   the session recording from boot to the state's vertical blank (session_write: a .ptrec file whole)
 *   CHECK    that vertical blank and hashes of what pins the machine there: main RAM and the extra RAM (1 MB pages), the
 *            SH-4 registers and rand's state, the AICA's registers and sound RAM, and the video RAM (1 MB pages)
 * A save is made at the start of a vertical blank (dc_state_vblank, called by runtime/host.c's wait as the blank is
 * counted), before anything that blank reads, so the recording so far ends exactly there. It is refused, and the log
 * says why, when the run keeps no recording (--record off) or it was cut short (past its size limit).
 *
 * A load is a replay: the REPLAY block becomes <data>\states\resume.ptrec and the run takes --replay it --replay-until N:
 *   - at start (--state-load VB:SLOT or VB:FILE, which the base parses; VB is not used: the replay starts at boot): the
 *     options are set here, before the game starts; a run on the fixed clock (a check) stays on it to the end, a play run
 *     gets --fast-until N and --live-input on, the way Help > Resume before the last crash starts one (host_resume.cpp);
 *   - in a play run (File > Load state, F8): the game starts again, as File > Restart does, with --state-resume 1, which
 *     takes the files this run wrote (port_start_again; the new run waits for this one to end).
 * --replay, --replay-until and --fast-until given beside a state load are ignored: the load sets them. At vertical blank N
 * the CHECK hashes are compared and the log says whether the machine is the state's, or which parts differ. The run then
 * records from boot as any run does, so a state saved after a load holds the whole recording again.
 * The game's own save: while the replay runs in a play run, save files are written to <data>\states\replay-saves, never to
 * the real ones (the replay writes what the recorded run wrote, older than the card now); the real folder is back at N.
 * A load takes as long as replaying the recording on the fixed clock (the log gives the time at the check). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "port.h"
#include "platform.h"
#include "aica.h"
#include "aica_arm.h"
#include "port_dispatch.h"
#include "save_state.h"
#include "session.h"
#include "game_log.h"
#include "host.h"
#include "path_utf8.h"

u8 *pvr_vram(void); /* pvr/pvr_state.c */

#define DC_STATE_LAYOUT 1u
#define DC_VRAM_SIZE 0x800000u /* pvr/pvr.h PVRX_VRAM_SIZE */
#define PAGE 0x100000u
enum { RAM_PAGES = GUEST_RAM_SIZE / PAGE, VRAM_PAGES = DC_VRAM_SIZE / PAGE };
enum { P_RAM = 0, P_XRAM = P_RAM + RAM_PAGES, P_SH4 = P_XRAM + RAM_PAGES, P_AREG, P_ARAM, P_VRAM, NPARTS = P_VRAM + VRAM_PAGES };
typedef struct {
    u32 vblank, parts;
    u64 h[NPARTS];
} Check;

static int g_at_point;                 /* a save is only made at dc_state_vblank */
static int g_resume;                   /* --state-resume 1: the files a play run's load wrote */
static int g_ignored;                  /* --replay / --replay-until / --fast-until dropped beside a load */
static Check g_check;
static int g_check_due;
static LARGE_INTEGER g_t0;
static char g_save_dir_was[MAX_PATH];
static int g_saves_moved;

static void states_path(char *out, size_t cap, const char *name)
{
    const char *data = host_data_folder();
    if (data && *data) port_create_directory(data, NULL); /* a run without --data-directory: the folder may not be there yet */
    snprintf(out, cap, "%s\\states", data && *data ? data : ".");
    port_create_directory(out, NULL);
    if (name) {
        size_t n = strlen(out);
        snprintf(out + n, cap - n, "\\%s", name);
    }
}

static u8 *read_file(const char *path, u32 *size)
{
    FILE *f = NULL;
    u8 *p = NULL;
    long n;
    *size = 0;
    if (fopen_s(&f, path, "rb") || !f) return NULL;
    n = fseek(f, 0, SEEK_END) == 0 ? ftell(f) : -1;
    if (n > 0 && (p = (u8 *)malloc((size_t)n)) != NULL && (fseek(f, 0, SEEK_SET) || fread(p, 1, (size_t)n, f) != (size_t)n)) free(p), p = NULL;
    fclose(f);
    if (p) *size = (u32)n;
    return p;
}

static int write_file(const char *path, const void *p, u32 n)
{
    FILE *f = NULL;
    int ok;
    if (fopen_s(&f, path, "wb") || !f) return 0;
    ok = fwrite(p, 1, n, f) == n;
    return (fclose(f) == 0) && ok;
}

static u64 hash64(const void *p, u32 n) /* FNV-1a over 64-bit words, then the tail */
{
    const u8 *b = (const u8 *)p;
    u64 h = 1469598103934665603ull, w;
    u32 i = 0;
    for (; i + 8u <= n; i += 8u) memcpy(&w, b + i, 8), h = (h ^ w) * 1099511628211ull;
    for (; i < n; i++) h = (h ^ b[i]) * 1099511628211ull;
    return h;
}

static void check_make(Check *c, u32 vblank)
{
    const u8 *ram = (const u8 *)(uintptr_t)GUEST_RAM_BASE, *snd = aica_ram(), *vram = pvr_vram();
    u8 regs[256];
    u32 n = sh4_rt_regs(regs, sizeof regs - 4u), r = port_rand_state();
    memset(c, 0, sizeof *c);
    c->vblank = vblank, c->parts = NPARTS;
    for (u32 i = 0; i < RAM_PAGES; i++) c->h[P_RAM + i] = hash64(ram + i * PAGE, PAGE);
#if PORT_EXTRA_RAM
    for (u32 i = 0; i < RAM_PAGES; i++) c->h[P_XRAM + i] = hash64((const u8 *)(uintptr_t)GUEST_EXTRA_BASE + i * PAGE, PAGE);
#endif
    memcpy(regs + n, &r, 4);
    c->h[P_SH4] = hash64(regs, n + 4u);
    c->h[P_AREG] = hash64(g_aica_regs, AICA_REG_SIZE);
    c->h[P_ARAM] = snd ? hash64(snd, AICA_RAM_SIZE) : 0;
    for (u32 i = 0; vram && i < VRAM_PAGES; i++) c->h[P_VRAM + i] = hash64(vram + i * PAGE, PAGE);
}

/* At vertical blank N of a load: the machine against the state's hashes, logged */
static void check_compare(void)
{
    Check now;
    LARGE_INTEGER t1, fq;
    char text[600] = "";
    int n = 0, differ = 0;
    static const struct { int at, count; const char *name; } k[] = {
        {P_RAM, RAM_PAGES, "main RAM page"}, {P_XRAM, RAM_PAGES, "extra RAM page"}, {P_SH4, 1, "SH-4 registers and rand"},
        {P_AREG, 1, "AICA registers"}, {P_ARAM, 1, "AICA sound RAM"}, {P_VRAM, VRAM_PAGES, "video RAM page"}};
    check_make(&now, g_check.vblank);
    QueryPerformanceCounter(&t1), QueryPerformanceFrequency(&fq);
    for (int i = 0; i < (int)(sizeof k / sizeof k[0]); i++)
        for (int p = 0; p < k[i].count; p++)
            if (now.h[k[i].at + p] != g_check.h[k[i].at + p]) {
                differ++;
                if (n >= 0 && n < (int)sizeof text - 80)
                    n += k[i].count > 1 ? snprintf(text + n, sizeof text - (size_t)n, "%s%s %d", n ? "; " : "", k[i].name, p)
                                        : snprintf(text + n, sizeof text - (size_t)n, "%s%s", n ? "; " : "", k[i].name);
            }
    double s = (double)(t1.QuadPart - g_t0.QuadPart) / (double)fq.QuadPart;
    if (!differ) {
        port_log("state: check at vertical blank %u: the machine is the state's (%d hashes: RAM, SH-4, AICA, video RAM); "
                 "replayed from boot in %.1f s (%.0f vertical blanks a second)\n", g_check.vblank, NPARTS, s, g_check.vblank / (s > 0 ? s : 1));
        game_log_line("state: loaded; the machine at vertical blank %u is the state's (replayed in %.1f s)", g_check.vblank, s);
    } else {
        port_log("state: check at vertical blank %u: DIFFERS from the state in %d of %d parts: %s; replayed from boot in %.1f s\n",
                 g_check.vblank, differ, NPARTS, text, s);
        game_log_line("state: loaded, but the machine at vertical blank %u differs from the state's: %s", g_check.vblank, text);
    }
}

static int dc_save(SaveStateOut *o)
{
    char path[MAX_PATH], header[256];
    u32 n = 0, vb = port_vblank_count();
    u8 *rec;
    Check c;
    int ok;
    if (!g_at_point) return 0;
    states_path(path, sizeof path, "save.ptrec");
    snprintf(header, sizeof header, "%s\nsave state at vblank %u\n", port_console.version, vb);
    if (!session_write(path, header)) {
        port_delete_file(path);
        port_log("state: not saved: a Dreamcast state is the session recording from boot, and this run keeps none (--record off) "
                 "or it was cut short\n");
        game_log_line("state: not saved: this run keeps no whole session recording (--record off, or past its size limit)");
        return 0;
    }
    rec = read_file(path, &n);
    port_delete_file(path);
    if (!rec) return 0;
    check_make(&c, vb);
    ok = save_state_block(o, "REPLAY", 1, rec, n) && save_state_block(o, "CHECK", 1, &c, sizeof c);
    free(rec);
    return ok;
}

/* The state's REPLAY and CHECK as <data>\states\resume.ptrec and resume.check: 1 written, 0 not a whole state, -1 not written */
static int resume_files(const SaveStateIn *in)
{
    char rec[MAX_PATH], chk[MAX_PATH];
    u32 rn = 0, cn = 0;
    const u8 *r = save_state_find(in, "REPLAY", 1, &rn), *c = save_state_find(in, "CHECK", 1, &cn);
    Check k;
    if (!r || rn < 24u || memcmp(r, "PORTREC1", 8) || !c || cn != sizeof k) return 0;
    memcpy(&k, c, sizeof k);
    if (k.parts != NPARTS || !k.vblank) return 0;
    states_path(rec, sizeof rec, "resume.ptrec"), states_path(chk, sizeof chk, "resume.check");
    return write_file(rec, r, rn) && write_file(chk, c, cn) ? 1 : -1;
}

static void clear_folder(const char *dir)
{
    char pat[MAX_PATH], f[MAX_PATH];
    WIN32_FIND_DATAA d;
    HANDLE h;
    snprintf(pat, sizeof pat, "%s\\*", dir);
    if ((h = port_find_first_file(pat, &d)) == INVALID_HANDLE_VALUE) return;
    do
        if (!(d.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) snprintf(f, sizeof f, "%s\\%s", dir, d.cFileName), port_delete_file(f);
    while (port_find_next_file(h, &d));
    FindClose(h);
}

/* The run replays resume.ptrec to the state's vertical blank: the options a load sets, before the game starts */
static void resume_start(void)
{
    char rec[MAX_PATH], chk[MAX_PATH], until[16];
    u32 n = 0;
    u8 *c;
    states_path(rec, sizeof rec, "resume.ptrec"), states_path(chk, sizeof chk, "resume.check");
    c = read_file(chk, &n);
    if (!c || n != sizeof g_check) {
        free(c);
        port_log("state: %s cannot be read: no state is loaded\n", chk);
        return;
    }
    memcpy(&g_check, c, sizeof g_check);
    free(c);
    session_option("--replay", rec);
    if (!session_replaying()) {
        port_log("state: the state's recording %s cannot be replayed: no state is loaded\n", rec);
        return;
    }
    snprintf(until, sizeof until, "%u", g_check.vblank);
    session_option("--replay-until", until);
    if (!host_fixed_clock()) { /* a play run: fast to there, then the player plays on (host_resume.cpp's way) */
        char saves[MAX_PATH];
        host_set_fixed_clock(1);
        host_set_fast_until(g_check.vblank);
        input_live_option("--live-input", "on");
        strcpy_s(g_save_dir_was, sizeof g_save_dir_was, host_arg("--save-dir") ? host_arg("--save-dir") : "");
        states_path(saves, sizeof saves, "replay-saves");
        port_create_directory(saves, NULL);
        clear_folder(saves);
        host_set_save_dir(saves);
        g_saves_moved = 1;
    }
    g_check_due = 1;
    QueryPerformanceCounter(&g_t0);
    port_log("state: loading by replay: %s from boot to vertical blank %u on the fixed clock, then %s\n", rec, g_check.vblank,
             host_fast_until() ? "real time and the real pads (--fast-until, --live-input on)" : "the run's own clock and input");
}

static int dc_load(const SaveStateIn *in)
{
    if (resume_files(in) <= 0) return 0;
    game_log_line("state: a Dreamcast state is replayed from boot: the game starts again with it (--state-resume 1)");
    if (!port_start_again("--state-resume 1")) return 0;
    if (!host_window_hwnd()) port_exit("state: the game started again to load a state", 0);
    return 1;
}

static const char *dc_identity(void)
{
    static char id[96];
    if (!id[0]) { /* FNV-1a over the translated functions' guest addresses */
        u32 h = 2166136261u;
        int n = 0;
        for (int c = 0; c < port_dispatch_nchunks; c++)
            for (int i = 0; i < *port_dispatch_chunks[c].n; i++, n++)
                for (unsigned b = 0; b < 4; b++) h = (h ^ (u8)(port_dispatch_chunks[c].rows[i].addr >> (8 * b))) * 16777619u;
        snprintf(id, sizeof id, "dreamcast state %u; %.40s; %d functions %08x", DC_STATE_LAYOUT, port_console.game, n, h);
    }
    return id;
}

static const SaveStateProvider k_provider = {dc_identity, dc_save, dc_load};

int dc_state_option(const char *arg, const char *value)
{
    if (!strcmp(arg, "--state-resume") && value) return g_resume = strcmp(value, "0") != 0, 2;
    if (value && (!strcmp(arg, "--replay") || !strcmp(arg, "--replay-until") || !strcmp(arg, "--fast-until")) &&
        (host_arg("--state-resume") || host_arg("--state-load")))
        return g_ignored++, 2;
    return save_state_test_option(arg, value);
}

void dc_state_start(void)
{
    const char *load = save_state_test_load(), *why = NULL;
    save_state_provider(&k_provider);
    if (g_ignored) port_log("state: %d --replay / --replay-until / --fast-until option(s) ignored: a state load sets them\n", g_ignored);
    if (g_resume) {
        if (load) port_log("state: --state-load %s ignored: --state-resume loads the state the last run wrote\n", load);
        resume_start();
        return;
    }
    if (!load) return;
    SaveStateIn *in = save_state_open(load, &why);
    if (!in) {
        port_log("state: %s refused: %s\n", load, why ? why : "not there");
        game_log_line("state: %s refused: %s", load, why ? why : "not there");
        return;
    }
    if (save_state_note(in)) port_log("state: %s: %s\n", load, save_state_note(in));
    int ok = resume_files(in);
    save_state_free(in);
    if (ok < 0) port_log("state: %s not loaded: its recording could not be written to the data folder's states\n", load);
    else if (!ok) {
        port_log("state: %s refused: it holds no whole recording and check (not a Dreamcast state of this layout)\n", load);
        return;
    }
    resume_start();
}

void dc_state_vblank(u32 vblank)
{
    if (g_check_due && vblank >= g_check.vblank) {
        g_check_due = 0;
        if (g_saves_moved) host_set_save_dir(g_save_dir_was), g_saves_moved = 0;
        check_compare();
    }
    save_state_tick(vblank);
    if (!save_state_pending) return;
    g_at_point = 1;
    save_state_poll(); /* a load in a play run starts the game again (dc_load): nothing to resume here */
    g_at_point = 0;
}
