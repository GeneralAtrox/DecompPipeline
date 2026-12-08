/* The Linux body of tc_plat.h's tcrt_plat_call: the Dreamcast runtime's tc_plat_posix.h fault handling, without its write watch (this
 * runtime has none). Included once, by runner.c, never on Windows.
 *
 * Faults: SIGSEGV, SIGBUS, SIGFPE and SIGILL on an alternate stack. Inside tcrt_plat_call they end the call through siglongjmp with the
 * Windows code (tc_plat.h); MXCSR is put back as the faulting code had it, as after SEH's __except (Linux gives a handler a fresh MXCSR).
 * Outside it, the handler restores the default action and the fault repeats: the runner dies of it, as an unhandled exception does.
 * Integer overflow (INT_MIN / -1) is reported as divide by zero: the x86 fault is the same, Linux does not tell them apart, Windows does.
 * The stack: limited to 1 MB, Windows' default reserve for the runner (MSVC /STACK), so deep recursion overflows on both. */
#include <setjmp.h>
#include <signal.h>
#include <string.h>
#include <sys/resource.h>
#include <ucontext.h>
#include <xmmintrin.h>

#define TC_STACK (1u << 20)

static sigjmp_buf g_plat_jmp;
static volatile sig_atomic_t g_plat_in; /* inside tcrt_plat_call */
static volatile unsigned g_plat_mxcsr;  /* MXCSR at the fault */
static char *g_stack_top;
static int g_plat_ready;

static int tc_plat_code(int sig, const siginfo_t *si)
{
    if (sig == SIGFPE) return si->si_code == FPE_INTOVF ? (int)0xC0000095u : (int)0xC0000094u; /* SSE traps are masked (MXCSR) */
    if (sig == SIGILL) return (int)0xC000001Du;
    const char *a = (const char *)si->si_addr; /* below the stack's top by up to its limit and the kernel's guard gap: an overflow */
    if (a < g_stack_top && (size_t)(g_stack_top - a) <= TC_STACK + (2u << 20)) return (int)0xC00000FDu;
    return (int)0xC0000005u;
}

static void tc_plat_fault(int sig, siginfo_t *si, void *ucv)
{
    if (g_plat_in) {
        ucontext_t *uc = (ucontext_t *)ucv;
        g_plat_in = 0;
        g_plat_mxcsr = uc->uc_mcontext.fpregs ? uc->uc_mcontext.fpregs->mxcsr : _mm_getcsr();
        siglongjmp(g_plat_jmp, tc_plat_code(sig, si));
    }
    signal(sig, SIG_DFL); /* a fault outside the function's call: the runner ends with it */
}

static void tc_plat_install(void)
{
    static char alt[1 << 16];
    struct sigaction sa;
    struct rlimit rl;
    stack_t ss;
    char here;
    if (g_plat_ready) return;
    g_plat_ready = 1;
    g_stack_top = &here + (64u << 10); /* above every frame the function's calls make (main's own is small) */
    if (getrlimit(RLIMIT_STACK, &rl) == 0 && (rl.rlim_cur == RLIM_INFINITY || rl.rlim_cur > TC_STACK)) {
        rl.rlim_cur = TC_STACK;
        setrlimit(RLIMIT_STACK, &rl);
    }
    ss.ss_sp = alt;
    ss.ss_size = sizeof alt;
    ss.ss_flags = 0;
    memset(&sa, 0, sizeof sa);
    sa.sa_sigaction = tc_plat_fault;
    sa.sa_flags = SA_SIGINFO | SA_ONSTACK | SA_NODEFER;
    sigemptyset(&sa.sa_mask);
    if (sigaltstack(&ss, NULL) != 0 || sigaction(SIGSEGV, &sa, NULL) != 0 || sigaction(SIGBUS, &sa, NULL) != 0 ||
        sigaction(SIGFPE, &sa, NULL) != 0 || sigaction(SIGILL, &sa, NULL) != 0) {
        fprintf(stderr, "runner: the fault handlers could not be installed\n");
        exit(2);
    }
}

int tcrt_plat_call(void (*fn)(void *), void *ctx)
{
    tc_plat_install();
    int code = sigsetjmp(g_plat_jmp, 1);
    if (code) {
        _mm_setcsr(g_plat_mxcsr);
        return code;
    }
    g_plat_in = 1;
    fn(ctx);
    g_plat_in = 0;
    return 0;
}
