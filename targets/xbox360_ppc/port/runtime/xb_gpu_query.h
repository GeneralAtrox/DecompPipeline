/* Native visibility queries, indexed by their guest object address. */
typedef struct GpuQuery {
    u32 guest;
    ID3D11Query *query;
    int phase;
    struct GpuQuery *next;
} GpuQuery;

static GpuQuery *s_queries;

static GpuQuery **query_link(u32 guest)
{
    GpuQuery **q = &s_queries;
    while (*q && (*q)->guest != guest) q = &(*q)->next;
    return q;
}

void xb_gpu_query_issue(u32 guest, int begin)
{
    GpuQuery **link = query_link(guest), *q = *link;
    if (!q && begin) {
        D3D11_QUERY_DESC desc = {D3D11_QUERY_OCCLUSION, 0};
        q = calloc(1, sizeof *q);
        gpu_init();
        if (!q || FAILED(ID3D11Device_CreateQuery(s_dev, &desc, &q->query)))
            xb_stop("d3d_query", "cannot create a host visibility query", guest);
        q->guest = guest;
        *link = q;
    }
    if (!q) return;
    if (begin) {
        if (q->phase != 1) ID3D11DeviceContext_Begin(s_ctx, (ID3D11Asynchronous *)q->query);
        q->phase = 1;
    } else if (q->phase == 1) {
        ID3D11DeviceContext_End(s_ctx, (ID3D11Asynchronous *)q->query);
        q->phase = 2;
    }
}

int xb_gpu_query_result(u32 guest, u64 *samples)
{
    GpuQuery *q = *query_link(guest);
    if (!q || q->phase != 2) return 0;
    HRESULT hr = ID3D11DeviceContext_GetData(s_ctx, (ID3D11Asynchronous *)q->query, samples, sizeof *samples, 0);
    if (FAILED(hr)) gpu_fail("read visibility query", hr);
    return hr == S_OK;
}

void xb_gpu_query_release(u32 guest)
{
    GpuQuery **link = query_link(guest), *q = *link;
    if (q) {
        *link = q->next;
        if (q->phase == 1) ID3D11DeviceContext_End(s_ctx, (ID3D11Asynchronous *)q->query);
        ID3D11Query_Release(q->query);
        free(q);
    }
}

void xb_gpu_wait_commands(void)
{
    static ID3D11Query *event;
    if (!s_ctx) return;
    if (!event) {
        D3D11_QUERY_DESC desc = {D3D11_QUERY_EVENT, 0};
        HRESULT hr = ID3D11Device_CreateQuery(s_dev, &desc, &event);
        if (FAILED(hr)) gpu_fail("create command completion event", hr);
    }
    ID3D11Asynchronous *marker = (ID3D11Asynchronous *)event;
    ID3D11DeviceContext_End(s_ctx, marker);
    ID3D11DeviceContext_Flush(s_ctx);
    HRESULT hr;
    while ((hr = ID3D11DeviceContext_GetData(s_ctx, marker, NULL, 0, D3D11_ASYNC_GETDATA_DONOTFLUSH)) == S_FALSE)
        SwitchToThread();   /* not the tick: waiting for the submitted GPU commands */
    if (FAILED(hr)) gpu_fail("wait for command completion", hr);
}
