/* TcLive: the callees that change r8..r14, or hand back r4..r7 (TcOut), vectors.txt header lines K, kept across
 * vectors, and the vector's draws (line A). After the mocked call number k to such a callee, rN += its delta: the
 * constant, one of its set (draw k), or 0x20 * (1 + draw % 3) when unknown, exactly as the oracle's mocked call.
 * Register 16 is T (TcTflag): T = (draw k >> 8) & 1. A set is at most 4 constants TcLive worked out, or a branch sled's
 * indexes 0..slots-1 for the callee that leaves its index register (TcSledRun: up to TcSled.MAX_SLOTS).
 * Included by tc_rt.c after its registers (g_gs, g_ro, g_t). */
#define MAX_LIVE 256
static struct { u32 target, reg, n, d[TCRT_LIVE_SET]; } g_live[MAX_LIVE];
static u32 g_nlive;
static u32 g_draws[16];

void tcrt_add_live(u32 target, u32 reg, u32 n, const u32 d[TCRT_LIVE_SET])
{
    if (g_nlive >= MAX_LIVE || reg < 4 || reg > 14 && reg != 16 || n > TCRT_LIVE_SET) return;
    g_live[g_nlive].target = tcrt_fold(target);
    g_live[g_nlive].reg = reg;
    g_live[g_nlive].n = n;
    memcpy(g_live[g_nlive].d, d, sizeof g_live[0].d);
    g_nlive++;
}

void tcrt_set_draws(const u32 draws[16]) { memcpy(g_draws, draws, sizeof g_draws); }

static void live_apply(u32 target, u32 k)
{
    u32 draw = g_draws[k % 16];
    for (u32 i = 0; i < g_nlive; i++) {
        if (g_live[i].target != target) continue;
        if (g_live[i].reg == 16) { g_t = draw >> 8 & 1u; continue; } /* T (TcTflag) */
        u32 n = g_live[i].n;
        u32 *rn = g_live[i].reg >= 8 ? &g_gs[g_live[i].reg - 8] : &g_ro[g_live[i].reg - 4];
        *rn += n == 1 ? g_live[i].d[0] : n ? g_live[i].d[draw % n] : 0x20u * (1u + draw % 3u);
    }
}

/* A call target through an address-space mirror (TcMirror.code): the P0 fold as every access, and any other view of
 * an address in RAM (0xac..., 0x2c..., 0xcc...: 29 address bits with the MMU off) as its 0x8c... form when an
 * instruction is there. An address with no code keeps its form, as in the oracle's record. */
static u32 tcrt_code(u32 a)
{
    u32 f = tcrt_fold(a), p = (a & 0x1fffffffu) | 0x80000000u;
    if (f != a || a >= 0xe0000000u || p == a || p - TCRT_RAM_BASE - 0x10000u >= TCRT_RAM_SIZE - 0x10000u) return f;
    return bit_get(g_code, p - TCRT_RAM_BASE) ? p : a;
}
