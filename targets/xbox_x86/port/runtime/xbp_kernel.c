/* The kernel's exports as host calls: xb_kernel_call (what every xb_kernel_stubs.c body calls) finds the ordinal's host
 * body, runs it and pops its arguments; an export with no body stops the run loudly, naming it. This file holds the
 * dispatch, the processor block and main thread the title sees through fs:, the data exports, and the small exports
 * (strings, time, critical sections, debug output, the AV pack, settings); xbp_kernel_mem.c, _sync.c and _io.c the rest.
 * Values the kernel would read from the console (settings, hardware revision) are those of a retail NTSC console.
 *
 * Nearest existing: targets/xbox_x86/runtime/xb_kernel_stubs.c (every import a loud stop, the judge's mock) - this is
 * the port's side of that interface. */
#include <windows.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

static XbpK s_k[XBP_KORD_MAX];
static u32 s_kcount[XBP_KORD_MAX], s_kdata[XBP_KORD_MAX], s_kdata_next = XBP_K_DATA;

void xbp_k_set(u32 ordinal, XbpK h) { s_k[ordinal] = h; }
u32 xbp_kernel_data(u32 o) { return o < XBP_KORD_MAX ? s_kdata[o] : 0; }

void xb_kernel_call(XbCpu *c, u32 ordinal, const char *name, u32 purge)
{
    u32 r;
    if (ordinal >= XBP_KORD_MAX || !s_k[ordinal]) xbp_stop("kernel", name, ordinal);
    if (!s_kcount[ordinal]++) port_log("kernel: first %s\n", name);
    r = s_k[ordinal](c);
    c->eax = r;
    c->esp += 4u + purge;
}

int xbp_gstr(u32 a, char *out, u32 cap)
{
    u32 n = 0;
    while (n + 1u < cap && a && xbp_ram(a + n, 1) && rd8(a + n)) out[n] = (char)rd8(a + n), n++;
    out[n] = 0;
    return (int)n;
}

int xbp_astr(u32 p, char *out, u32 cap)
{
    u32 len = p ? rd16(p) : 0, buf = p ? rd32(p + 4u) : 0, n = 0;
    for (; n < len && n + 1u < cap && buf; n++) out[n] = (char)rd8(buf + n);
    out[n] = 0;
    return (int)n;
}

/* ---- debug output: DbgPrint's format with the guest's arguments ---- */
static u32 k_dbg_print(XbCpu *c)
{
    char fmt[512], out[1024], spec[16], s[256];
    u32 ap = c->esp + 8u, o = 0;
    xbp_gstr(KARG(0), fmt, sizeof fmt);
    for (const char *p = fmt; *p && o < sizeof out - 300u; p++) {
        u32 k = 0;
        if (*p != '%') {
            out[o++] = *p;
            continue;
        }
        spec[k++] = *p++;
        while (*p && strchr("-+ #0123456789.lh", *p) && k < 12u) spec[k++] = *p++;
        if (!*p) break;
        spec[k++] = *p, spec[k] = 0;
        if (*p == '%') out[o++] = '%';
        else if (*p == 's') xbp_gstr(rd32(ap), s, sizeof s), ap += 4u, o += (u32)sprintf_s(out + o, sizeof out - o, "%s", s);
        else if (*p == 'f' || *p == 'g' || *p == 'e') o += (u32)sprintf_s(out + o, sizeof out - o, "<float>"), ap += 8u;
        else o += (u32)sprintf_s(out + o, sizeof out - o, spec, rd32(ap)), ap += 4u;
    }
    out[o] = 0;
    port_log("DbgPrint: %s%s", out, o && out[o - 1] == '\n' ? "" : "\n");
    return 0;
}

/* ---- strings ---- */
static u32 k_init_ansi(XbCpu *c)
{
    u32 d = KARG(0), s = KARG(1), n = 0;
    while (s && rd8(s + n)) n++;
    wr16(d, n), wr16(d + 2u, s ? n + 1u : 0), wr32(d + 4u, s);
    return 0;
}

