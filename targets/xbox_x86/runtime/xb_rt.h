/* The C interface translated original-Xbox (x86-32) functions are written against: docs/XBOX_X86_TARGET.md.
   One form for every function: void xb_fn_ADDR(XbCpu *c). Registers and the six status flags live in XbCpu only at
   a function's edges and around calls; inside a function they are C locals (XB_ENTER, XB_SAVE, XB_LOAD), so the C
   compiler keeps them in host registers and drops flag computations nothing reads. Guest memory is little-endian
   and reached only through rd and wr. Our own code: nothing here comes from another project. */
#ifndef XB_RT_H
#define XB_RT_H
#include <setjmp.h>
#include <stdint.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;
typedef int64_t s64;

typedef struct XbF80 { /* an x87 register: the 80-bit extended format as bits */
    u64 sig; /* the significand, with its explicit integer bit */
    u32 se;  /* sign (bit 15) and exponent */
} XbF80;

typedef struct XbCpu {
    u32 eax, ecx, edx, ebx, esp, ebp, esi, edi;
    u32 cf, pf, af, zf, sf, of; /* each 0 or 1 */
    u32 df;                     /* the direction flag: string instructions step down when 1 */
    u32 mxcsr;                  /* SSE control and status; translated code never writes it (reset value 0x1F80) */
    u32 xmm[8][4];              /* the SSE registers, lowest lane first, as bit patterns (xb_sse.h) */
    u32 fs_base;                /* where fs: points: the kernel's per-thread block, owned by the port's kernel layer */
    XbF80 st[8];                /* the x87 registers by physical number (xb_x87.h) */
    u32 fcw, fsw;               /* x87 control word; status word without TOP */
    u32 ftop, fempty;           /* top of the x87 stack; a bit per empty physical register */
#ifdef XBP_PORT
    u32 irq_disabled;           /* inverted EFLAGS.IF, so a zero-initialized port CPU starts with interrupts enabled */
#endif
} XbCpu;

typedef struct XbEntry {
    u32 addr;
    void (*fn)(XbCpu *c);
} XbEntry;

u32 rd8(u32 a);
u32 rd16(u32 a);
u32 rd32(u32 a);
void wr8(u32 a, u32 v);
void wr16(u32 a, u32 v);
void wr32(u32 a, u32 v);

/* A call or tail jump to the function at target. On entry c holds the caller's registers and [c->esp] is the return
   address; on return c->esp is past it and past the arguments the callee removes. */
void xb_call(XbCpu *c, u32 target);
/* The same through a computed target (call reg, call [mem], jmp reg, a jump table's unlisted value); site is the
   instruction's address. A port resolves target through its function table and stops loudly, naming site, when
   target is not a function it knows. */
void xb_calli(XbCpu *c, u32 target, u32 site);
/* The processor's divide fault (a zero divisor or a quotient that does not fit) at the instruction at addr: it does
   not return. A port stops loudly; the judge drops the vector. */
void xb_divide_fault(XbCpu *c, u32 addr);
/* Taken at every backward jump: the judge's runner bounds a run with it; a port build defines it away. */
void xb_tick(XbCpu *c, u32 esp); /* a backward jump: the port delivers interrupts here (esp: the live stack top) */
#define XB_TICK() xb_tick(c, esp)

/* The console's own instructions (lift_bits.py), which only port builds translate and the port's runtime answers:
   int3 (kind 3) and hlt (0xf4) stop there; rdtsc, cpuid and the I/O ports answer as a retail console does. */
/* port runtime (targets/xbox_x86/port/runtime/xbp_sj.c): a setjmp call site, translated to return a second time */
jmp_buf *xb_sj_host(XbCpu *c);
void xb_sj_mark(XbCpu *c);
void xb_sj_landed(XbCpu *c);
void xb_trap(XbCpu *c, u32 addr, u32 kind);
u64 xb_rdtsc(void);
void xb_cpuid(u32 leaf, u32 sub, u32 out[4]);
u32 xb_port_in(u32 port, u32 bits);
void xb_port_out(u32 port, u32 bits, u32 v);

/* bsf and bsr of a value that is not zero. */
static inline u32 xb_bsf(u32 v)
{
    u32 i = 0;
    while (!(v & 1u)) v >>= 1, i++;
    return i;
}
static inline u32 xb_bsr(u32 v)
{
    u32 i = 31;
    while (!(v >> i)) i--;
    return i;
}

/* PF: 1 when the low byte of v has an even number of 1 bits. */
static inline u32 xb_par(u32 v)
{
    v &= 0xffu;
    v ^= v >> 4;
    return (0x9669u >> (v & 0xfu)) & 1u;
}

#define XB_ENTER(c) \
    u32 eax = (c)->eax, ecx = (c)->ecx, edx = (c)->edx, ebx = (c)->ebx, esp = (c)->esp, ebp = (c)->ebp, \
        esi = (c)->esi, edi = (c)->edi; \
    u32 cf = (c)->cf, pf = (c)->pf, af = (c)->af, zf = (c)->zf, sf = (c)->sf, of = (c)->of, \
        df = (c)->df
#define XB_SAVE(c) \
    ((c)->eax = eax, (c)->ecx = ecx, (c)->edx = edx, (c)->ebx = ebx, (c)->esp = esp, (c)->ebp = ebp, \
     (c)->esi = esi, (c)->edi = edi, (c)->cf = cf, (c)->pf = pf, (c)->af = af, (c)->zf = zf, (c)->sf = sf, \
     (c)->of = of, (c)->df = df)
#define XB_LOAD(c) \
    (eax = (c)->eax, ecx = (c)->ecx, edx = (c)->edx, ebx = (c)->ebx, esp = (c)->esp, ebp = (c)->ebp, \
     esi = (c)->esi, edi = (c)->edi, cf = (c)->cf, pf = (c)->pf, af = (c)->af, zf = (c)->zf, sf = (c)->sf, \
     of = (c)->of, df = (c)->df)

#include "xb_kernel.h"
#include "xb_x87.h"

#endif
