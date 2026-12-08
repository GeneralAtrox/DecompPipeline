/* Save states: the slots (<data>\states\slotN.state), the requests the kit does at its safe point, F5 / F8, File's
 * entries, Game > Save states and the test aid --state-save / --state-load (save_state.h). The file itself: save_state.c.
 * The game's own save is never touched here. */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/stat.h>
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <compressapi.h>
#include "save_state.h"
#include "host.h"
#include "game_log.h"
#include "session.h"
#include "perf.h"
#include "path_utf8.h"
#pragma comment(lib, "cabinet.lib")

const char *host_online_locked(void); /* host_online.cpp: why a match locks the entries that change the game, or NULL */
void host_notice(const char *utf8);   /* host_notice.cpp: a line over the game's window for a few seconds */
void save_state_notice_none(const char *utf8) { (void)utf8; } /* a build without host_notice.cpp (a kit test) */
#if defined(_M_IX86)
#pragma comment(linker, "/alternatename:_host_notice=_save_state_notice_none")
#else
#pragma comment(linker, "/alternatename:host_notice=save_state_notice_none")
#endif

/* A slot's outcome: on screen (short, in the player's words) and in the log (as before) */
static void say(const char *screen, const char *fmt, ...)
{
    char line[600];
    va_list a;
    va_start(a, fmt);
    vsnprintf(line, sizeof line, fmt, a);
    va_end(a);
    game_log_line("%s", line);
    if (screen) host_notice(screen);
}

volatile long save_state_pending; /* kind << 8 | slot, 0: none */
static int g_slot;                /* F5 / F8's: the slot last saved or loaded */
static int g_test;                /* --state-save / --state-load given: asked in any run, a check's too */
static u32 g_test_vb[2];
static int g_test_slot[2], g_test_due[2];
enum { FILE_SLOT = 0xff };        /* a request's slot that names a file: a scene dump's state, --state-load VB:FILE */
static char g_file[2][MAX_PATH];  /* [0] the scene dump's state to write, [1] --state-load's file */
static volatile long g_file_status = -2; /* the dump's state: 1 written, 0 waiting, -1 not written, -2 none asked */
static u32 g_file_vb, g_file_bytes;
static const char k_z[] = "PGSTATEZ"; /* a compressed state: this, the state's size, then XPRESS Huffman */

static void slot_path(int slot, char *out, size_t cap, int make_dir)
{
    const char *data = host_data_folder();
    snprintf(out, cap, "%s\\states", data && *data ? data : ".");
    if (make_dir) port_create_directory(out, NULL);
    size_t n = strlen(out);
    snprintf(out + n, cap - n, "\\slot%d.state", slot + 1);
}

