/* Translator C in the port: the guest's setjmp and longjmp, for code that leaves a deep call chain by longjmp back to
 * an earlier setjmp on the same stack (SHC's runtime pair; Dynamite Cop's objects and main loop, 6 setjmp callers and
 * 51 longjmp callers). Translated C cannot return through frames it is not in, so the translator puts a host setjmp
 * at each call to a setjmp-shaped function (tc_rt.h tc_setjmp_site; sh4translate/jmpshape.py finds them by their
 * code) and the kit's longjmp (sdk/guest_jmp.c, named by the library naming's shape rows) jumps back to it.
 *
 * A site is kept per jump buffer (its guest address, any RAM view): the host jmp_buf, the caller's r15 at the call,
 * r8..r14 as the call saw them (the translator hands them over before every call), the guest stack's floor
 * (tx_rt.c), the slot-unit delta and the sampler's call depth. A longjmp puts those back and jumps; the site then
 * takes r15 and the value (tc_setjmp_sp, tc_setjmp_back) and reads r8..r14 again, so the caller goes on as the
 * original does after setjmp returns the value. Like the original, a longjmp to a buffer whose setjmp caller has
 * returned is the program's error; a buffer no site armed, or one armed on another host coroutine, stops the port
 * with a message instead. Not restored: fr12..fr15 a caller changed after its setjmp (they keep the latest value),
 * and call hooks between the two (port_hook_args) see no return for the frames left. */
#include <setjmp.h>
#include <string.h>
#include "platform.h"
#include "port.h"
#include "sh4_context.h"
#include "tx_rt.h"
#include "perf.h"

u32 tc_call(u32 target, const PortTcArgs *args);

#define SITES 64u
#define VIEW_MASK 0x1fffffffu /* U0, P1 and P2 are one RAM */

typedef struct {
    u32 env, sp, floor, ovl, perf, gs[7];
    u64 armed;
    HostCoro *coro;
    jmp_buf jb;
} TxJmpSite;

static TxJmpSite g_site[SITES];
static u32 g_nsite, g_next, g_back_sp, g_back_value;
static u64 g_arm_count;

static TxJmpSite *site_of(u32 env)
{
    env &= VIEW_MASK;
    for (u32 i = 0; i < g_nsite; i++)
        if (g_site[i].env == env) return &g_site[i];
    return NULL;
}

jmp_buf *tc_jmp_arm(u32 env, u32 sp)
{
    TxJmpSite *s = site_of(env);
    if (!s) {
        if (g_nsite < SITES) {
            s = &g_site[g_nsite++];
        } else { /* the oldest buffer goes: a longjmp to it stops the port (site_of finds nothing) */
            s = &g_site[g_next];
            g_next = (g_next + 1u) % SITES;
            port_log("setjmp: more than %u jump buffers; %08x replaces %08x\n", SITES, env, s->env);
        }
        s->env = env & VIEW_MASK;
    }
    s->sp = sp;
    s->floor = *port_tx_floor();
    s->ovl = tx_ovl_delta;
    s->perf = g_perf_depth;
    memcpy(s->gs, port_sh4_gs, sizeof s->gs);
    s->coro = host_coro_running();
    s->armed = ++g_arm_count;
    return &s->jb;
}

u32 tc_setjmp_sp(void) { return g_back_sp; }

u32 tc_setjmp_back(void) { return g_back_value; }

u32 port_guest_longjmp(u32 env, u32 value)
{
    TxJmpSite *s = site_of(env);
    if (!s) {
        port_log("longjmp: jump buffer %08x: no setjmp call site armed it\n", env);
        port_exit("longjmp to a buffer no translated setjmp call armed", 1);
    }
    if (s->coro != host_coro_running()) {
        port_log("longjmp: jump buffer %08x was armed on another host coroutine\n", env);
        port_exit("longjmp across host coroutines", 1);
    }
    memcpy(port_sh4_gs, s->gs, sizeof s->gs);
    *port_tx_floor() = s->floor;
    tx_ovl_delta = s->ovl;
    g_perf_depth = s->perf;
    g_back_sp = s->sp;
    g_back_value = value;
    longjmp(s->jb, 1);
}

/* The RF library uses a copy of setjmp's buffer with its stack and PR replaced to start a
 * worker. Its longjmp switches stacks when a worker yields back to the server or is resumed. */
typedef struct {
    HostCoro *worker, *server;
    u32 env, sp, entry, server_env, stack_top;
} RfFiber;
static RfFiber g_rf[GUEST_RF_STACKS], *g_rf_active;

static void rf_worker(void *arg)
{
    RfFiber *fiber = arg;
    PortTcArgs args = {0};
    *port_tx_floor() = *port_tx_top() = fiber->stack_top;
    tc_call(fiber->entry, &args);
    port_exit("RF: worker returned without yielding to its server", 1);
}

static void rf_switch(HostCoro *to)
{
    Sh4Context ctx;
    u32 floor = *port_tx_floor(), top = *port_tx_top(), delta = tx_ovl_delta, depth = g_perf_depth;
    int whole = port_tx_fpu_whole(0);
    sh4_context_save(&ctx);
    host_coro_switch(to);
    sh4_context_load(&ctx);
    *port_tx_floor() = floor, *port_tx_top() = top, tx_ovl_delta = delta, g_perf_depth = depth;
    port_tx_fpu_whole(whole);
}

u32 port_guest_fiber_jump(u32 env, u32 value)
{
    RfFiber *parent = g_rf_active, *fiber = NULL;
    TxJmpSite *site, *server = NULL;
    HostCoro *running = host_coro_running();
    if (!value) value = 1;
    env = guest_fold(env);
    if (parent && env == parent->server_env) {
        rf_switch(parent->server);
        return value;
    }
    site = site_of(env);
    if (site && site->coro == running) return port_guest_longjmp(env, value);
    if (env - GUEST_RAM_BASE > GUEST_RAM_SIZE - 12u) return port_guest_longjmp(env, value);
    const u32 *buf = (const u32 *)(uintptr_t)env;
    u32 sp = guest_fold(buf[0]), entry = buf[2];
    u32 target = port_tx_branch_target(entry, NULL);
    for (u32 i = 0; i < g_nsite; i++)
        if (g_site[i].coro == running && (!server || g_site[i].armed > server->armed)) server = &g_site[i];
    for (u32 i = 0; i < GUEST_RF_STACKS; i++) {
        if (g_rf[i].env == env) {
            fiber = &g_rf[i];
            break;
        }
        if (!fiber && !g_rf[i].worker) fiber = &g_rf[i];
    }
    if (!server || !fiber || sp - GUEST_RAM_BASE >= GUEST_RAM_SIZE || !guest_is_ram(entry) ||
        (!port_code_function(entry) && !(target && port_code_function(target))))
        return port_guest_longjmp(env, value);
    if (fiber->sp != sp || fiber->entry != entry) {
        host_coro_delete(fiber->worker);
        fiber->env = env, fiber->sp = sp, fiber->entry = entry;
        fiber->stack_top = guest_rf_stack_top((u32)(fiber - g_rf));
        if (!fiber->stack_top) port_exit("RF: the guest could not map a translated worker stack", 1);
        fiber->worker = host_coro_create(rf_worker, fiber);
        if (!fiber->worker) port_exit("RF: the host could not make a worker coroutine", 1);
    }
    fiber->server = host_coro_self();
    /* The RF scheduler's buffer is armed immediately before it calls the worker. */
    fiber->server_env = guest_fold(server->env);
    g_rf_active = fiber;
    rf_switch(fiber->worker);
    g_rf_active = parent;
    return value;
}
