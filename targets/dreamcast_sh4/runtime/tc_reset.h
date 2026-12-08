/* The reset by list: the same file in the Dreamcast, Saturn and GameCube runtime/ folders, included by tc_rt.c after
 * its g_ram, g_pristine, g_written, g_wlist, g_wcount and g_woverflow (offsets into g_ram). It is the Xbox 360
 * runtime's reset (targets/xbox360_ppc/runtime/tc_rt.c tcrt_reset), switched.
 *
 * Off (the default): tcrt_reset copies all of guest RAM from the image, as it always did. On (config
 * "judge_list_reset": core/paths.runner_env sets DP_JUDGE_LIST_RESET=1 for the runner; set by hand, the variable
 * alone is the trial hook and moves no stamp): only the bytes the last vector wrote (g_wlist: every store passes mark)
 * and poked (tcrt_poke: g_plist) are put back; all of RAM only at init and after either list overflowed. The bytes
 * of every result are the same, since a byte no list names was never changed.
 *
 * The built-in check: with the switch on, at the end of the run (tcrt_done) the last vector's bytes are put back and
 * all of RAM is compared with the image. A write path that passes neither mark nor tcrt_poke leaves its byte dirty for
 * the rest of the run, so the compare sees it: a line on stderr and exit TCRT_RESET_RC (core/paths.LIST_RESET_RC),
 * so the judge reports a runner failure, never a verdict. DP_JUDGE_RESET_VERIFY=FILE (proof only): the compare after
 * every reset too, and "list N full M" (M counts the one at init) appended to FILE at the end.
 *
 * TCRT_WRITE_WATCH (defined by a tc_rt.c before it includes this; the Dreamcast's): g_ram is committed with
 * MEM_WRITE_WATCH (lr_alloc), so the OS lists the pages written since the watch was last cleared, by any path. The
 * first full reset copies only the image's span (lr_image: both buffers start as fresh zero pages); a later full reset
 * copies only the listed pages; each clears the watch after its copy. So a page off the list equals the image, and the
 * built-in check compares the listed pages only: the same verdict and the same first offset as comparing all of RAM.
 * Without it, as before: a full reset copies and the check compares all of guest RAM. On Linux the three calls are tc_plat_posix.h's
 * work-alikes (mprotect and a SIGSEGV handler), which list the same pages. */
#define TCRT_MAX_POKES 4096
#define TCRT_RESET_RC 5

#include "tc_plat.h" /* Linux: fopen_s, getenv_s and fscanf_s as plain C (Windows: nothing changes) */
#ifndef _WIN32
#include "tc_plat_posix.h" /* Linux: the fault handlers and the write watch's three calls, by mprotect (its header says why) */
#endif

#ifdef TCRT_WRITE_WATCH
#ifdef _WIN32
__declspec(dllimport) void *__stdcall VirtualAlloc(void *, size_t, unsigned long, unsigned long);
__declspec(dllimport) unsigned int __stdcall GetWriteWatch(unsigned long, void *, size_t, void **, size_t *,
                                                           unsigned long *);
__declspec(dllimport) unsigned int __stdcall ResetWriteWatch(void *, size_t);
#endif
#define LR_PAGE 4096u
static void *g_wwpage[TCRT_RAM_SIZE / LR_PAGE];
static u32 g_img_lo, g_img_hi;

static u8 *lr_alloc(int watch) /* guest-RAM-sized zero pages, read-write: MEM_COMMIT|MEM_RESERVE, + MEM_WRITE_WATCH */
{
    return (u8 *)VirtualAlloc(NULL, TCRT_RAM_SIZE, 0x3000u | (watch ? 0x200000u : 0u), 0x04u);
}

static void lr_image(u32 lo, u32 hi) { g_img_lo = lo; g_img_hi = hi; } /* the image's span in g_pristine */

static size_t lr_watched(void) /* the pages written since the watch was last cleared, in address order */
{
    size_t n = TCRT_RAM_SIZE / LR_PAGE;
    unsigned long gran = 0;
    if (GetWriteWatch(0, g_ram, TCRT_RAM_SIZE, g_wwpage, &n, &gran) != 0 || gran != LR_PAGE) {
        fprintf(stderr, "runner: GetWriteWatch failed on guest RAM (granularity %lu)\n", gran);
        exit(TCRT_RESET_RC);
    }
    return n;
}
#endif

