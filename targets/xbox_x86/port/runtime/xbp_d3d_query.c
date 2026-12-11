/* NV2A z-pass reports and the D3D8 visibility-test API share the host depth
 * buffer's occlusion counter. Readback is polled without stalling the GPU. */
#define COBJMACROS
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "base.h"
#include "present.h"

#define ZPASS_REPORT 1u
#define QUERY_PENDING 0x88760828u
#define INVALID_CALL 0x8876086Cu
#define OUT_OF_MEMORY 0x8007000Eu
#define REPORT_SLOTS 4096u

typedef struct Visibility {
    ID3D11Query *counter;
    u64 timestamp;
    u32 pixels, report;
    int issued;
} Visibility;

typedef struct RawReport {
    Visibility result;
    struct RawReport *next;
} RawReport;

static Visibility s_api[REPORT_SLOTS];
static RawReport *s_first, **s_last = &s_first;
static ID3D11Query *s_active, *s_ended;

static void release(ID3D11Query **q)
{
    if (*q) ID3D11Query_Release(*q);
    *q = NULL;
}

static void disable_count(void)
{
    if (!s_active) return;
    release(&s_ended);
    gfx_lock();
    ID3D11DeviceContext_End(g_gfx.ctx, (ID3D11Asynchronous *)s_active);
    gfx_unlock();
    s_ended = s_active;
    s_active = NULL;
}

static void clear_count(void)
{
    disable_count();
    release(&s_ended);
}

static int enable_count(void)
{
    const D3D11_QUERY_DESC desc = {D3D11_QUERY_OCCLUSION, 0};
    if (s_active) return 1;
    if (!g_gfx.dev || FAILED(ID3D11Device_CreateQuery(g_gfx.dev, &desc, &s_active))) return 0;
    gfx_lock();
    ID3D11DeviceContext_Begin(g_gfx.ctx, (ID3D11Asynchronous *)s_active);
    gfx_unlock();
    return 1;
}

static void issue(Visibility *v)
{
    disable_count();
    release(&v->counter);
    v->counter = s_ended;
    s_ended = NULL;
    v->timestamp = xbp_now_ms();
    v->pixels = 0;
    v->issued = 1;
}

static int available(Visibility *v)
{
    UINT64 samples;
    HRESULT hr;
    if (!v->issued) return 0;
    if (!v->counter) return 1;
    gfx_lock();
    hr = ID3D11DeviceContext_GetData(g_gfx.ctx, (ID3D11Asynchronous *)v->counter, &samples, sizeof samples, 0);
    gfx_unlock();
    if (hr != S_OK) return 0;
    v->pixels = samples > UINT32_MAX ? UINT32_MAX : (u32)samples;
    release(&v->counter);
    return 1;
}

static void write_report(const Visibility *v)
{
    wr32(v->report, (u32)v->timestamp);
    wr32(v->report + 4u, (u32)(v->timestamp >> 32));
    wr32(v->report + 8u, v->pixels);
    wr32(v->report + 12u, 0);
}

void xbp_query_poll(void)
{
    while (s_first && available(&s_first->result)) {
        RawReport *done = s_first;
        write_report(&done->result);
        s_first = done->next;
        free(done);
    }
    if (!s_first) s_last = &s_first;
}

int xbp_query_method(u32 method, u32 value)
{
    switch (method) {
    case 0x17C8u: /* CLEAR_REPORT_VALUE */
        if (value != ZPASS_REPORT) return 0;
        clear_count();
        return 1;
    case 0x17CCu: /* SET_ZPASS_PIXEL_COUNT_ENABLE */
        if (value) return enable_count();
        disable_count();
        return 1;
    case 0x17D0u: { /* GET_REPORT */
        u32 report = XBP_KSEG | (value & 0x00FFFFFFu);
        RawReport *pending;
        if (value >> 24 != ZPASS_REPORT) return 0;
        if (!xbp_ram(report, 16u)) return 0;
        pending = (RawReport *)calloc(1, sizeof *pending);
        if (!pending) return 0;
        pending->result.report = report;
        issue(&pending->result);
        *s_last = pending;
        s_last = &pending->next;
        return 1;
    }
    default:
        return 0;
    }
}

int xbp_query_call(const char *name, XbCpu *c, u32 *ret)
{
    u32 index;
    if (!strcmp(name, "D3DDevice_BeginVisibilityTest")) {
        clear_count();
        *ret = enable_count() ? 0 : OUT_OF_MEMORY;
    } else if (!strcmp(name, "D3DDevice_EndVisibilityTest")) {
        index = D3A(0);
        if (index >= REPORT_SLOTS) return *ret = INVALID_CALL, 1;
        issue(&s_api[index]);
        *ret = 0;
    } else if (!strcmp(name, "D3DDevice_GetVisibilityTestResult")) {
        index = D3A(0);
        if (index >= REPORT_SLOTS) return *ret = INVALID_CALL, 1;
        if (!available(&s_api[index])) return *ret = QUERY_PENDING, 1;
        if (D3A(1)) wr32(D3A(1), s_api[index].pixels);
        if (D3A(2)) {
            wr32(D3A(2), (u32)s_api[index].timestamp);
            wr32(D3A(2) + 4u, (u32)(s_api[index].timestamp >> 32));
        }
        *ret = 0;
    } else return -1;
    return 1;
}