static u32 k_equal_string(XbCpu *c)
{
    char a[512], b[512];
    int la = xbp_astr(KARG(0), a, sizeof a), lb = xbp_astr(KARG(1), b, sizeof b);
    return la == lb && !((KARG(2) & 0xFFu) ? _stricmp(a, b) : strcmp(a, b));
}

static u32 k_ansi_to_unicode(XbCpu *c)
{
    u32 d = KARG(0), s = KARG(1), len, buf, dst, size;
    if (!xbp_ram(d, 8) || !xbp_ram(s, 8)) return 0xC000000Du;
    len = rd16(s), buf = rd32(s + 4u), size = 2u * (len + 1u);
    if (size > 0xFFFFu || (len && !xbp_ram(buf, len))) return 0xC000000Du;
    if (KARG(2) & 0xFFu) {
        u32 p = xbp_alloc(size, 16u, 0, XBP_KRES, 1);
        if (p == 0xFFFFFFFFu) return 0xC0000017u;
        dst = XBP_KSEG | p;
        wr32(d + 4u, dst), wr16(d + 2u, size);
    } else {
        if (rd16(d + 2u) < size) return 0x80000005u; /* STATUS_BUFFER_OVERFLOW */
        dst = rd32(d + 4u);
        if (!xbp_ram(dst, size)) return 0xC000000Du;
    }
    for (u32 i = 0; i < len; i++) wr16(dst + 2u * i, rd8(buf + i));
    wr16(dst + 2u * len, 0), wr16(d, 2u * len);
    return 0;
}

static u32 k_free_unicode(XbCpu *c)
{
    u32 s = KARG(0), buf = rd32(s + 4u);
    if (buf) xbp_free(buf);
    wr32(s, 0), wr32(s + 4u, 0);
    return 0;
}

static u32 k_unicode_to_ansi(XbCpu *c)
{
    u32 d = KARG(0), s = KARG(1), len = rd16(s) / 2u, buf = rd32(s + 4u), dst;
    if (KARG(2) & 0xFFu) {
        u32 p = xbp_alloc(len + 1u, 16u, 0, XBP_KRES, 1);
        if (p == 0xFFFFFFFFu) return 0xC0000017u;
        wr32(d + 4u, XBP_KSEG | p), wr16(d + 2u, len + 1u);
    } else if (rd16(d + 2u) < len + 1u) return 0x80000005u; /* STATUS_BUFFER_OVERFLOW */
    dst = rd32(d + 4u);
    for (u32 i = 0; i < len; i++) wr8(dst + i, rd16(buf + 2u * i) < 0x80u ? rd16(buf + 2u * i) : '?');
    wr8(dst + len, 0), wr16(d, len);
    return 0;
}

static u32 k_compare_ulong(XbCpu *c)
{
    u32 s = KARG(0), n = KARG(1) & ~3u, pat = KARG(2), i = 0;
    while (i < n && rd32(s + i) == pat) i += 4u;
    return i;
}

static u32 k_status_to_dos(XbCpu *c)
{
    static const u32 map[][2] = {{0, 0}, {0xC0000034u, 2}, {0xC000003Au, 3}, {0xC0000022u, 5}, {0xC0000008u, 6},
                                 {0xC0000017u, 8}, {0xC0000011u, 38}, {0x00000102u, 1460}, {0xC000000Du, 87},
                                 {0x00000103u, 997}, {0xC0000120u, 995}};
    for (u32 i = 0; i < sizeof map / sizeof map[0]; i++)
        if (map[i][0] == KARG(0)) return map[i][1];
    return 317u; /* ERROR_MR_MID_NOT_FOUND */
}

/* ---- time ---- */
void xbp_query_system_time(u32 dest)
{
    FILETIME ft;
    GetSystemTimeAsFileTime(&ft);
    wr32(dest, ft.dwLowDateTime);
    wr32(dest + 4u, ft.dwHighDateTime);
}

static u32 k_query_system_time(XbCpu *c)
{
    xbp_query_system_time(KARG(0));
    return 0;
}

