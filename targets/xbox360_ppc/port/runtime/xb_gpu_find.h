/* xb_gpu_draw.h, the shader table's kept answers (one translation unit with xb_gpu.c; here for the 400-line cap) */

/* XB_SHADER_FIND_KEPT (on by default; =0 the search every call, as before): the table row an address is, kept by address. The table is the build's
 * and never changes, and the search's other answer (a blanked row, XB_SHADER_NO_PRED / XB_CUBE=0) is never kept, so a kept row is what the search
 * gives. A draw asked about its shaders five times or more (xb_shader_find, 1.03 ms of a 47.6 ms gameplay frame on MAGNUS, 2026-11-25).
 * XB_SHADER_FIND_CHECK=1 searches again for every kept answer and counts disagreements (logged at the first and every 2^20 asks; none is the proof) */
static volatile LONG64 s_sfk[1024];   /* address << 32 | row + 1; 0 an empty slot */
static LONG64 s_sfk_asks, s_sfk_bad;

const XbShader *xb_shader_find(u32 addr)
{
    static int on = -1, check = -1;
    unsigned h = (addr * 2654435761u) >> 22;
    LONG64 e;
    const XbShader *r;
    if (on < 0) { const char *v = getenv("XB_SHADER_FIND_KEPT"); on = !(v && v[0] == '0'); v = getenv("XB_SHADER_FIND_CHECK"); check = v && v[0] == '1'; }
    if (!on) return shader_search(addr);
    e = s_sfk[h];
    if ((u32)((unsigned long long)e >> 32) == addr && (u32)e) {
        r = &xb_shader_table[(u32)e - 1u];
        if (check) {
            LONG64 n = InterlockedIncrement64(&s_sfk_asks);
            if (shader_search(addr) != r && InterlockedIncrement64(&s_sfk_bad) == 1) port_log("shader find check (XB_SHADER_FIND_CHECK): %08x kept as row %u, the search differs\n", addr, (unsigned)((u32)e - 1u));
            if (!(n & 0xfffff)) port_log("shader find check (XB_SHADER_FIND_CHECK): %lld kept answers, %lld differ from the search\n", n, s_sfk_bad);
        }
        return r;
    }
    r = shader_search(addr);
    if (r >= xb_shader_table && r < xb_shader_table + xb_shader_count) s_sfk[h] = (LONG64)((unsigned long long)addr << 32 | (unsigned long long)(r - xb_shader_table + 1));
    return r;
}
