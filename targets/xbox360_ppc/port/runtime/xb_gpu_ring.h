/* xb_gpu_draw.h, the constant buffer ring and the constants' write count (one translation unit with xb_gpu.c; here for the 400-line cap) */

static volatile LONG s_const_epoch[2];   /* XB_CONST_DIRTY: writes of s_const (xb_d3d_tex.h constants_from_device) */

/* XB_CB_RING (on by default; =0 one buffer each, mapped with a discard every upload, as before): the float constants and the kit's registers are
 * written into one large buffer with no-overwrite maps, each block at the next free offset, and bound there (Direct3D 11.1's *SetConstantBuffers1).
 * A discard of a small buffer makes the driver find it new memory, three times a draw (the system time under gpu_draw, 4.9 ms of a 63 ms gameplay
 * frame on MAGNUS, 2026-11-15). Only when the ring is full is it discarded, and then every block is written again (ring_room). With no 11.1
 * offsets or no-overwrite maps on constant buffers, one log line and the old buffers */
#define RING_BYTES (4u << 20)
static ID3D11Buffer *s_ring;
static ID3D11DeviceContext1 *s_ctx1;
static UINT s_ring_at = RING_BYTES, s_cb_first[2], s_kit_first;
static int s_ring_discard = 1, s_kit_have;
static u32 s_kit_last[XB_KIT_CB_WORDS];   /* XB_SET_FILTER: the kit's registers last sent */

static int cb_ring_on(void)
{
    static int on = -1;
    if (on < 0) {
        const char *e = getenv("XB_CB_RING");
        D3D11_FEATURE_DATA_D3D11_OPTIONS o;
        D3D11_BUFFER_DESC bd;
        HRESULT h;
        on = 0;
        if (e && e[0] == '0') return on;
        memset(&o, 0, sizeof o);
        if (FAILED(ID3D11Device_CheckFeatureSupport(s_dev, D3D11_FEATURE_D3D11_OPTIONS, &o, sizeof o)) || !o.ConstantBufferOffsetting || !o.MapNoOverwriteOnDynamicConstantBuffer
            || FAILED(ID3D11DeviceContext_QueryInterface(s_ctx, &IID_ID3D11DeviceContext1, (void **)&s_ctx1))) {
            port_log("d3d constant ring (XB_CB_RING) off: the device has no Direct3D 11.1 constant buffer offsets or no-overwrite maps; a buffer each, as before\n");
            return on;
        }
        memset(&bd, 0, sizeof bd);
        bd.ByteWidth = RING_BYTES;
        bd.Usage = D3D11_USAGE_DYNAMIC;
        bd.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        bd.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
        if (FAILED(h = ID3D11Device_CreateBuffer(s_dev, &bd, 0, &s_ring))) {
            s_ring = 0;
            port_log("d3d constant ring (XB_CB_RING) off: no %u MB constant buffer (%08lx); a buffer each, as before\n", RING_BYTES >> 20, (unsigned long)h);
            return on;
        }
        on = 1;
        port_log("d3d constant ring (XB_CB_RING) on: %u MB, constants written with no-overwrite maps and bound at their offsets\n", RING_BYTES >> 20);
    }
    return on;
}

/* Room for a draw's blocks before any is written: a discard leaves no earlier block in the ring, so each is written again */
static void ring_room(UINT need)
{
    if (!cb_ring_on() || s_ring_at + need <= RING_BYTES) return;
    s_ring_at = 0, s_ring_discard = 1;
    s_const_dirty[0] = s_const_dirty[1] = 1, s_kit_have = 0;
}

static UINT ring_put(const void *p, UINT n)
{
    D3D11_MAPPED_SUBRESOURCE m;
    UINT at = s_ring_at;
    if (FAILED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)s_ring, 0, s_ring_discard ? D3D11_MAP_WRITE_DISCARD : D3D11_MAP_WRITE_NO_OVERWRITE, 0, &m))) return ~0u;
    s_ring_discard = 0;
    memcpy((unsigned char *)m.pData + at, p, n);
    ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)s_ring, 0);
    s_ring_at += (n + 255u) & ~255u;
    return at;
}

/* A constant buffer slot (num 0: a whole buffer, the old call), not set again when the filter knows it holds that already */
static void bind_cb(int sf, int ps, unsigned slot, ID3D11Buffer *b, UINT first, UINT num)
{
    ID3D11Buffer **cb = ps ? s_sf.pcb : s_sf.vcb;
    UINT *fc = ps ? s_sf.pfirst : s_sf.vfirst;
    if (sf && cb[slot] == b && fc[slot] == first) return;
    if (num && ps) ID3D11DeviceContext1_PSSetConstantBuffers1(s_ctx1, slot, 1, &b, &first, &num);
    else if (num) ID3D11DeviceContext1_VSSetConstantBuffers1(s_ctx1, slot, 1, &b, &first, &num);
    else if (ps) ID3D11DeviceContext_PSSetConstantBuffers(s_ctx, slot, 1, &b);
    else ID3D11DeviceContext_VSSetConstantBuffers(s_ctx, slot, 1, &b);
    cb[slot] = b, fc[slot] = first;
}
