/* Cap mode (TcCap): a vector whose original never returns ends when its n-th call has been made and mocked
 * (vectors.txt line c, after V's reset), and is compared there: the calls so far, the memory written so far, the
 * state the harness compares. The run leaves through the halt jump, as tc_halt does, and is reported as HALT CAP n.
 * A run that returns first reports no HALT line and fails the comparison. Included by tc_rt.c after g_ncalls. */
static u32 g_cap; /* 0: no cap */

void tcrt_set_cap(u32 calls) { g_cap = calls; }

static void cap_check(void)
{
    if (!g_cap || g_ncalls != g_cap) return;
    tcrt_halted = 3;
    longjmp(tcrt_halt_jmp, 1);
}

static void report_halt(FILE *out)
{
    if (tcrt_halted == 3) fprintf(out, "HALT CAP %u\n", g_cap);
    else if (tcrt_halted) fprintf(out, tcrt_halted == 2 ? "HALT SPIN\n" : "HALT\n");
}