/* The file whole, through a .tmp beside it; zip: compressed (a scene dump's). Returns the bytes written, 0 on failure. */
static u32 write_state(const char *path, const u8 *data, u32 size, int zip)
{
    char tmp[MAX_PATH + 8];
    u8 *z = NULL;
    SIZE_T zn = 0;
    COMPRESSOR_HANDLE c = NULL;
    if (zip && CreateCompressor(COMPRESS_ALGORITHM_XPRESS_HUFF, NULL, &c)) {
        SIZE_T cap = (SIZE_T)size + (size >> 3) + 4096u;
        if ((z = (u8 *)malloc(cap + 12)) != NULL && Compress(c, data, size, z + 12, cap, &zn) && zn) {
            memcpy(z, k_z, 8), memcpy(z + 8, &size, 4);
            data = z, size = (u32)zn + 12u;
        }
        CloseCompressor(c);
    }
    snprintf(tmp, sizeof tmp, "%s.tmp", path);
    FILE *f = NULL;
    if (fopen_s(&f, tmp, "wb")) f = NULL;
    int ok = f && fwrite(data, 1, size, f) == size;
    if (f) ok = fclose(f) == 0 && ok;
    ok = ok && port_move_file(tmp, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
    if (!ok) port_delete_file(tmp);
    free(z);
    return ok ? size : 0u;
}

/* The file whole, a compressed one unpacked: malloc'd (free it), NULL if it cannot be read */
static u8 *read_state(const char *path, u32 *size)
{
    FILE *f = NULL;
    u8 *data = NULL;
    *size = 0;
    if (fopen_s(&f, path, "rb") || !f) return NULL;
    long n = fseek(f, 0, SEEK_END) == 0 ? ftell(f) : -1;
    if (n > 0 && n < (1L << 30) && (data = (u8 *)malloc((size_t)n)) != NULL && fseek(f, 0, SEEK_SET) == 0 &&
        fread(data, 1, (size_t)n, f) != (size_t)n) {
        free(data);
        data = NULL;
    }
    fclose(f);
    if (data && n > 12 && !memcmp(data, k_z, 8)) {
        u32 want;
        u8 *out = NULL;
        SIZE_T got = 0;
        DECOMPRESSOR_HANDLE d = NULL;
        memcpy(&want, data + 8, 4);
        if (want && want < (1u << 30) && (out = (u8 *)malloc(want)) != NULL && CreateDecompressor(COMPRESS_ALGORITHM_XPRESS_HUFF, NULL, &d)) {
            if (!Decompress(d, data + 12, (SIZE_T)n - 12, out, want, &got) || got != want) free(out), out = NULL;
            CloseDecompressor(d);
        } else {
            free(out), out = NULL;
        }
        free(data);
        if (!out) return NULL;
        *size = want;
        return out;
    }
    if (data) *size = (u32)n;
    return data;
}

SaveStateIn *save_state_open(const char *path, const char **why)
{
    u32 size;
    u8 *data = read_state(path, &size);
    SaveStateIn *in = data ? save_state_decode(data, size, why) : NULL;
    if (!data && why) *why = "could not be read";
    free(data);
    return in;
}

static void do_save(int slot)
{
    u8 *data;
    u32 size, wrote;
    char path[MAX_PATH], name[16];
    LARGE_INTEGER t0, t1, fq;
    int file = slot == FILE_SLOT;
    QueryPerformanceCounter(&t0);
    if (file) snprintf(name, sizeof name, "the dump's");
    else snprintf(name, sizeof name, "slot %d", slot + 1);
    if (!save_state_encode(file ? 0 : slot, &data, &size)) {
        char s[96];
        snprintf(s, sizeof s, "%s not saved: the game cannot be saved at this moment", name);
        say(file ? NULL : s, "state: %s not saved (the game cannot be written down at this moment)", name);
        if (file) g_file_status = -1;
        return;
    }
    if (file) strcpy_s(path, sizeof path, g_file[0]);
    else slot_path(slot, path, sizeof path, 1);
    wrote = write_state(path, data, size, file);
    free(data);
    QueryPerformanceCounter(&t1), QueryPerformanceFrequency(&fq);
    game_log_line(wrote ? "state: saved %s (%u KB, %u KB on disc, vblank %u, %.0f ms) to %s" : "state: %s not saved (%u KB, %u KB, vblank %u, %.0f ms): %s could not be written",
                  name, size >> 10, wrote >> 10, port_vblank_count(), (double)(t1.QuadPart - t0.QuadPart) * 1000.0 / (double)fq.QuadPart, path);
    if (file) {
        g_file_vb = port_vblank_count(), g_file_bytes = wrote;
        g_file_status = wrote ? 1 : -1;
    } else {
        char s[96];
        snprintf(s, sizeof s, wrote ? "Saved to slot %d" : "Slot %d not saved: its file could not be written", slot + 1);
        host_notice(s);
        if (wrote) g_slot = slot;
    }
}

static int do_load(int slot)
{
    char path[MAX_PATH], name[MAX_PATH + 8];
    const char *why = NULL;
    int file = slot == FILE_SLOT;
    if (file) strcpy_s(path, sizeof path, g_file[1]), snprintf(name, sizeof name, "%s", path);
    else slot_path(slot, path, sizeof path, 0), snprintf(name, sizeof name, "slot %d", slot + 1);
    char s[160];
    if (port_file_attributes(path) == INVALID_FILE_ATTRIBUTES) {
        snprintf(s, sizeof s, "Slot %d is empty: nothing to load", slot + 1);
        say(file ? NULL : s, file ? "state: %s is not there" : "state: %s is empty", name);
        return 0;
    }
    SaveStateIn *in = save_state_open(path, &why);
    if (!in) {
        snprintf(s, sizeof s, "Slot %d not loaded: %s", slot + 1, save_state_why_plain(why));
        say(file ? NULL : s, "state: %s refused: %s", name, why ? why : "could not be read");
        return 0;
    }
    if (save_state_note(in)) { /* the game log and the port log (a headless check reads the latter) */
        game_log_line("state: %s: %s", name, save_state_note(in));
        port_log("state: %s: %s\n", name, save_state_note(in));
    }
    int ok = save_state_apply(in);
    if (!ok) {
        snprintf(s, sizeof s, "Slot %d not loaded: the game refused it (nothing was changed)", slot + 1);
        say(file ? NULL : s, "state: %s refused by the console (nothing was changed)", name);
    } else {
        snprintf(s, sizeof s, "Loaded slot %d", slot + 1);
        say(file ? NULL : s, "state: loaded %s (made at vblank %u)", name, save_state_vblank(in));
        if (!file) g_slot = slot;
        perf_loaded(); /* --perf-from load+N: the measured segment starts N blanks from here */
    }
    save_state_free(in);
    return ok;
}

/* Game > Save states: a live option (never recorded: it changes nothing the game does), on by default. Off, nothing is
 * ever asked, so the game runs as the original exactly. */
static int provider(void) { return save_state_has_provider(); }
static const PortOption k_options[] = {
    {"save-states", "Game", "&Save states (File > Save state / Load state, F5 / F8)", PORT_MENU_CHECK, NULL, NULL, 0u, 1u, 0u,
     0u, provider},
};
const PortOptions port_state_options = {k_options, 1u};

int save_state_slot(void) { return g_slot; }

int save_state_offered(void)
{
    return save_state_has_provider() && !session_replaying() && !host_fixed_clock() && !host_online_locked() &&
           port_option("save-states") != 0;
}

void save_state_request(int kind, int slot)
{
    if (slot < 0 || slot >= SAVE_STATE_SLOTS || (kind != SAVE_STATE_SAVE && kind != SAVE_STATE_LOAD)) return;
    if (!save_state_offered()) {
        say(port_option("save-states") == 0 ? "Save states are off (Game > Save states)" : "Save states are not available here (a replay, a check or an online match)",
            "state: not offered here (a replay, a check, an online match, or a console without states)");
        return;
    }
    InterlockedExchange(&save_state_pending, (LONG)(kind << 8 | slot));
}

int save_state_poll(void)
{
    LONG r = save_state_pending ? InterlockedExchange(&save_state_pending, 0) : 0;
    /* a file's request (a scene dump's state, --state-load VB:FILE) is done in any run, as a test's is */
    if (!r || !(save_state_offered() || ((g_test || (r & 0xff) == FILE_SLOT) && save_state_has_provider()))) return 0;
    if (r >> 8 == SAVE_STATE_SAVE) {
        do_save((int)(r & 0xff));
        return 0;
    }
    return do_load((int)(r & 0xff));
}

void save_state_drop(const char *why)
{
    LONG r = InterlockedExchange(&save_state_pending, 0);
    if (r && (r & 0xff) == FILE_SLOT) {
        if (r >> 8 == SAVE_STATE_SAVE) g_file_status = -1;
        game_log_line("state: %s not %s: %s", r >> 8 == SAVE_STATE_SAVE ? "the dump's state" : g_file[1],
                      r >> 8 == SAVE_STATE_SAVE ? "saved" : "loaded", why);
    } else if (r) {
        char s[96];
        snprintf(s, sizeof s, "Slot %d not %s: the game found no safe moment; try again", (int)(r & 0xff) + 1, r >> 8 == SAVE_STATE_SAVE ? "saved" : "loaded");
        say(s, "state: slot %d not %s: %s", (int)(r & 0xff) + 1, r >> 8 == SAVE_STATE_SAVE ? "saved" : "loaded", why);
    }
}

/* A scene dump's state (scene_dump.c): asked like a slot's, done at the safe point in any run with a provider */
int save_state_file_request(const char *path)
{
    if (!save_state_has_provider() || port_option("save-states") == 0 || !path || strlen(path) >= MAX_PATH) {
        g_file_status = -2;
        return 0;
    }
    strcpy_s(g_file[0], sizeof g_file[0], path);
    g_file_status = 0, g_file_vb = 0, g_file_bytes = 0;
    InterlockedExchange(&save_state_pending, (LONG)(SAVE_STATE_SAVE << 8 | FILE_SLOT));
    return 1;
}

int save_state_file_status(u32 *vblank, u32 *bytes)
{
    if (vblank) *vblank = g_file_vb;
    if (bytes) *bytes = g_file_bytes;
    return (int)g_file_status;
}

void save_state_file_cancel(void)
{
    InterlockedCompareExchange(&save_state_pending, 0, (LONG)(SAVE_STATE_SAVE << 8 | FILE_SLOT));
    if (g_file_status == 0) g_file_status = -1;
}

/* --state-save VB:SLOT, --state-load VB:SLOT (slot 1..8) or VB:FILE (a state file: a scene dump's): a test aid, asked
 * at that vertical blank in any run */
int save_state_test_option(const char *arg, const char *value)
{
    int k = !strcmp(arg, "--state-save") ? 0 : !strcmp(arg, "--state-load") ? 1 : -1;
    unsigned vb = 0;
    int slot = 0, at = 0;
    if (k < 0) return 0;
    if (value && sscanf_s(value, "%u:%n", &vb, &at) >= 1 && at > 0 && value[at]) {
        char *end = NULL;
        long s = strtol(value + at, &end, 10);
        if (end && !*end) slot = (int)s;
        else if (k == 1 && strlen(value + at) < MAX_PATH) {
            strcpy_s(g_file[1], sizeof g_file[1], value + at);
            g_test = 1, g_test_vb[k] = vb, g_test_slot[k] = FILE_SLOT, g_test_due[k] = 1;
            return 2;
        }
    }
    if (slot < 1 || slot > SAVE_STATE_SLOTS) {
        game_log_line("state: %s %s: not VB:SLOT (slot 1..%d)%s", arg, value ? value : "", SAVE_STATE_SLOTS, k ? " or VB:FILE" : "");
        return value ? 2 : 1;
    }
    g_test = 1, g_test_vb[k] = vb, g_test_slot[k] = slot - 1, g_test_due[k] = 1;
    return 2;
}

const char *save_state_test_load(void)
{
    static char path[MAX_PATH];
    if (!g_test_due[1]) return NULL;
    g_test_due[1] = 0;
    if (g_test_slot[1] == FILE_SLOT) strcpy_s(path, sizeof path, g_file[1]);
    else slot_path(g_test_slot[1], path, sizeof path, 0);
    return path;
}

void save_state_tick(u32 vblank)
{
    for (int k = 0; g_test && k < 2; k++)
        if (g_test_due[k] && vblank >= g_test_vb[k] && !save_state_pending) {
            g_test_due[k] = 0;
            if (g_test_slot[k] == FILE_SLOT) game_log_line("state: --state-load at vblank %u, %s", vblank, g_file[1]);
            else game_log_line("state: --state-%s at vblank %u, slot %d", k ? "load" : "save", vblank, g_test_slot[k] + 1);
            InterlockedExchange(&save_state_pending, (LONG)((k ? SAVE_STATE_LOAD : SAVE_STATE_SAVE) << 8 | g_test_slot[k]));
        }
}

/* F5 / F8, unless the player's keyboard layout gives the key to the game (Input > Keyboard and mouse) */
void save_state_key(int load)
{
    const char *key = load ? "F8" : "F5";
    for (unsigned i = 0; i < input_kbm_count(); i++)
        if (!_stricmp(input_kbm_name(i), key) && input_kbm_get(i)) return;
    game_log_line("keyboard: %s (%s state, slot %d)", key, load ? "Load" : "Save", g_slot + 1);
    save_state_request(load ? SAVE_STATE_LOAD : SAVE_STATE_SAVE, g_slot);
}

/* ---- File's entries (host_menu_extra.cpp puts them after Restart) ---- */
static char g_label[SAVE_STATE_SLOTS][96];

/* A slot's file will not load here (its header: another build, game or format): the label says so. NULL: it may. */
static const char *slot_will_not_load(const char *path)
{
    u8 head[512];
    FILE *f = NULL;
    size_t n = 0;
    if (fopen_s(&f, path, "rb") || !f) return NULL;
    n = fread(head, 1, sizeof head, f);
    fclose(f);
    if (n >= 8 && !memcmp(head, k_z, 8)) return NULL; /* compressed (a dump's copy): checked when it loads */
    const char *why = save_state_header_why(head, (u32)n);
    return !why ? NULL : !strcmp(why, SAVE_STATE_OTHER_BUILD) ? "another build, will not load" : "will not load";
}
static const char *const g_choice[SAVE_STATE_SLOTS] = {g_label[0], g_label[1], g_label[2], g_label[3],
                                                       g_label[4], g_label[5], g_label[6], g_label[7]};

void save_state_labels(void)
{
    for (int i = 0; i < SAVE_STATE_SLOTS; i++) {
        char path[MAX_PATH], when[32] = "empty";
        const char *bad = NULL;
        struct _stat64 st;
        struct tm t;
        slot_path(i, path, sizeof path, 0);
        if (_stat64(path, &st) == 0 && localtime_s(&t, &st.st_mtime) == 0) {
            strftime(when, sizeof when, "%d %b %H:%M", &t);
            bad = save_state_has_provider() ? slot_will_not_load(path) : NULL;
        }
        snprintf(g_label[i], sizeof g_label[i], "Slot &%d   %s%s%s%s", i + 1, when, bad ? "   (" : "", bad ? bad : "", bad ? ")" : "");
        if (i == g_slot) strncat_s(g_label[i], sizeof g_label[i], "   (F5 / F8)", _TRUNCATE);
    }
}

static int none(void) { return 0; }
static void save_pick(int n) { save_state_request(SAVE_STATE_SAVE, n); }
static void load_pick(int n) { save_state_request(SAVE_STATE_LOAD, n); }
static void note_pick(int n) { (void)n; }
static const PortMenuItem k_items[] = {
    {"File", "&Save state", PORT_MENU_SUBMENU, NULL, none, save_pick, g_choice, NULL, SAVE_STATE_SLOTS, save_state_offered, 0},
    {"File", "&Load state", PORT_MENU_SUBMENU, NULL, none, load_pick, g_choice, NULL, SAVE_STATE_SLOTS, save_state_offered, 0},
    {"File", SAVE_STATE_NOTE, PORT_MENU_COMMAND, NULL, none, note_pick, NULL, NULL, 0, none, 0}, /* always greyed: a note */
};

const PortMenuItem *save_state_menu(unsigned *count)
{
    save_state_labels();
    *count = sizeof k_items / sizeof k_items[0];
    return k_items;
}
