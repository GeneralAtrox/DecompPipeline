/* Kernel read completion for optical media. The XDVDFS reader in xbp_disc.c
 * handles sectors and directories. This layer owns guest I/O status and events. */
#include <windows.h>
#include "xbp.h"
#include "base.h"

static u32 s_reads;
static u64 s_bytes;

#define FILE_SYNC_OPTIONS 0x30u /* FILE_SYNCHRONOUS_IO_ALERT | FILE_SYNCHRONOUS_IO_NONALERT */

int xbp_trace_files(void) /* XBP_TRACE_FILES=1: every disc open and read in the log (debugging runs) */
{
    static int on = -1;
    if (on < 0) on = GetEnvironmentVariableA("XBP_TRACE_FILES", NULL, 0) > 0;
    return on;
}

/* Overlapped disc reads without an APC complete when the guest yields,
 * presents a frame, or reaches a scheduler tick. The caller can publish
 * its own request state before the status block changes. */
typedef struct DiscRead {
    u32 handle, event, iosb, buf, len, off;
} DiscRead;

static DiscRead s_pending_reads[64];
static u32 s_pending_count;

static void read_disc(XbpObj *o, u32 iosb, u32 buf, u32 len, u32 off)
{
    XbpDiscEnt e = {o->a, o->b, o->d};
    u8 *dst = xbp_ram(buf, len);
    u32 got;
    if (!dst && len) xbp_stop("fault", "a file read into memory outside guest RAM", buf);
    got = len ? xbp_disc_read(&e, off, dst, len) : 0;
    if (xbp_trace_files()) port_log("file: read %u at %u of %u -> %u into %08x\n", len, off, e.size, got, buf);
    o->c = off + got;
    s_reads++, s_bytes += got;
    wr32(iosb, 0), wr32(iosb + 4u, got);
}

void xbp_disc_io_poll(void)
{
    for (u32 i = 0; i < s_pending_count; i++) {
        DiscRead *r = &s_pending_reads[i];
        XbpObj *o = xbp_obj(r->handle);
        read_disc(o, r->iosb, r->buf, r->len, r->off);
        xbp_event_signal(r->handle);
        if (r->event) xbp_event_signal(r->event);
    }
    s_pending_count = 0;
}

void xbp_disc_io_cancel(u32 handle)
{
    u32 n = 0;
    for (u32 i = 0; i < s_pending_count; i++) {
        DiscRead r = s_pending_reads[i];
        if (r.handle == handle) {
            wr32(r.iosb, 0xC0000120u); /* STATUS_CANCELLED */
            if (r.event) xbp_event_signal(r.event);
        } else s_pending_reads[n++] = r;
    }
    s_pending_count = n;
}

u32 xbp_disc_io_read(XbCpu *c, XbpObj *o)
{
    u32 iosb = KARG(4), buf = KARG(5), len = KARG(6), off, event = KARG(1) & ~1u;
    off = KARG(7) ? rd32(KARG(7)) : o->c;
    if (off >= o->b && len) {
        wr32(iosb, 0xC0000011u), wr32(iosb + 4u, 0);
        return 0xC0000011u; /* STATUS_END_OF_FILE */
    }
    if (!(o->open_options & FILE_SYNC_OPTIONS) && !KARG(2) && len && KARG(7)) {
        XbpObj *e = event ? xbp_obj(event) : NULL;
        if (s_pending_count == sizeof s_pending_reads / sizeof s_pending_reads[0]) return 0xC000009Au;
        if (e) wr32(e->body + 4u, 0);
        wr32(o->body + 4u, 0);
        wr32(iosb, 0x103u), wr32(iosb + 4u, 0); /* STATUS_PENDING */
        s_pending_reads[s_pending_count++] = (DiscRead){KARG(0), event, iosb, buf, len, off};
        return 0x103u;
    }
    read_disc(o, iosb, buf, len, off);
    if (event) xbp_event_signal(event);
    xbp_apc_io(c, iosb);                     /* ReadFileEx's completion routine, at the next alertable wait */
    return 0;
}

void xbp_disc_io_counts(u32 *reads, u64 *bytes)
{
    *reads = s_reads;
    *bytes = s_bytes;
}
