/* The Linux bodies of tc_plat.h: the fault handlers behind tcrt_plat_call and work-alikes of the three Win32 calls tc_reset.h's write watch
 * makes (VirtualAlloc with MEM_WRITE_WATCH, GetWriteWatch, ResetWriteWatch), so tc_reset.h and tc_onestart.h keep one text on both
 * systems. Included once, by tc_reset.h (in tc_rt.c), never on Windows.
 *
 * The write watch: guest RAM is mapped read-only after allocation and after every ResetWriteWatch; the first write to a page faults, the
 * SIGSEGV handler marks the page written and makes it writable, and the write is done again. So GetWriteWatch lists exactly the pages
 * written since the last reset, by any path, in address order: the set Windows' MEM_WRITE_WATCH gives (a page is listed once it was
 * written, whatever was written). Chosen over the kernel's soft-dirty bits (/proc/self/pagemap): those need CONFIG_MEM_SOFT_DIRTY, which
 * a rented server's or WSL's kernel may lack, and clear_refs resets the whole process. A write by a system call (read() into guest RAM)
 * would fail with EFAULT instead of faulting: the runtime reads files into g_pristine and the fsca table only, never into g_ram.
 *
 * Faults: SIGSEGV, SIGBUS, SIGFPE and SIGILL on an alternate stack. Inside tcrt_plat_call they end the call through siglongjmp with the
 * Windows code (above); MXCSR is put back as the faulting code had it, as after SEH's __except (Linux gives a handler a fresh MXCSR).
 * Outside it, the handler restores the default action and the fault repeats: the runner dies of it, as an unhandled exception does.
 * Integer overflow (INT_MIN / -1) is reported as divide by zero: the x86 fault is the same, Linux does not tell them apart, Windows does.
 * The stack: limited to 1 MB, Windows' default reserve for the runner (MSVC /STACK), so deep recursion overflows on both. */
#include <setjmp.h>
#include <signal.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <ucontext.h>
#include <unistd.h>
#include <xmmintrin.h>

#define TC_WW_PAGE 4096u
#define TC_WW_PAGES (TCRT_RAM_SIZE / TC_WW_PAGE)
#define TC_STACK (1u << 20)

static u8 *g_ww_base;                    /* the one write-watched buffer (g_ram) */
static volatile u8 g_ww_dirty[TC_WW_PAGES]; /* 1: written since the last ResetWriteWatch (the page is read-write) */
static sigjmp_buf g_plat_jmp;
static volatile sig_atomic_t g_plat_in;  /* inside tcrt_plat_call */
static volatile unsigned g_plat_mxcsr;   /* MXCSR at the fault */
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
    u8 *a = (u8 *)si->si_addr;
    if (sig == SIGSEGV && g_ww_base && a >= g_ww_base && a < g_ww_base + TCRT_RAM_SIZE) {
        size_t p = (size_t)(a - g_ww_base) / TC_WW_PAGE;
        if (!g_ww_dirty[p] && mprotect(g_ww_base + p * TC_WW_PAGE, TC_WW_PAGE, PROT_READ | PROT_WRITE) == 0) {
            g_ww_dirty[p] = 1; /* a first write to a watched page: listed, made writable, done again on return */
            return;
        }
    }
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
        exit(TCRT_RESET_RC);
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

void tcrt_plat_left(void) { g_plat_in = 0; }

int tcrt_argc;
char **tcrt_argv;

void tcrt_plat_raise(unsigned code) /* RaiseException: inside tcrt_plat_call it ends the call with code; outside, the runner ends */
{
    if (g_plat_in) {
        g_plat_in = 0;
        g_plat_mxcsr = _mm_getcsr();
        siglongjmp(g_plat_jmp, (int)code);
    }
    fprintf(stderr, "runner: exception %08x outside the function's call\n", code);
    exit(3);
}

/* VirtualAlloc(NULL, size, MEM_COMMIT|MEM_RESERVE [|MEM_WRITE_WATCH 0x200000], PAGE_READWRITE): zero pages, read-write; watched ones
 * read-only until written (the one guest RAM buffer). */
static void *VirtualAlloc(void *at, size_t size, unsigned long type, unsigned long protect)
{
    (void)at;
    (void)protect;
    tc_plat_install();
    void *p = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) return NULL;
    if (type & 0x200000u) {
        if (g_ww_base || size != TCRT_RAM_SIZE || sysconf(_SC_PAGESIZE) != (long)TC_WW_PAGE || mprotect(p, size, PROT_READ) != 0) {
            fprintf(stderr, "runner: guest RAM cannot be write-watched (one %u-byte buffer of 4 KB pages)\n", (unsigned)TCRT_RAM_SIZE);
            exit(TCRT_RESET_RC);
        }
        g_ww_base = (u8 *)p;
    }
    return p;
}

/* GetWriteWatch(0, base, size, pages, &n, &gran): the pages written since the last reset, in address order; 0 on success. */
static unsigned int GetWriteWatch(unsigned long flags, void *base, size_t size, void **pages, size_t *n, unsigned long *gran)
{
    size_t k = 0;
    (void)flags;
    *gran = TC_WW_PAGE;
    if (base != (void *)g_ww_base || size != TCRT_RAM_SIZE) return 1;
    for (size_t p = 0; p < TC_WW_PAGES; p++) {
        if (!g_ww_dirty[p]) continue;
        if (k == *n) return 1;
        pages[k++] = g_ww_base + p * TC_WW_PAGE;
    }
    *n = k;
    return 0;
}

/* ResetWriteWatch(base, size): every written page read-only again (consecutive ones by one call) and unlisted; 0 on success. */
static unsigned int ResetWriteWatch(void *base, size_t size)
{
    if (base != (void *)g_ww_base || size != TCRT_RAM_SIZE) return 1;
    for (size_t p = 0; p < TC_WW_PAGES;) {
        if (!g_ww_dirty[p]) {
            p++;
            continue;
        }
        size_t q = p;
        while (q < TC_WW_PAGES && g_ww_dirty[q]) g_ww_dirty[q++] = 0;
        if (mprotect(g_ww_base + p * TC_WW_PAGE, (q - p) * TC_WW_PAGE, PROT_READ) != 0) return 1;
        p = q;
    }
    return 0;
}
