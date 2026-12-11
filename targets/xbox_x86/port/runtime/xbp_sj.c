/* setjmp and longjmp across translated code. The translator gives a call to the title's setjmp (XBX86_SETJMP, from
 * libmatch's names) the port form: a host setjmp in the calling function's own frame, then the guest setjmp, then the
 * registers to come back with (xb_sj_mark). The title's longjmp is the host's: it finds the host buffer of that guest
 * jmp_buf and jumps there, and the call site carries on with the marked registers and eax the value given, as the
 * console's setjmp returning a second time. D3DX's JPEG loader leaves this way on every file that is not a JPEG.
 *
 * Nearest existing: none in the kits - the GameCube and Xbox 360 titles seen do not longjmp. */
#include <setjmp.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

#define SJ_N 64u

typedef struct Sj {
    u32 gbuf, esp, ebp, ebx, esi, edi, depth, val, marked, pad[3]; /* jb on its 16-byte boundary without padding */
    jmp_buf jb;
} Sj;

static Sj s_sj[SJ_N], *s_land;
static u32 s_next, s_jumps;

static Sj *slot(u32 gbuf, int make)
{
    for (u32 i = 0; i < SJ_N; i++)
        if (s_sj[i].gbuf == gbuf) return &s_sj[i];
    if (!make) return NULL;
    s_next = (s_next + 1u) % SJ_N;
    memset(&s_sj[s_next], 0, sizeof s_sj[s_next]);
    s_sj[s_next].gbuf = gbuf;
    return &s_sj[s_next];
}

jmp_buf *xb_sj_host(XbCpu *c) { return &slot(rd32(c->esp + 4u), 1)->jb; } /* [esp] the return address, [esp+4] the jmp_buf */

void xb_sj_mark(XbCpu *c)
{
    Sj *s = slot(rd32(c->esp), 1); /* cdecl: the argument is still on the stack */
    s->esp = c->esp, s->ebp = c->ebp, s->ebx = c->ebx, s->esi = c->esi, s->edi = c->edi;
    s->depth = xbp_call_depth_get(), s->marked = 1;
}

void xb_sj_landed(XbCpu *c)
{
    Sj *s = s_land;
    c->esp = s->esp, c->ebp = s->ebp, c->ebx = s->ebx, c->esi = s->esi, c->edi = s->edi, c->eax = s->val;
    xbp_call_depth_set(s->depth);
}

void xbp_longjmp(XbCpu *c)
{
    u32 g = rd32(c->esp + 4u), v = rd32(c->esp + 8u);
    Sj *s = slot(g, 0);
    if (!s || !s->marked) xbp_stop("longjmp", "a longjmp to a jmp_buf no translated setjmp marked", g);
    if (s_jumps++ < 4u) port_log("libc: longjmp to %08x (value %u)\n", g, v);
    s->val = v ? v : 1u;
    s_land = s;
    longjmp(s->jb, 1);
}
