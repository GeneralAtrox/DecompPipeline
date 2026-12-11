/* The D3D8 CDevice push ring. The SDK writes packets through guest pointers and
 * commits them by advancing CDevice::m_pCurrent. The host drains committed
 * methods synchronously, so space can be reclaimed without polling PFIFO.
 *
 * Nearest existing: xbp_d3d_state.c handles the same state through public D3D
 * calls. Inline SDK code uses the NV2A method stream instead. */
#include <string.h>
#include "xbp_d3d.h"
#include "base.h"

enum {
    PB_CURRENT = 0x00, PB_THRESHOLD = 0x04, PB_BASE = 0x24,
    PB_END = 0x28, PB_PUT = 0x2C,
    PB_HEADROOM = 0x204, PB_DEFAULT_SIZE = 0x80000,
    NV097_SET_TEXTURE_CONTROL0 = 0x1B0C,
    NV097_SET_ZSTENCIL_CLEAR_VALUE = 0x1D8C,
    NV097_SET_COLOR_CLEAR_VALUE = 0x1D90,
    NV097_CLEAR_SURFACE = 0x1D94
};

static u32 s_size = PB_DEFAULT_SIZE;
static u32 s_base, s_end, s_read, s_zclear, s_color;
static u32 s_packets, s_wraps, s_unsupported;
static u8 s_seen[8][0x2000 / 4];

void xbp_push_init(void)
{
    u32 p;
    if (s_base) return;
    p = xbp_alloc(s_size, 0x1000u, 0, XBP_KRES, 1);
    if (p == 0xFFFFFFFFu) xbp_stop("memory", "no room for the D3D pushbuffer", s_size);
    s_read = s_base = XBP_KSEG | p;
    s_end = s_base + s_size;
    wr32(g_xd.device + PB_CURRENT, s_base);
    wr32(g_xd.device + PB_THRESHOLD, s_end - PB_HEADROOM);
    wr32(g_xd.device + PB_BASE, s_base);
    wr32(g_xd.device + PB_END, s_end);
    wr32(g_xd.device + PB_PUT, s_base);
    port_log("d3d pushbuffer: %08x..%08x, %u bytes\n", s_base, s_end, s_size);
}

static void push_method(u32 channel, u32 method, u32 value)
{
    if (channel == 0u) {
        if (method >= NV097_SET_TEXTURE_CONTROL0 && method <= NV097_SET_TEXTURE_CONTROL0 + 0xC0u &&
            (method - NV097_SET_TEXTURE_CONTROL0) % 0x40u == 0 && !(value & (1u << 30))) {
            u32 stage = (method - NV097_SET_TEXTURE_CONTROL0) / 0x40u;
            g_xd.tex[stage] = 0;
            XBP_MARK(g_xd.tex[stage]);
            return;
        }
        switch (method) {
        case 0x100u: return; /* NV097_NO_OPERATION */
        case NV097_SET_ZSTENCIL_CLEAR_VALUE: s_zclear = value; return;
        case NV097_SET_COLOR_CLEAR_VALUE: s_color = value; return;
        case NV097_CLEAR_SURFACE:
            g_xd.clears++;
            xbp_gpu_clear(value, s_color, (f32x)(s_zclear >> 8) / 16777215.0f, s_zclear & 0xFFu);
            return;
        default:
            if (xbp_query_method(method, value)) return;
            if (xbp_push_vertex_method(method, value)) return;
            if (xbp_d3d_simple_state(method, value)) return;
            break;
        }
    }
    s_unsupported++;
    if (!s_seen[channel][method / 4u]) {
        s_seen[channel][method / 4u] = 1;
        port_log("d3d pushbuffer: unhandled method %04x on subchannel %u (value %08x)\n", method, channel, value);
    }
}

void xbp_push_flush(void)
{
    u32 put;
    if (!s_base) return;
    xbp_query_poll();
    put = rd32(g_xd.device + PB_CURRENT);
    if ((put & 3u) || put < s_read || put > s_end)
        xbp_stop("d3d pushbuffer", "invalid write cursor", put);
    while (s_read < put) {
        u32 header = rd32(s_read);
        u32 method = header & 0x1FFCu, channel = (header >> 13) & 7u, count = (header >> 18) & 0x7FFu;
        u32 step = (header & 0x40000000u) ? 0u : 4u;
        if ((header & 0xA0030003u) || count > (put - s_read - 4u) / 4u ||
            (count && method + (count - 1u) * step >= 0x2000u))
            xbp_stop("d3d pushbuffer", "invalid or unsupported DMA packet", header);
        s_read += 4u;
        if (count) s_packets++;
        for (u32 i = 0; i < count; i++, s_read += 4u, method += step)
            push_method(channel, method, rd32(s_read));
    }
    wr32(g_xd.device + PB_PUT, put);
}

static u32 make_space(u32 bytes, u32 window)
{
    u32 current;
    xbp_push_init();
    xbp_push_flush();
    if (bytes > s_size - PB_HEADROOM || window > s_size)
        xbp_stop("d3d pushbuffer", "reservation exceeds ring size", bytes > window ? bytes : window);
    current = s_read;
    if (bytes + PB_HEADROOM > s_end - current || window > s_end - current) {
        current = s_read = s_base;
        wr32(g_xd.device + PB_CURRENT, current);
        wr32(g_xd.device + PB_PUT, current);
        s_wraps++;
    }
    return current;
}

int xbp_push_call(const char *name, XbCpu *c, u32 *ret)
{
    int default_space = !strcmp(name, "D3DDevice_MakeSpace");
    if (default_space || !strcmp(name, "D3D_MakeRequestedSpace") || !strcmp(name, "D3D::MakeRequestedSpace")) {
        if (!g_xd.device) xbp_stop("d3d pushbuffer", "reservation before device creation", 0);
        *ret = default_space ? make_space(PB_HEADROOM, PB_HEADROOM) : make_space(D3A(0), D3A(1));
        return 1;
    }
    if (!strcmp(name, "Direct3D_SetPushBufferSize")) {
        u32 size = D3A(0);
        if (s_base || size < 0x1000u || size > XBP_KRES - 0xFFFu) return *ret = 0x8876086Cu, 1;
        s_size = (size + 0xFFFu) & ~0xFFFu;
        return *ret = 0, 1;
    }
    if (!strcmp(name, "CDevice_KickOff") || !strcmp(name, "D3D::CDevice::KickOff") ||
        !strcmp(name, "D3DDevice_KickOff") || !strcmp(name, "D3DDevice_BlockUntilIdle") ||
        !strcmp(name, "D3DDevice_IsBusy")) {
        /* Dispatch has drained the guest ring. Draws use the same ordered host context. */
        return *ret = 0, 1;
    }
    return -1;
}

void xbp_push_report(void)
{
    if (s_base)
        port_log("d3d pushbuffer: %u packets, %u wraps, %u unhandled methods\n",
                 s_packets, s_wraps, s_unsupported);
}