static u32 k_interrupt_time(XbCpu *c)
{
    static LARGE_INTEGER f, t0;
    LARGE_INTEGER t;
    u64 v;
    if (!f.QuadPart) QueryPerformanceFrequency(&f), QueryPerformanceCounter(&t0);
    QueryPerformanceCounter(&t);
    v = (u64)((double)(t.QuadPart - t0.QuadPart) * 1e7 / (double)f.QuadPart);
    c->edx = (u32)(v >> 32);
    return (u32)v;
}

static u32 k_time_to_fields(XbCpu *c)
{
    FILETIME ft;
    SYSTEMTIME st;
    u32 tf = KARG(1);
    ft.dwLowDateTime = rd32(KARG(0)), ft.dwHighDateTime = rd32(KARG(0) + 4u);
    FileTimeToSystemTime(&ft, &st);
    wr16(tf, st.wYear), wr16(tf + 2u, st.wMonth), wr16(tf + 4u, st.wDay), wr16(tf + 6u, st.wHour);
    wr16(tf + 8u, st.wMinute), wr16(tf + 10u, st.wSecond), wr16(tf + 12u, st.wMilliseconds), wr16(tf + 14u, st.wDayOfWeek);
    return 0;
}

static u32 k_fields_to_time(XbCpu *c)
{
    FILETIME ft;
    SYSTEMTIME st;
    u32 tf = KARG(0);
    memset(&st, 0, sizeof st);
    st.wYear = (WORD)rd16(tf), st.wMonth = (WORD)rd16(tf + 2u), st.wDay = (WORD)rd16(tf + 4u), st.wHour = (WORD)rd16(tf + 6u);
    st.wMinute = (WORD)rd16(tf + 8u), st.wSecond = (WORD)rd16(tf + 10u), st.wMilliseconds = (WORD)rd16(tf + 12u);
    if (!SystemTimeToFileTime(&st, &ft)) return 0;
    wr32(KARG(1), ft.dwLowDateTime), wr32(KARG(1) + 4u, ft.dwHighDateTime);
    return 1;
}

/* ---- critical sections: owned by the running thread's KTHREAD; another thread yields until it is free ---- */
static u32 cur_kthread(void) { return rd32(XBP_KBLK + XBP_K_PCR + 0x28u); }

static u32 k_cs_init(XbCpu *c)
{
    u32 cs = KARG(0);
    for (u32 i = 0; i < 0x1Cu; i += 4u) wr32(cs + i, 0);
    wr8(cs, 1), wr8(cs + 2u, 4), wr32(cs + 8u, cs + 8u), wr32(cs + 12u, cs + 8u);
    wr32(cs + 0x10u, 0xFFFFFFFFu);
    return 0;
}

static int cs_take(u32 cs, u32 me)
{
    u32 owner = rd32(cs + 0x18u);
    if (owner && owner != me) return 0;
    wr32(cs + 0x10u, rd32(cs + 0x10u) + 1u);
    if (owner == me) wr32(cs + 0x14u, rd32(cs + 0x14u) + 1u);
    else wr32(cs + 0x18u, me), wr32(cs + 0x14u, 1);
    return 1;
}

static u32 k_cs_enter(XbCpu *c)
{
    u32 cs = KARG(0), me = cur_kthread();
    while (!cs_take(cs, me)) xbp_thread_yield(XBP_Y_YIELD, 0, 0);
    return 0;
}

static u32 k_cs_try(XbCpu *c) { return (u32)cs_take(KARG(0), cur_kthread()); }

static u32 k_cs_leave(XbCpu *c)
{
    u32 cs = KARG(0), r = rd32(cs + 0x14u);
    wr32(cs + 0x14u, r ? r - 1u : 0);
    if (r <= 1u) wr32(cs + 0x18u, 0);
    wr32(cs + 0x10u, rd32(cs + 0x10u) - 1u);
    return 0;
}

