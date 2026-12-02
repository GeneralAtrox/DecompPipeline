/* The second image's pass in the same runner start (runner.c with nine arguments: core/onestart.py, DP_RUNNER_ONESTART;
 * the junk-RAM pass, core/junk_ram). Included once, at the end of tc_rt.c, for its statics and tc_reset.h's.
 *
 * tcrt_reimage puts the runtime where a fresh start is before vectors.txt's first line, with IMAGE as the image: guest
 * RAM all from the new image (the last vector's writes and the old image's bytes gone), the write bits and lists
 * clear, every header line's state (O t v y P S K Y Z f J U) forgotten, MXCSR as at a process start, then tcrt_init's
 * tcrt_reset. The reset by list's counts are a fresh start's (its init's full copy), so DP_JUDGE_RESET_VERIFY writes
 * the same line per pass as two starts did. What a start keeps: the code ranges and the fsca table (the same files).
 *
 * Nearest existing: tcrt_init (tc_rt.c) - it makes the buffers and reads all three files once per process; this reuses
 * them and replaces only the image. tc_rt.c is over 400 lines and may not grow, so it lives here. */
#ifndef TC_ONESTART_H
#define TC_ONESTART_H

int tcrt_reimage(const char *image)
{
    long size = read_into(image, g_pristine + 0x10000, (long)(TCRT_RAM_SIZE - 0x10000));
    if (size < 0 || size > (long)(TCRT_RAM_SIZE - 0x10000)) return 0;
    if (0x10000u + (u32)size < g_img_hi) /* a shorter image: the old one's tail is zero again, as a fresh g_pristine */
        memset(g_pristine + 0x10000u + (u32)size, 0, g_img_hi - 0x10000u - (u32)size);
    lr_image(0x10000u, 0x10000u + (u32)size);
    memcpy(g_ram, g_pristine, TCRT_RAM_SIZE);
    if (ResetWriteWatch(g_ram, TCRT_RAM_SIZE) != 0) return 0;
    memset(g_written, 0, TCRT_RAM_SIZE / 8);
    g_wcount = 0;
    g_woverflow = 0;
    g_pcount = 0;
    g_poverflow = 0;
    g_ro_mask = 0;
    g_t_export = 0;
    g_vram = 0;
    g_area5 = 0;
    g_mxcsr_rc = 0;
    tcrt_sq_window = 0;
    memset(tcrt_sq_line, 0, sizeof tcrt_sq_line);
    memset(g_live, 0, sizeof g_live);
    g_nlive = 0;
    memset(g_hw, 0, sizeof g_hw);
    g_nhw = 0;
    g_has_gbr = 0;
    g_flag_word = g_flag_callee = g_flag_n = g_flag_seen = g_flag_bits = 0;
    memset(&g_tcs, 0, sizeof g_tcs);
    _mm_setcsr(0x1f80u); /* a process start's MXCSR: tcrt_reset sets RC, DAZ and FTZ on it, as at init */
    tcrt_reset();        /* RAM untouched since the copy: no page to put back */
    g_nlist = 0;
    g_nfull = 1;
    return 1;
}

#endif