static struct { u32 off, len; } g_plist[TCRT_MAX_POKES];
static u32 g_pcount, g_nlist, g_nfull;
static int g_poverflow, g_lreset, g_linit;
static char g_rverify[260];

static void lr_init(void) /* the first reset (tcrt_init's): the switches, and a full copy */
{
    char v[4];
    size_t n = 0;
    g_lreset = getenv_s(&n, v, sizeof v, "DP_JUDGE_LIST_RESET") == 0 && n == 2 && v[0] == '1';
    if (getenv_s(&n, g_rverify, sizeof g_rverify, "DP_JUDGE_RESET_VERIFY") != 0) g_rverify[0] = 0;
    g_poverflow = 1;
    g_linit = 1;
}

static void lr_poked(u32 off, u32 len) /* tcrt_poke: len bytes at g_ram + off */
{
    if (g_pcount < TCRT_MAX_POKES) {
        g_plist[g_pcount].off = off;
        g_plist[g_pcount++].len = len;
    } else {
        g_poverflow = 1;
    }
}

static void lr_check(const char *when)
{
    u32 o = 0;
#ifdef TCRT_WRITE_WATCH
    size_t n = lr_watched(), i = 0;
    for (; i < n; i++) {
        o = (u32)((u8 *)g_wwpage[i] - g_ram);
        if (memcmp(g_ram + o, g_pristine + o, LR_PAGE) != 0) break;
    }
    if (i == n) return;
#else
    if (memcmp(g_ram, g_pristine, TCRT_RAM_SIZE) == 0) return;
#endif
    while (g_ram[o] == g_pristine[o]) o++;
    fprintf(stderr, "runner: the reset by list left guest RAM offset %08x unlike the image (%s): a write that passes "
                    "neither mark nor tcrt_poke\n", o, when);
    exit(TCRT_RESET_RC);
}

static void lr_full(void) /* all of guest RAM from the image */
{
#ifdef TCRT_WRITE_WATCH
    if (g_nfull == 0) {
        memcpy(g_ram + g_img_lo, g_pristine + g_img_lo, g_img_hi - g_img_lo);
    } else {
        size_t n = lr_watched();
        for (size_t i = 0; i < n; i++) {
            u32 o = (u32)((u8 *)g_wwpage[i] - g_ram);
            memcpy(g_ram + o, g_pristine + o, LR_PAGE);
        }
    }
    if (ResetWriteWatch(g_ram, TCRT_RAM_SIZE) != 0) {
        fprintf(stderr, "runner: ResetWriteWatch failed on guest RAM\n");
        exit(TCRT_RESET_RC);
    }
#else
    memcpy(g_ram, g_pristine, TCRT_RAM_SIZE);
#endif
}

/* tcrt_reset's: the write bits cleared and guest RAM put back, before g_wcount = 0 (the write list is read, never
 * reordered here). */
static void lr_restore(void)
{
    if (!g_linit) lr_init();
    for (u32 i = 0; i < g_wcount; i++) g_written[g_wlist[i] >> 3] = 0;
    if (g_woverflow) memset(g_written, 0, TCRT_RAM_SIZE / 8);
    if (!g_lreset || g_woverflow || g_poverflow) {
        lr_full();
        g_nfull++;
    } else {
        for (u32 i = 0; i < g_wcount; i++) g_ram[g_wlist[i]] = g_pristine[g_wlist[i]];
        for (u32 i = 0; i < g_pcount; i++)
            memcpy(g_ram + g_plist[i].off, g_pristine + g_plist[i].off, g_plist[i].len);
        g_nlist++;
    }
    g_pcount = 0;
    g_poverflow = 0;
    if (g_lreset && g_rverify[0]) lr_check("after a reset");
}

int tcrt_done(void) /* the runner's exit code: 0, or the built-in check's */
{
    if (!g_lreset) return 0;
    u32 nlist = g_nlist, nfull = g_nfull;
    lr_restore();
    lr_check("end of run");
    FILE *f = NULL;
    if (g_rverify[0] && fopen_s(&f, g_rverify, "a") == 0 && f) {
        fprintf(f, "list %u full %u\n", nlist, nfull);
        fclose(f);
    }
    return 0;
}