/* ---- the console's settings, sections, firmware ---- */
static u32 k_query_setting(XbCpu *c)
{
    static const u32 video = 0x00400000u;
    u32 idx = KARG(0), v = 0;
    if (idx == 0xFFu) { /* XC_MAX_OS: the full EEPROM user settings block */
        u32 dest = KARG(2);
        u8 *block = xbp_ram(dest, 0x60u);
        if (KARG(1)) wr32(KARG(1), 3); /* REG_BINARY */
        if (KARG(4)) wr32(KARG(4), 0x60u);
        if (KARG(3) < 0x60u) return 0xC0000023u; /* STATUS_BUFFER_TOO_SMALL */
        if (!block) return 0xC000000Du;
        memset(block, 0, 0x60u);
        wr32(dest + 0x30u, 1);       /* English */
        wr32(dest + 0x34u, video);
        wr32(dest + 0x58u, 2);       /* UTC with daylight saving disabled */
        wr32(dest + 0x5Cu, 1);       /* DVD region 1 */
        return 0;
    }
    switch (idx) {
    case 0x7u: v = 1; break;              /* language: English */
    case 0x8u: v = video; break;          /* video: 480p not enabled, 60 Hz */
    case 0x11u: v = 2; break;             /* miscellaneous flags: daylight saving disabled */
    case 0x12u: v = 1; break;             /* DVD region */
    case 0x103u: v = 0x00400100u; break;  /* AV region: NTSC-M */
    case 0x104u: v = 0x80000007u; break;  /* game region: every region */
    default: v = 0; break;
    }
    if (KARG(1)) wr32(KARG(1), 4);
    if (KARG(3) >= 4u) wr32(KARG(2), v);
    if (KARG(4)) wr32(KARG(4), 4);
    return 0;
}

static u32 k_load_section(XbCpu *c) { return xbp_xbe_section_load(KARG(0)); }
static u32 k_unload_section(XbCpu *c) { xbp_xbe_section_unload(KARG(0)); return 0; }
static u32 k_zero(XbCpu *c) { (void)c; return 0; }
static u32 k_return_to_firmware(XbCpu *c) { xbp_stop("reboot", "the title asked to leave (HalReturnToFirmware)", KARG(0)); }
static u32 k_bug_check(XbCpu *c) { xbp_stop("bugcheck", "KeBugCheck", KARG(0)); }
static u32 k_raise(XbCpu *c) { xbp_stop("exception", "RtlRaiseException (no SEH dispatch yet)", rd32(KARG(0))); }

static u32 k_unwind(XbCpu *c)
{
    u32 pcr = XBP_KBLK + XBP_K_PCR, frame = KARG(0), at = rd32(pcr);
    while (at != 0xFFFFFFFFu && at != frame && xbp_ram(at, 8)) at = rd32(at);
    wr32(pcr, at == frame ? frame : 0xFFFFFFFFu);
    c->eax = KARG(3);
    return KARG(3);
}

static void data_exports(void)
{
    for (u32 i = 0; i < xbp_kdata_n; i++) {
        u32 o = xbp_kdata[i], size = o == 354u ? 0x100u : 0x40u;
        if (s_kdata_next + size > XBP_K_TLS) break;
        s_kdata[o] = XBP_KBLK + s_kdata_next;
        s_kdata_next += size;
    }
    if (s_kdata[40]) wr32(s_kdata[40], 3);          /* HalDiskCachePartitionCount */
    if (s_kdata[322]) wr8(s_kdata[322] + 4u, 0xA2), wr8(s_kdata[322] + 5u, 0xB1); /* XboxHardwareInfo: GPU, MCP */
    if (s_kdata[324]) wr16(s_kdata[324], 1), wr16(s_kdata[324] + 4u, 5838), wr16(s_kdata[324] + 6u, 1);
    if (s_kdata[356]) wr32(s_kdata[356], 0);        /* HalBootSMCVideoMode */
}

void xbp_kernel_init(void)
{
    u32 pcr = XBP_KBLK + XBP_K_PCR, th = XBP_KBLK + XBP_K_THREAD;
    static const struct { u16 o; XbpK h; } k[] = {
        {1, k_zero}, {2, k_zero}, {3, k_zero}, {4, k_zero}, {8, k_dbg_print}, {24, k_query_setting}, {47, k_zero},
        {49, k_return_to_firmware}, {95, k_bug_check}, {125, k_interrupt_time}, {128, k_query_system_time},
        {151, k_zero}, {252, k_zero}, {253, k_zero}, /* PhyGetLinkState (disconnected), PhyInitialize (success) */
        {260, k_ansi_to_unicode}, {269, k_compare_ulong}, {277, k_cs_enter}, {279, k_equal_string},
        {287, k_free_unicode}, {289, k_init_ansi},
        {291, k_cs_init}, {294, k_cs_leave}, {301, k_status_to_dos}, {302, k_raise}, {304, k_fields_to_time}, {306, k_cs_try},
        {305, k_time_to_fields}, {308, k_unicode_to_ansi}, {312, k_unwind}, {327, k_load_section},
        {328, k_unload_section}, {358, k_zero}, {360, k_zero}};
    wr32(pcr, 0xFFFFFFFFu);                                         /* NtTib.ExceptionList: the end of the chain */
    wr32(pcr + 4u, XBP_STACK_TOP), wr32(pcr + 8u, XBP_STACK_TOP - XBP_STACK_SIZE);
    wr32(pcr + 0x18u, pcr), wr32(pcr + 0x1Cu, pcr), wr32(pcr + 0x20u, pcr + 0x28u), wr32(pcr + 0x28u, th);
    wr8(th, 6), wr32(th + 0x1Cu, XBP_STACK_TOP), wr32(th + 0x20u, XBP_STACK_TOP - XBP_STACK_SIZE);
    data_exports();
    for (u32 i = 0; i < sizeof k / sizeof k[0]; i++) s_k[k[i].o] = k[i].h;
    xbp_kmem_register();
    xbp_ksync_register();
    xbp_kio_register();
    xbp_kxc_register();
}

/* The boot thread's TLS as XapiThreadStartup lays out every other thread's: KTHREAD.TlsData points at a word holding
 * the address of the data that follows it (the template copied, then zeros). */
void xbp_kernel_tls(u32 dir)
{
    u32 th = XBP_KBLK + XBP_K_THREAD, blk = XBP_KBLK + XBP_K_TLS, lo, hi, zf, size;
    if (!dir) return;
    lo = rd32(dir), hi = rd32(dir + 4u), zf = rd32(dir + 16u);
    if (hi < lo || hi - lo + zf > 0x7FF0u) xbp_stop("xbe", "a TLS template bigger than the kit's block", hi - lo + zf);
    for (u32 i = 0; i < hi - lo; i++) wr8(blk + 4u + i, rd8(lo + i));
    for (u32 i = 0; i < zf; i++) wr8(blk + 4u + hi - lo + i, 0);
    /* the entry's own size (XAPI: ((data + zeros + 15) & ~15) + 4, the first word pointing at the data); the block ends
     * at StackBase, fs:[4], as every thread's does (xbp_thread.c) */
    size = ((hi - lo + zf + 15u) & ~15u) + 4u;
    wr32(th + 0x28u, blk), wr32(blk, blk + 4u), wr32(th + 0x1Cu, blk + size);
    wr32(XBP_KBLK + XBP_K_PCR + 4u, blk + size);
    if (rd32(dir + 8u)) wr32(rd32(dir + 8u), 0);
    port_log("tls: %u bytes of template, %u of zeros at %08x\n", hi - lo, zf, blk);
}

void xbp_kernel_report(void)
{
    char line[1200];
    int n = sprintf_s(line, sizeof line, "kernel calls:");
    u32 kinds = 0;
    for (u32 o = 0; o < XBP_KORD_MAX; o++)
        if (s_kcount[o]) {
            kinds++;
            if (n < 1100) n += sprintf_s(line + n, sizeof line - n, " %s x%u", xbp_kernel_names[o] ? xbp_kernel_names[o] : "?", s_kcount[o]);
        }
    port_log("%s (%u exports)\n", line, kinds);
}
