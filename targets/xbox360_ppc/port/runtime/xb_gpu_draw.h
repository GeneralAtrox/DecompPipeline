/* xb_gpu.c, shaders, blending, sampling, the draw, resolve, present and the frame dump (one translation unit with it, for its device; here for the 400-line cap) */
/* A row's host shader objects, from the build's bytecode (gen_xbox.py compiles every converted shader once and links it in, so the game never waits
 * on the compiler: the user's run of 2026-11-12 compiled 203 during play, 8.2 s in all). A row with no bytecode (a build without the compiler) is
 * compiled here from its HLSL as before. *compiled says which */
extern int g_fcap_on;   /* port/base/frame_capture.h: xb_gpu.c takes it in after this file (xb_gpu_fcap.h); the indexed draw tests it here */
static void make_host(HostShader *h, const XbShader *s, int *compiled)
{
    *compiled = 0;
    h->addr = s->addr;
    h->vertex_texture = s->vertex_texture;
    if (s->is_ps) {
        if (s->code_len) ID3D11Device_CreatePixelShader(s_dev, xb_shader_dxbc + s->code_off, s->code_len, 0, &h->ps);
        else {
            ID3DBlob *code = compile(s->hlsl, "ps_5_0", "pixel shader");
            ID3D11Device_CreatePixelShader(s_dev, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), 0, &h->ps);
            ID3D10Blob_Release(code);
            *compiled = 1;
        }
        return;
    }
    if (s->code_len) h->vs_bytes = xb_shader_dxbc + s->code_off, h->vs_len = s->code_len;
    else {
        h->vs_code = compile(s->hlsl, "vs_5_0", "vertex shader");
        h->vs_bytes = ID3D10Blob_GetBufferPointer(h->vs_code), h->vs_len = ID3D10Blob_GetBufferSize(h->vs_code);
        *compiled = 1;
    }
    ID3D11Device_CreateVertexShader(s_dev, h->vs_bytes, h->vs_len, 0, &h->vs);
    if (s->gs_rect) {
        if (s->gs_len) ID3D11Device_CreateGeometryShader(s_dev, xb_shader_dxbc + s->gs_off, s->gs_len, 0, &h->gs);
        else {
            ID3DBlob *code = compile(s->gs_rect, "gs_5_0", "rect list geometry shader");
            ID3D11Device_CreateGeometryShader(s_dev, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), 0, &h->gs);
            ID3D10Blob_Release(code);
            *compiled = 1;
        }
    }
}

/* Before play: worker threads make every row with bytecode (the device is free-threaded), and the first draw waits for them, so no shader is made
 * during play. XB_SHADER_PRECREATE=0 leaves each to its first draw, as before (from bytecode, not compiled). The line "shaders' objects made
 * before play" gives the start-up cost; a shader made at a draw after the first shown frame logs "made in play" */
static volatile LONG s_pre_next, s_pre_left, s_pre_made;
static HANDLE s_pre_event;
static LARGE_INTEGER s_pre_t0;
static unsigned s_in_play;

static DWORD WINAPI precreate_worker(LPVOID unused)
{
    (void)unused;
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
    for (;;) {
        LONG i = InterlockedIncrement(&s_pre_next) - 1;
        const XbShader *s;
        int compiled;
        if ((unsigned)i >= xb_shader_count) break;
        s = &xb_shader_table[i];
        if (!s->hlsl || !s->code_len) continue;
        if (InterlockedCompareExchange(&s_shader_state[i], 1, 0) != 0) continue;
        make_host(&s_shader[i], s, &compiled);
        InterlockedExchange(&s_shader_state[i], 2);
        InterlockedIncrement(&s_pre_made);
    }
    if (InterlockedDecrement(&s_pre_left) == 0) {
        LARGE_INTEGER t1, hz;
        QueryPerformanceCounter(&t1), QueryPerformanceFrequency(&hz);
        port_log("d3d host: %ld shaders' objects made before play from build-time bytecode in %.0f ms (%u rows)\n", (long)s_pre_made,
                 (double)(t1.QuadPart - s_pre_t0.QuadPart) * 1000.0 / (double)hz.QuadPart, xb_shader_count);
        SetEvent(s_pre_event);
    }
    return 0;
}

static void shaders_precreate_start(void)
{
    const char *e = getenv("XB_SHADER_PRECREATE");
    unsigned i, n, with_code = 0;
    SYSTEM_INFO si;
    if (s_shader) return;
    s_shader = (HostShader *)calloc(xb_shader_count ? xb_shader_count : 1, sizeof *s_shader);
    s_shader_state = (volatile LONG *)calloc(xb_shader_count ? xb_shader_count : 1, sizeof *s_shader_state);
    if (!s_shader || !s_shader_state) xb_stop("d3d_host", "no memory for the shader table's host objects", xb_shader_count);
    for (i = 0; i < xb_shader_count; i++) with_code += xb_shader_table[i].hlsl && xb_shader_table[i].code_len;
    if ((e && e[0] == '0') || !with_code) {
        port_log("d3d host: shaders made at their first draw (%s; %u of %u rows have build-time bytecode)\n", with_code ? "XB_SHADER_PRECREATE=0" : "no bytecode in this build",
                 with_code, xb_shader_count);
        return;
    }
    GetSystemInfo(&si);
    n = si.dwNumberOfProcessors > 2 ? si.dwNumberOfProcessors / 2 : 1;
    if (n > 8) n = 8;
    s_pre_left = (LONG)n;
    s_pre_event = CreateEventA(0, TRUE, FALSE, 0);
    QueryPerformanceCounter(&s_pre_t0);
    port_log("d3d host: making %u shaders' objects from build-time bytecode on %u threads before play\n", with_code, n);
    for (i = 0; i < n; i++) {
        HANDLE t = CreateThread(0, 0, precreate_worker, 0, 0, 0);
        if (t) CloseHandle(t);
        else if (InterlockedDecrement(&s_pre_left) == 0) SetEvent(s_pre_event);
    }
}

static HostShader *shader_for(const XbShader *s)
{
    size_t row = (size_t)(s - xb_shader_table);
    LARGE_INTEGER t0, t1, hz;
    int compiled;
    double ms;
    static double ms_all;   /* the time shaders made at a draw have taken: each one holds the frame it is first drawn in */
    if (row >= xb_shader_count) xb_stop("d3d_host", "a shader not in the converted table", s->addr);
    if (s_pre_event) {   /* non-blocking by default; set XB_SHADER_PRECREATE=wait to block frame 1 */
        static int waited;
        if (!waited && (waited = 1) && getenv("XB_SHADER_PRECREATE") && !strcmp(getenv("XB_SHADER_PRECREATE"), "wait")) {
            DWORD r; QueryPerformanceCounter(&t0);
            r = WaitForSingleObject(s_pre_event, 120000);
            QueryPerformanceCounter(&t1), QueryPerformanceFrequency(&hz);
            port_log("d3d host: the first draw (frame %u) waited %.0f ms for precreate%s\n", s_frames,
                     (double)(t1.QuadPart - t0.QuadPart) * 1000.0 / (double)hz.QuadPart, r == WAIT_OBJECT_0 ? "" : " (timed out)");
        }
    }
    if (s_shader_state[row] == 2) return &s_shader[row];
    if (InterlockedCompareExchange(&s_shader_state[row], 1, 0) != 0) {   /* a worker is making it now */
        while (s_shader_state[row] != 2) Sleep(0);
        return &s_shader[row];
    }
    port_log("d3d host: making shader %08x (%u bytes of HLSL, %u of bytecode)\n", s->addr, (unsigned)strlen(s->hlsl), s->code_len);   /* before, so one that never ends is named */
    QueryPerformanceCounter(&t0);
    make_host(&s_shader[row], s, &compiled);
    InterlockedExchange(&s_shader_state[row], 2);
    QueryPerformanceCounter(&t1), QueryPerformanceFrequency(&hz);
    ms = (double)(t1.QuadPart - t0.QuadPart) * 1000.0 / (double)hz.QuadPart;
    ms_all += ms;
    s_shader_n++;
    if (s_frames) s_in_play++;
    port_log("d3d host: shader %08x %s in %.0f ms at frame %u%s (%.0f ms in %u shaders made at a draw, %u in play)\n", s->addr,
             compiled ? "converted from the offline HLSL and compiled" : "made from build-time bytecode", ms, s_frames, s_frames ? ", made in play" : "", ms_all, s_shader_n, s_in_play);
    return &s_shader[row];
}

static const XbShader *shader_search(u32 addr)   /* the table is by address (tools/shader_convert.py c_table) */
{
    unsigned lo = 0, hi = xb_shader_count;
    while (lo < hi) {
        unsigned mid = (lo + hi) / 2;
        if (xb_shader_table[mid].addr == addr) {
            /* XB_SHADER_NO_PRED=1, for side-by-side runs: a shader that uses the predicate (tools/shader_convert.py, 2026-11-07) is
             * treated as it was before then, a row with no text, so its draws are skipped again */
            static int no_pred = -1;
            static XbShader blank[4];
            static unsigned next;
            if (no_pred < 0) no_pred = getenv("XB_SHADER_NO_PRED") != 0;
            if (xb_shader_table[mid].hlsl && ((no_pred && strstr(xb_shader_table[mid].hlsl, "bool p0")) || (!xb_cube_on() && strstr(xb_shader_table[mid].hlsl, "xb_cube")))) {   /* XB_CUBE=0 likewise for cube maps */
                XbShader *b = &blank[next++ & 3];
                *b = xb_shader_table[mid], b->hlsl = 0, b->why = strstr(xb_shader_table[mid].hlsl, "xb_cube") && !xb_cube_on() ? "a cube map (XB_CUBE=0)" : "predicates (XB_SHADER_NO_PRED)";
                return b;
            }
            return &xb_shader_table[mid];
        }
        if (xb_shader_table[mid].addr < addr) lo = mid + 1;
        else hi = mid;
    }
    return 0;
}

#include "xb_gpu_find.h"   /* XB_SHADER_FIND_KEPT: xb_shader_find */

/* XB_CONST_FAST (on by default; =0 every draw copies and uploads all 512 registers, as before): registers are copied only when they differ,
 * and a constant buffer is mapped and filled only when one of its registers changed since its last upload (s_const_dirty, cleared before the
 * copy so a register set during it is sent at the next draw). XB_CONST_CHECK=1 keeps the last upload and counts skipped uploads that would
 * have sent other bytes (logged once at the first) */
static volatile LONG s_const_dirty[2] = {1, 1};
static float s_const_sent[2][256 * 4];   /* XB_CONST_CHECK: the last upload */
static LONG64 s_const_skips, s_const_skips_bad;
#include "xb_gpu_ring.h"   /* XB_CONST_DIRTY's count of writes, XB_CB_RING: ring_room, ring_put, bind_cb */

#include "xb_gpu_sfcheck.h"   /* XB_SET_FILTER_CHECK: sf_check */

static int gpu_const_fast(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_CONST_FAST"); on = !(e && e[0] == '0'); }
    return on;
}

static int gpu_const_check(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_CONST_CHECK"); on = e && e[0] == '1'; }
    return on;
}

void xb_gpu_set_constants(int pixel, unsigned first, unsigned count, const float *v)
{
    float *d;
    if (first + count > 256) count = first < 256 ? 256 - first : 0;
    d = &s_const[pixel ? 1 : 0][first * 4];
    if (gpu_const_fast() && !memcmp(d, v, count * 16)) return;
    memcpy(d, v, count * 16);
    s_const_dirty[pixel ? 1 : 0] = 1;
    InterlockedIncrement(&s_const_epoch[pixel ? 1 : 0]);
}

long xb_gpu_const_epoch(int pixel) { return s_const_epoch[pixel ? 1 : 0]; }

const float *xb_gpu_constants(int pixel) { return s_const[pixel ? 1 : 0]; }

/* Draw nverts vertices of nattr float4 attributes each (the vertex shader's inputs, in its fetch order). prim is the platform's
 * primitive type: 4 triangle list, 6 triangle strip, 8 rectangle list (three vertices, the fourth derived by the geometry shader). */
/* The game's blend states as the host's, made once for each combination. The numbers are the rows of 824b0900 and what the game passes: render states 60 enable, 64 separate alpha,
 * 72/76/80 source, destination, operation, 84/88/92 the same for alpha; blend 0 zero, 1 one, 4 source colour, 5 its inverse, 6 source alpha, 7 its inverse, 8 destination
 * colour, 9 its inverse, 10 destination alpha, 11 its inverse, 12 the constant colour (render state 68, the blend factor), 13 its inverse, 14 the
 * constant's alpha, 15 its inverse. Direct3D 11 has one factor colour for both: blend_factor gives it (a, a, a, a) when the colour factors take
 * the constant's alpha. Too Human: 14, first on A at Start Campaign (MAGNUS mn12a, vertical blank 1306) */
static D3D11_BLEND host_blend(u32 v)
{
    switch (v) {
    case 12: case 14: return D3D11_BLEND_BLEND_FACTOR;
    case 13: case 15: return D3D11_BLEND_INV_BLEND_FACTOR;
    case 0: return D3D11_BLEND_ZERO;
    case 1: return D3D11_BLEND_ONE;
    case 4: return D3D11_BLEND_SRC_COLOR;
    case 5: return D3D11_BLEND_INV_SRC_COLOR;
    case 6: return D3D11_BLEND_SRC_ALPHA;
    case 7: return D3D11_BLEND_INV_SRC_ALPHA;
    case 8: return D3D11_BLEND_DEST_COLOR;
    case 9: return D3D11_BLEND_INV_DEST_COLOR;
    case 10: return D3D11_BLEND_DEST_ALPHA;
    case 11: return D3D11_BLEND_INV_DEST_ALPHA;
    case 16: return D3D11_BLEND_SRC_ALPHA_SAT;
    }
    xb_stop("d3d_state", "a blend factor the host has no case for", v);
    return D3D11_BLEND_ONE;
}
static D3D11_BLEND_OP host_blend_op(u32 op)
{
    switch (op) {
    case 0: return D3D11_BLEND_OP_ADD;
    case 1: return D3D11_BLEND_OP_SUBTRACT;
    case 4: return D3D11_BLEND_OP_REV_SUBTRACT;
    }
    xb_stop("d3d_state", "a blend operation the host has no case for", op);
    return D3D11_BLEND_OP_ADD;
}

/* XB_DEPTH=1: the blend state of a draw with no pixel shader, every colour write masked. Direct3D 11 leaves a target's colour undefined
 * under a draw with no pixel shader. With these drawn unmasked, 3 of 31 depth-on title frames on MAGNUS had a white rectangle at the bottom
 * left; masked (and skipped when z is off), none of 31 (2026-11-07) */
static ID3D11BlendState *no_colour_blend(void)
{
    static ID3D11BlendState *b;
    if (!b) {
        D3D11_BLEND_DESC d;
        memset(&d, 0, sizeof d);
        d.RenderTarget[0].SrcBlend = d.RenderTarget[0].SrcBlendAlpha = D3D11_BLEND_ONE;
        d.RenderTarget[0].DestBlend = d.RenderTarget[0].DestBlendAlpha = D3D11_BLEND_ZERO;
        d.RenderTarget[0].BlendOp = d.RenderTarget[0].BlendOpAlpha = D3D11_BLEND_OP_ADD;
        d.RenderTarget[0].RenderTargetWriteMask = 0;
        ID3D11Device_CreateBlendState(s_dev, &d, &b);
    }
    return b;
}

/* XB_DEPTH=1: the game's depth states as a host depth-stencil state, one per key. Render state 40 is z enable, 44 the comparison in the hardware's
 * order (never, less, equal, less-equal, greater, not equal, greater-equal, always; the Direct3D 11 order plus one) and 48 z write: the library's
 * rows give them the defaults 1, 3 (less-equal) and 1, and their setters are the three before cull mode (52, 56) and blend enable (60). Off:
 * depth stays off for every draw, as before */
/* The draw's depth-control word, the device's (XB_DEV_DEPTHCONTROL) at its entry or as its command buffer recorded it: the game's inline code writes
 * z enable, write and comparison there with no state call (its depth-only pre-pass turns z and write on for draws whose render states say z off;
 * read from the states alone, the 311 pre-pass draws of the menu's frame were left and its colour draws had no depth test, 2026-11-13).
 * On by default again since 2026-11-14; XB_DEPTH_WORD=0 turns it off and reads render states 40, 44 and 48 instead. It was off from 2026-11-13
 * (go-live of x360-th-menu-gfx), when with the word (and the words below) on the title's hall drew as corrupted, skewed planes at title frame 600
 * (.work\menu-gfx sheets golive_title600b.png, golive_menu.png). With the upside-down depth range's z = w - z (XB_ZFLIP_VS) and the fog pass no
 * longer given a white colour copy as its depth (XB_ZVIEW_COLOUR), the words-on title and menu draw right on MAGNUS (2026-11-14,
 * .work_pic\zv\sheet_zv.png: title 250/320/600 and menu 481 drawn, the tree, hall and Norn, no green squares, and 6 of 6 title runs at vblank 280
 * with no pale-blue frame). The word is kept and recorded in frame captures (xb_gpu_depth_word, s_dc) whatever the switch says */
static __declspec(thread) u32 s_dc;   /* each thread's: set and read by the thread that draws (xb_d3d.c draw_entry_state) */
static __declspec(thread) int s_dc_known;
void xb_gpu_depth_word(u32 word) { s_dc = word, s_dc_known = 1; }

/* The draw's colour mask, colour control and mode control words, taken the same way (xb_game.h XB_DEV_COLORMASK): the game clears target 0's
 * colour mask for its depth-only pass, turns alpha test on per material and sets the cull mode per material inline. They stand in for render
 * states 212..224 (the masks, now applied without XB_EDRAM too), 96 and 104 (alpha test) and 56 (cull; XB_CULL_WORD=0 reads state 56, on since 2026-12-09). On by default again since 2026-11-14, on the
 * same evidence as the depth word above (off 2026-11-13 to 2026-11-14 for the title corruption): XB_DEV_WORDS=0 turns them off and reads the states. The words are still kept and recorded in frame captures (colour_mask_word, colour_control_word, mode_control_word). The menu's
 * 57 gold-ring draws (fc0dd8c1/f9c3df8d) have mask ffff, alpha test off and no culling in the words too: the words don't make its cyan hexagons */
static __declspec(thread) u32 s_dw[3];
static __declspec(thread) int s_dw_known;
void xb_gpu_dev_words(u32 colour_mask, u32 colour_control, u32 mode_control) { s_dw[0] = colour_mask, s_dw[1] = colour_control, s_dw[2] = mode_control, s_dw_known = 1; }

static int dev_words_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_DEV_WORDS"); on = !(e && e[0] == '0'); }   /* on unless "0" (2026-11-14) */
    return on && s_dw_known;
}

static int depth_word_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_DEPTH_WORD"); on = !(e && e[0] == '0'); }   /* on unless "0" (2026-11-14) */
    return on && s_dc_known;
}

/* The depth the console stores for a viewport whose range is upside down (Too Human's 1..0): 1 - z/w. The host refuses that viewport and gets 0..1
 * (xb_gpu.c bind_targets), where it stores z/w: near 0, far 1, the console's order reversed, while the word's comparison (greater-equal), the clear
 * (0, the console's far) and an exported depth are the console's. So with the word on the depth buffer kept the farthest surface: the menu's pre-pass
 * (records 32-342, 2026-11-13 ring2) left the farthest layer, every nearer colour draw failed greater-equal against it (the stone dish 447 changed
 * no pixel of the top corners), and only what was farthest showed: the title's flat sky-lit quads (fdaa05a7/f40146ca, white) as squares.
 * On: the converted vertex shader writes z = w - z for such a viewport (xb_vte.w, shader_convert.py), so the host stores the console's value and the
 * comparison, clear and exported depth stay as the console has them. Only with the depth word on: without it the comparison is mirrored instead
 * (depth_for_draw). XB_ZFLIP_VS=0 turns it off */
static int zflip_vs_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_ZFLIP_VS"); on = !(e && e[0] == '0'); }
    return on && depth_word_on() && s_vp.zmin > s_vp.zmax;
}

static int s_zwrite;   /* the draw depth_for_draw last chose for writes depth (XbHostTex zstamp, zconv) */
static ID3D11DepthStencilState *depth_for_draw(void)
{
    /* The depth test (render states 40 ZENABLE, 44 ZFUNC, 48 ZWRITEENABLE) and the stencil test (108 STENCILENABLE, 112 TWOSIDEDSTENCILMODE,
     * 116..128 the front faces' fail, z-fail and pass operations and comparison, 136 STENCILMASK, 140 STENCILWRITEMASK, 144..156 the same four for
     * the back faces; 132 the reference, set with the state at the draw). The hardware's operations (keep 0, zero 1, replace 2, increment and clamp
     * 3, decrement and clamp 4, invert 5, increment 6, decrement 7) and comparisons (never 0 .. always 7) are the host's, one lower. Before
     * 2026-11-13 the kit had no stencil: the menu's 311 draws a frame with no pixel shader and z off (stencil writes) were left as changing nothing.
     * The front-face states go to the host's front faces, which raster_for_draw sets from the same cull mode the hardware reads */
    static struct { unsigned long long key; ID3D11DepthStencilState *st; } cache[256];
    static unsigned used;
    static const char *const name[8] = {"never", "less", "equal", "less-equal", "greater", "not equal", "greater-equal", "always"};
    static const unsigned char mirror[8] = {0, 4, 2, 6, 1, 5, 3, 7};
    static int flip = -1;
    unsigned long long key = 0;
    unsigned func = 0, z, st, i, front = 0, back = 0;
    s_zwrite = 0;
    if (!xb_depth_on()) return s_depth_off;
    z = depth_word_on() ? (s_dc >> 1 & 1u) : xb_rs(40) != 0;
    st = depth_word_on() ? (s_dc & 1u) : xb_rs(108) != 0;
    if (!z && !st) return s_depth_off;
    if (z) {
        if (!depth_word_on() && xb_rs(44) > 7) xb_stop("d3d_state", "a z comparison past the hardware's eight", xb_rs(44));
        /* A viewport with its depth range upside down (Too Human sets 1..0 and clears depth to 0): the comparison mirrored (less-equal tests as
         * greater-equal). Unmirrored, every depth-tested draw of the title (z on, write off, less-equal; nothing in the frame writes depth) failed
         * against the clear's 0 and frames went dark where they drew; mirrored, the same moments match XB_DEPTH=0 (MAGNUS, 2026-11-07). How the
         * console passes them is not traced: the library's setter (8274c938) puts the value in its depth-control word unchanged. XB_DEPTH_FLIP=0
         * keeps the comparison as the state says, for a check */
        if (flip < 0) { const char *e = getenv("XB_DEPTH_FLIP"); flip = !(e && e[0] == '0'); }
        func = depth_word_on() ? (s_dc >> 4 & 7u) : xb_rs(44);
        /* The word holds the comparison the console tests with: the game writes greater-equal (6) there for its 1..0 range itself, so it is not
         * mirrored (mirroring render state 44 stood in for the word: the title's draws said less-equal there and greater-equal in the word) */
        if (flip && s_vp.zmin > s_vp.zmax && !depth_word_on()) {
            static int said;
            if (!said++) port_log("d3d viewport depth range %g..%g, upside down: z comparisons mirrored (%u tests as %u)\n", (double)s_vp.zmin, (double)s_vp.zmax, func, mirror[func]);
            func = mirror[func];
        }
        s_zwrite = (depth_word_on() ? (s_dc & 4u) : xb_rs(48)) != 0;
        key = 1ull | (unsigned long long)func << 1 | ((depth_word_on() ? (s_dc & 4u) : xb_rs(48)) ? 16ull : 0ull);
    }
    if (st) {
        /* Each is a 3-bit field of RB_DEPTHCONTROL, and the library's setters insert the value's low 3 bits (Full Auto's 82137ec8, rlwimi into bits 23..25):
         * a value past 7 is what its low bits say there (Full Auto sets the back faces' fail to 0xc, 4 on the console). Logged once */
        static int said;
        u32 o = xb_rs(116) | xb_rs(120) | xb_rs(124) | xb_rs(128) | xb_rs(144) | xb_rs(148) | xb_rs(152) | xb_rs(156);
        if (o > 7 && !said++) port_log("d3d stencil operation or comparison past 7 (states 116..156: %x %x %x %x | %x %x %x %x): its low 3 bits taken, as RB_DEPTHCONTROL holds it\n",
                                       xb_rs(116), xb_rs(120), xb_rs(124), xb_rs(128), xb_rs(144), xb_rs(148), xb_rs(152), xb_rs(156));
        front = (xb_rs(116) & 7u) | (xb_rs(120) & 7u) << 3 | (xb_rs(124) & 7u) << 6 | (xb_rs(128) & 7u) << 9;
        back = xb_rs(112) ? ((xb_rs(144) & 7u) | (xb_rs(148) & 7u) << 3 | (xb_rs(152) & 7u) << 6 | (xb_rs(156) & 7u) << 9) : front;
        key |= 32ull | (unsigned long long)(xb_rs(136) & 255u) << 6 | (unsigned long long)(xb_rs(140) & 255u) << 14
             | (unsigned long long)front << 22 | (unsigned long long)back << 34;
    }
    for (i = 0; i < used; i++)
        if (cache[i].key == key) return cache[i].st;
    {
        D3D11_DEPTH_STENCIL_DESC ds;
        ID3D11DepthStencilState *made = 0;
        memset(&ds, 0, sizeof ds);
        ds.DepthEnable = z ? TRUE : FALSE;
        ds.DepthWriteMask = (key & 16ull) ? D3D11_DEPTH_WRITE_MASK_ALL : D3D11_DEPTH_WRITE_MASK_ZERO;
        ds.DepthFunc = z ? (D3D11_COMPARISON_FUNC)(func + 1) : D3D11_COMPARISON_ALWAYS;
        if (st) {
            ds.StencilEnable = TRUE;
            ds.StencilReadMask = (UINT8)(key >> 6);
            ds.StencilWriteMask = (UINT8)(key >> 14);
            ds.FrontFace.StencilFailOp = (D3D11_STENCIL_OP)((front & 7u) + 1);
            ds.FrontFace.StencilDepthFailOp = (D3D11_STENCIL_OP)((front >> 3 & 7u) + 1);
            ds.FrontFace.StencilPassOp = (D3D11_STENCIL_OP)((front >> 6 & 7u) + 1);
            ds.FrontFace.StencilFunc = (D3D11_COMPARISON_FUNC)((front >> 9 & 7u) + 1);
            ds.BackFace.StencilFailOp = (D3D11_STENCIL_OP)((back & 7u) + 1);
            ds.BackFace.StencilDepthFailOp = (D3D11_STENCIL_OP)((back >> 3 & 7u) + 1);
            ds.BackFace.StencilPassOp = (D3D11_STENCIL_OP)((back >> 6 & 7u) + 1);
            ds.BackFace.StencilFunc = (D3D11_COMPARISON_FUNC)((back >> 9 & 7u) + 1);
        }
        ID3D11Device_CreateDepthStencilState(s_dev, &ds, &made);
        if (used < sizeof cache / sizeof cache[0]) cache[used].key = key, cache[used].st = made, used++;
        if (st)
            port_log("d3d depth state: test %s, write %s; stencil front fail %u z-fail %u pass %u %s, back fail %u z-fail %u pass %u %s, masks %02x/%02x\n",
                     z ? name[func] : "off", (key & 16ull) ? "on" : "off", front & 7u, front >> 3 & 7u, front >> 6 & 7u, name[front >> 9 & 7u],
                     back & 7u, back >> 3 & 7u, back >> 6 & 7u, name[back >> 9 & 7u], (unsigned)(key >> 6 & 255u), (unsigned)(key >> 14 & 255u));
        else
            port_log("d3d depth state: test %s, write %s\n", name[func], (key & 16ull) ? "on" : "off");
        return made;
    }
}

#include "xb_gpu_raster.h"

/* XB_EDRAM=1: the colour write masks too, render states 212, 216, 220 and 224 (D3DRS_COLORWRITEENABLE..3: red 1, green 2, blue 4, alpha 8, the
 * host's order), each target its own. Off, every channel of every target is written, as before */
/* A blend factor for the alpha channel: Direct3D 11 refuses the colour factors there (CreateBlendState fails and the draw went unblended), the
 * console reads them as their alpha (src colour 4/5 -> src alpha 6/7, dest colour 8/9 -> dest alpha 10/11). Too Human's light function
 * (fb4b1c78, 8 over 0: the target times the light) replaced the whole title scene with the light once the depth resolve fed it (2026-12-08);
 * before, it was killed by its alpha test on an empty depth slot. XB_BLEND_ALPHA_DEST=0 leaves 8/9 as they were */
static u32 alpha_factor(u32 v)
{
    static int dst = -1;
    if (dst < 0) { const char *e = getenv("XB_BLEND_ALPHA_DEST"); dst = !(e && e[0] == '0'); }
    if (v == 16) return 1;
    return v == 4 || v == 5 || (dst && (v == 8 || v == 9)) ? v + 2 : v;
}

static ID3D11BlendState *blend_for_draw(void)
{
    static struct { u32 key[7]; ID3D11BlendState *st; } cache[96];
    static unsigned n;
    u32 key[7] = {0, 0, 0, 0, 0, 0, 0}, m = 0xffff, on = xb_rs(60);
    unsigned i;
    D3D11_BLEND_DESC bl;
    if (dev_words_on()) m = s_dw[0] & 0xffffu;
    else m = (xb_rs(212) & 15) | (xb_rs(216) & 15) << 4 | (xb_rs(220) & 15) << 8 | (xb_rs(224) & 15) << 12;
    if (!on && m == 0xffff) return s_blend;
    if (on) {
        key[0] = xb_rs(72); key[1] = xb_rs(76); key[2] = xb_rs(80);
        key[3] = xb_rs(64) ? xb_rs(84) : key[0];
        key[4] = xb_rs(64) ? xb_rs(88) : key[1];
        key[5] = xb_rs(64) ? xb_rs(92) : key[2];
    }
    key[6] = m | on << 16;
    for (i = 0; i < n; i++)
        if (!memcmp(cache[i].key, key, sizeof key)) return cache[i].st;
    if (n == 96) xb_stop("d3d_state", "more than 96 blend states", n);
    if (!on) {   /* no blending, some channels masked */
        memset(&bl, 0, sizeof bl);
        bl.IndependentBlendEnable = TRUE;
        for (i = 0; i < 4; i++) {
            bl.RenderTarget[i].SrcBlend = bl.RenderTarget[i].SrcBlendAlpha = D3D11_BLEND_ONE;
            bl.RenderTarget[i].DestBlend = bl.RenderTarget[i].DestBlendAlpha = D3D11_BLEND_ZERO;
            bl.RenderTarget[i].BlendOp = bl.RenderTarget[i].BlendOpAlpha = D3D11_BLEND_OP_ADD;
            bl.RenderTarget[i].RenderTargetWriteMask = (UINT8)((m >> (4 * i)) & 15);
        }
        memcpy(cache[n].key, key, sizeof key);
        ID3D11Device_CreateBlendState(s_dev, &bl, &cache[n].st);
        return cache[n++].st;
    }
    if ((key[0] == 12 || key[0] == 13 || key[1] == 12 || key[1] == 13) && (key[0] == 14 || key[0] == 15 || key[1] == 14 || key[1] == 15))
        xb_stop("d3d_state", "a blend state with both the constant colour and the constant alpha", key[0] << 8 | key[1]);
    memset(&bl, 0, sizeof bl);
    bl.RenderTarget[0].BlendEnable = TRUE;
    bl.RenderTarget[0].SrcBlend = host_blend(key[0]);
    bl.RenderTarget[0].DestBlend = host_blend(key[1]);
    bl.RenderTarget[0].BlendOp = host_blend_op(key[2]);
    bl.RenderTarget[0].SrcBlendAlpha = host_blend(alpha_factor(key[3]));
    bl.RenderTarget[0].DestBlendAlpha = host_blend(alpha_factor(key[4]));
    bl.RenderTarget[0].BlendOpAlpha = host_blend_op(key[5]);
    bl.RenderTarget[0].RenderTargetWriteMask = (UINT8)(m & 15);
    if (m != 0xffff) {   /* each target has its own write mask */
        bl.IndependentBlendEnable = TRUE;
        for (i = 1; i < 4; i++) bl.RenderTarget[i] = bl.RenderTarget[0], bl.RenderTarget[i].RenderTargetWriteMask = (UINT8)((m >> (4 * i)) & 15);
    }
    memcpy(cache[n].key, key, sizeof key);
    if (FAILED(ID3D11Device_CreateBlendState(s_dev, &bl, &cache[n].st))) {   /* a null state draws unblended: say so */
        static int said;
        cache[n].st = 0;
        if (said++ < 4) port_log("d3d blend state %u/%u (alpha %u/%u) refused by the host: drawn unblended\n", key[0], key[1], key[3], key[4]);
    }
    return cache[n++].st;
}

/* The factor colour for blend factors 12-15: render state 68 (D3DCOLOR, ARGB), as it is for the constant colour, (a, a, a, a) when the colour
 * factors take the constant's alpha. The alpha channel reads the fourth either way */
static void blend_factor(float bf[4])
{
    u32 c = xb_rs(68), k0 = xb_rs(72), k1 = xb_rs(76);
    float a = (float)(c >> 24) / 255.0f;
    int alpha = k0 == 14 || k0 == 15 || k1 == 14 || k1 == 15;
    bf[0] = alpha ? a : (float)(c >> 16 & 255u) / 255.0f;
    bf[1] = alpha ? a : (float)(c >> 8 & 255u) / 255.0f;
    bf[2] = alpha ? a : (float)(c & 255u) / 255.0f;
    bf[3] = a;
}

#include "xb_gpu_sampling.h"
#include "xb_gpu_readback.h"
/* nverts vertices drawn: nrows rows in vdata, each drawn once in order (idx 0), or drawn by nverts 32-bit indices idx into them (XB_VTX_UNIQUE; the
 * index buffer kept at ikeep as the vertex buffer at keep). A strip's cut index (all ones) is never one of them: rows are under 2^24 */
#include "xb_gpu_geometry.h"
#include "xb_gpu_bind.h"   /* draw_bind, draw_issue: a draw's constants, states and call, the play path or the old */
static void draw_colour_written(const XbShader *psd)
{
    if (psd && xb_edram_on())   /* XB_EDRAM: each target whose write mask lets a channel through is now the newest writer of its tiles */
        for (unsigned i = 0; i < 4; i++)
            if (s_target[i] && (xb_rs(212 + 4 * i) & 15)) xb_edram_written(s_target[i]);
}
#include "xb_gpu_memexport.h"
#include "xb_gpu_patch.h"
#include "xb_gpu_ab.h"     /* XB_DRAW_AB: a draw made both ways and its pictures compared */

static void gpu_draw(unsigned prim, unsigned nverts, unsigned nattr, const float *vdata, void **keep, unsigned nrows, const u32 *idx, void **ikeep)
{
    const XbShader *vsd = xb_shader_find(s_vs_addr), *psd = xb_shader_find(s_ps_addr);
    HostShader *vs, *ps;
    GeometrySpan vb = {0}, ib = {0};
    unsigned i, stride = nattr * 16;
    int sf;
    gpu_init();
    {   /* XB_SKIP_PS=hex[,hex...] (bring-up): draws with those pixel shaders are left out on frames whose (frame / 20) is odd, so dumps show them with and without */
        static u32 skip[4], n_skip = ~0u;
        unsigned q;
        if (n_skip == ~0u) {
            const char *e = getenv("XB_SKIP_PS");
            char *end;
            for (n_skip = 0; e && *e && n_skip < 4; e = *end ? end + 1 : end) skip[n_skip++] = (u32)strtoul(e, &end, 16);
        }
        for (q = 0; q < n_skip; q++)
            if (s_ps_addr == skip[q] && ((xb_frame_number() / 20u) & 1u)) return;
    }
    if (!vsd) xb_stop("d3d_draw", "the bound vertex shader is not one of the converted containers", s_vs_addr);
    if (!vsd->memexport && !s_ps_addr && !xb_depth_on()) {   /* no pixel shader: a depth-only pass (first at frame 635). Depth off (no XB_DEPTH) it changes nothing */
        static unsigned n;
        if (!n++ || n % 1000 == 0) port_log("d3d draw with no pixel shader (%u so far): a depth-only pass, which changes nothing while the host keeps depth off\n", n);
        s_draws++, s_draws_nothing++;
        xb_fcap_draw(prim, nverts, nattr, "no pixel shader and host depth off: changes nothing");
        return;
    }
    if (!vsd->memexport && !s_ps_addr && depth_for_draw() == s_depth_off) {   /* XB_DEPTH=1, no pixel shader and z off: nothing it could change */
        static unsigned n;
        if (!n++ || n % 1000 == 0) port_log("d3d draw with no pixel shader and z off (%u so far): skipped, it changes nothing\n", n);
        s_draws++, s_draws_nothing++;
        xb_fcap_draw(prim, nverts, nattr, "no pixel shader and z off: changes nothing");
        return;
    }
    if (!s_ps_addr) {   /* XB_DEPTH=1: drawn with no pixel shader, depth only, colour writes masked (no_colour_blend) */
        static unsigned n;
        if (!n++ || n % 1000 == 0) port_log("d3d draw with no pixel shader (%u so far): drawn as a depth-only pass\n", n);
        psd = 0;
    } else if (!psd) xb_stop("d3d_draw", "the bound pixel shader is not one of the converted containers", s_ps_addr);
    if (!vsd->hlsl) xb_stop("d3d_draw", "the vertex shader has an opcode the converter cannot do (shaders.json names it)", s_vs_addr);
    if (psd && !psd->hlsl) xb_stop("d3d_draw", "the pixel shader has an opcode the converter cannot do (shaders.json names it)", s_ps_addr);
    if (vsd->n_inputs != nattr) xb_stop("d3d_draw", "the declaration has a different number of elements than the shader fetches", nattr);
    if (prim == 8 && !vsd->gs_rect) xb_stop("d3d_draw", "no rectangle-list geometry shader for this vertex shader", s_vs_addr);
#ifdef XB_MOVIE_PS
    if (psd && psd->addr == XB_MOVIE_PS) xb_flow_movie_picture();
    if (psd && psd->addr == XB_MOVIE_PS && getenv("XB_MOVIES") && getenv("XB_MOVIES")[0] == '0') {   /* xb_game.h: XB_MOVIES=0 draws it black */
        static const float black[4] = {0, 0, 0, 1};
        static int said;
        if (!said++) port_log("d3d movie frame (pixel shader %08x) drawn black, as XB_MOVIES=0 asks\n", psd->addr);
        bind_targets();
        xb_gpu_clear(0x10, black, 0, 0);
        xb_fcap_draw(prim, nverts, nattr, "movie frame drawn black (XB_MOVIES=0)");
        s_draws++;
        return;
    }
#endif
    vs = shader_for(vsd);
    ps = psd ? shader_for(psd) : 0;
    if (nattr) {
        vb = draw_vertex_geometry(vs, nattr, nrows, vdata, keep);
        if (!vb.buffer) { s_draws++; xb_fcap_draw(prim, nverts, nattr, "no host vertex buffer"); return; }
    }
    if (idx) {
        ib = geometry_upload(&s_index_ring, idx, 4u * nverts, ikeep);
        if (!ib.buffer) {
            geometry_done(vb);
            s_draws++; xb_fcap_draw(prim, nverts, nattr, "no host index buffer"); return;
        }
    }
    sf = draw_bind(0, vs, ps, psd, vb, stride, prim);   /* constants and states (xb_gpu_bind.h) */
    if (zlog_frame()) {
        XbHostTex *dz = depth_tex();
        port_log("zdraw %u: vs %08x ps %08x prim %u verts %u, z %u func %u write %u, cull %x, blend %u, vp %g,%g %gx%g z %g..%g, target %ux%u, depth %ux%u%s\n",
                 xb_frame_number(), s_vs_addr, s_ps_addr, prim, nverts, xb_rs(40), xb_rs(44), xb_rs(48), xb_rs(56), xb_rs(60), (double)s_vp.x, (double)s_vp.y,
                 (double)s_vp.w, (double)s_vp.h, (double)s_vp.zmin, (double)s_vp.zmax, s_target[0] ? s_target[0]->w : 0, s_target[0] ? s_target[0]->h : 0,
                 dz ? dz->w : 0, dz ? dz->h : 0, xb_depth_on() ? ", depth on" : "");
    }
    {   /* XB_DIAG_VS=hex: the render states 40..108 and every other one not 0, and sampler 0's states 0..44 of the first draws of that vertex shader from frame 150 (bring-up) */
        static u32 diag = ~0u;
        static unsigned said[4];
        static u32 ps_of[4];
        unsigned q;
        if (diag == ~0u) {
            const char *e = getenv("XB_DIAG_VS");
            diag = e ? (u32)strtoul(e, 0, 16) : 0;
        }
        {   /* XB_DIAG_TEX=WxH: the first 16 shader pairs that draw with a texture 0 of that size from frame 150, once each */
            static unsigned tw = ~0u, th, n_pair;
            static u32 pair[16][2];
            unsigned z;
            if (tw == ~0u) {
                const char *e = getenv("XB_DIAG_TEX");
                tw = e ? (unsigned)atoi(e) : 0, th = e && strchr(e, 'x') ? (unsigned)atoi(strchr(e, 'x') + 1) : 0;
            }
            if (tw && n_pair < 16 && s_tex[0] && s_tex[0]->w == tw && s_tex[0]->h == th && xb_frame_number() >= 150) {
                for (z = 0; z < n_pair && !(pair[z][0] == s_vs_addr && pair[z][1] == s_ps_addr); z++) {}
                if (z == n_pair) {
                    pair[n_pair][0] = s_vs_addr, pair[n_pair++][1] = s_ps_addr;
                    port_log("diag texture %ux%u drawn at frame %u by vs %08x ps %08x, prim %u verts %u; blend %u %u %u, alpha test %u ref %u func %u, z %u %u write %u\n", tw, th,
                             xb_frame_number(), s_vs_addr, s_ps_addr, prim, nverts, xb_rs(60), xb_rs(72), xb_rs(76), xb_rs(96), xb_rs(100), xb_rs(104), xb_rs(40), xb_rs(44), xb_rs(48));
                }
            }
        }
        for (q = 0; q < 4 && ps_of[q] && ps_of[q] != s_ps_addr; q++) {}   /* the first 3 draws of each of 4 pixel shaders */
        if (diag && s_vs_addr == diag && xb_frame_number() >= 150 && q < 4 && said[q] < 3) {
            char rs[1700], ss[300];
            int at = 0, as = 0;
            ps_of[q] = s_ps_addr, said[q]++;
            for (i = 0; i < XB_RS_COUNT * 4u; i += 4)
                if (xb_rs(i) || (i >= 40 && i <= 108)) at += sprintf_s(rs + at, sizeof rs - at, " %u:%x", i, xb_rs(i));
            for (i = 0; i <= 44; i += 4) as += sprintf_s(ss + as, sizeof ss - as, " %u:%x", i, xb_ss(0, i));
            port_log("diag draw %u: vs %08x ps %08x prim %u verts %u, texture 0 %ux%u | render states%s | sampler 0%s\n", xb_frame_number(), s_vs_addr, s_ps_addr, prim, nverts,
                     s_tex[0] ? s_tex[0]->w : 0, s_tex[0] ? s_tex[0]->h : 0, rs, ss);
        }
    }
    ps_inputs_diag();
    region_before();
    if (s_resize_check > 0) {   /* XB_RESIZE_AT: what the device really holds at the draw, against what the kit bound */
        D3D11_VIEWPORT a[4];
        UINT n = 4;
        D3D11_RECT sc[4];
        UINT nsc = 4;
        ID3D11RenderTargetView *r = 0;
        ID3D11Resource *res = 0;
        D3D11_TEXTURE2D_DESC td;
        memset(a, 0, sizeof a), memset(&td, 0, sizeof td), memset(sc, 0, sizeof sc);
        ID3D11DeviceContext_RSGetViewports(s_ctx, &n, a);
        ID3D11DeviceContext_RSGetScissorRects(s_ctx, &nsc, sc);
        ID3D11DeviceContext_OMGetRenderTargets(s_ctx, 1, &r, 0);
        if (r) {
            ID3D11RenderTargetView_GetResource(r, &res);
            if (res) ID3D11Texture2D_GetDesc((ID3D11Texture2D *)res, &td), ID3D11Resource_Release(res);
            ID3D11RenderTargetView_Release(r);
        }
        s_resize_check--;
        port_log("resize check: frame %u vs %08x ps %08x prim %u verts %u stride %u: device viewports %u, first %g %g %gx%g; device target %ux%u; kit viewport %g %g %gx%g scale %g, kit target %ux%u; scissor %ld %ld %ld %ld; game size %ux%u; render state 304 %x\n",
                 s_frames, s_vs_addr, s_ps_addr, prim, nverts, stride, n, (double)a[0].TopLeftX, (double)a[0].TopLeftY, (double)a[0].Width, (double)a[0].Height, td.Width, td.Height,
                 (double)s_vp.x, (double)s_vp.y, (double)s_vp.w, (double)s_vp.h, (double)s_scale, s_target[0] ? s_target[0]->w : 0, s_target[0] ? s_target[0]->h : 0,
                 (long)sc[0].left, (long)sc[0].top, (long)sc[0].right, (long)sc[0].bottom, s_game_w, s_game_h, xb_rs(304));
    }
    if (idx && g_fcap_on) {   /* XB_FCAP_DRAWS: each entry's row, as a draw of rows in order records them */
        float *e = (float *)malloc((size_t)nverts * stride + 16);
        if (e)
            for (i = 0; i < nverts; i++) memcpy(e + (size_t)i * nattr * 4u, vdata + (size_t)idx[i] * nattr * 4u, stride);
        fcap_draw_data(e ? nverts : 0, nattr, e ? e : vdata);
        free(e);
    } else
        fcap_draw_data(nverts, nattr, vdata);   /* XB_FCAP_DRAWS: before its record takes the number */
    xb_fcap_draw(prim, nverts, nattr, 0);
    if (vsd->memexport) memexport_draw(sf, ib, nverts, idx, nrows);
    else if (ab_pick()) ab_issue(sf, vs, ps, psd, vb, stride, prim, ib, nverts);   /* XB_DRAW_AB: drawn both ways and compared (xb_gpu_ab.h) */
    else draw_issue(sf, 0, ib, nverts);
    fcap_draw_after();
    region_after(prim, nverts);
    geometry_done(vb);
    geometry_done(ib);
    if (s_ps_diag_out) s_ps_diag_out = 0, ps_output_diag();
    draw_colour_written(psd);
    s_draws++;
}

void xb_gpu_draw_kept(unsigned prim, unsigned nverts, unsigned nattr, const float *vdata, void **keep) { gpu_draw(prim, nverts, nattr, vdata, keep, nverts, 0, 0); }
void xb_gpu_draw_indexed(unsigned prim, unsigned nrows, unsigned nattr, const float *vdata, unsigned nidx, const u32 *idx, void **keep, void **ikeep)
{
    gpu_draw(prim, nidx, nattr, vdata, keep, nrows, idx, ikeep);
}
void xb_gpu_draw(unsigned prim, unsigned nverts, unsigned nattr, const float *vdata) { xb_gpu_draw_kept(prim, nverts, nattr, vdata, 0); }
void xb_gpu_buffer_free(void *vb) { if (vb) ID3D11Buffer_Release((ID3D11Buffer *)vb); }

/* The draw the bound shaders and states would make changes nothing: no pixel shader, and z off or the host's depth off (the two cases xb_gpu_draw_kept
 * leaves too, after its caller has read, hashed and converted the vertices). Counted as a draw. Too Human's menu: about 300 of a frame's 870 */
int xb_gpu_draw_nothing(void)
{
    const XbShader *vs;
    if (s_ps_addr || !xb_draw_fast()) return 0;
    vs = xb_shader_find(s_vs_addr);
    if (vs && vs->memexport) return 0;
    if (xb_depth_on() && depth_for_draw() != s_depth_off) return 0;
    s_draws++, s_draws_nothing++;
    xb_fcap_skip("no pixel shader, z off: changes nothing (left before its vertices are read)", s_vs_addr, s_ps_addr);
    return 1;
}

#include "xb_gpu_resolve.h"

/* Show the game's frame: the first bound target, letterboxed in the output, never stretched. */
void xb_gpu_present(XbHostTex *src)
{
    D3D11_VIEWPORT vp;
    float clear[4] = {0, 0, 0, 1};
    float ar = (float)s_game_w / (float)s_game_h, w, h;
    ID3D11ShaderResourceView *srv;
    gpu_init();
    xb_gpu_filter_reset();   /* XB_SET_FILTER: showing the frame (and the base's window) binds states of its own */
    window_prepare_frame();
    xb_flow_frame();
    fcap_present(src);
    if (!src || !src->srv) return;
    w = (float)g_gfx.frame_w;
    h = w / ar;
    if (h > (float)g_gfx.frame_h) {
        h = (float)g_gfx.frame_h;
        w = h * ar;
    }
    vp.TopLeftX = ((float)g_gfx.frame_w - w) * 0.5f;
    vp.TopLeftY = ((float)g_gfx.frame_h - h) * 0.5f;
    vp.Width = w;
    vp.Height = h;
    vp.MinDepth = 0;
    vp.MaxDepth = 1;
    if (s_resize_trace > 0) {
        s_resize_trace--;
        port_log("resize trace: frame %u shown from a %ux%u texture into the %ux%u frame (output %ux%u), viewport %g %g %gx%g\n", s_frames, src->w, src->h, g_gfx.frame_w, g_gfx.frame_h, g_gfx.out_w, g_gfx.out_h,
                 (double)vp.TopLeftX, (double)vp.TopLeftY, (double)vp.Width, (double)vp.Height);
    }
    ID3D11DeviceContext_OMSetRenderTargets(s_ctx, 1, &g_gfx.frame_rtv, 0);
    ID3D11DeviceContext_ClearRenderTargetView(s_ctx, g_gfx.frame_rtv, clear);
    ID3D11DeviceContext_RSSetViewports(s_ctx, 1, &vp);
    ID3D11DeviceContext_RSSetState(s_ctx, s_raster), ID3D11DeviceContext_OMSetBlendState(s_ctx, 0, 0, 0xffffffffu);   /* every channel, unblended: the frame's last draw left its blend and write mask bound (XBR2 replay, 2026-12-11) */
    srv = src->srv;
    ID3D11DeviceContext_PSSetShaderResources(s_ctx, 0, 1, &srv);
    ID3D11DeviceContext_PSSetSamplers(s_ctx, 0, 1, &s_sampler);
    ID3D11DeviceContext_IASetPrimitiveTopology(s_ctx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_IASetInputLayout(s_ctx, 0);
    ID3D11DeviceContext_VSSetShader(s_ctx, s_blit_vs, 0, 0);
    ID3D11DeviceContext_GSSetShader(s_ctx, 0, 0, 0);
    if (s_ramp_on && s_ramp_ps) {   /* the display's gamma ramp (xb_gpu_gamma_ramp) */
        D3D11_MAPPED_SUBRESOURCE m;
        if (s_ramp_dirty && SUCCEEDED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)s_ramp_cb, 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) {
            memcpy(m.pData, s_ramp, sizeof s_ramp);
            ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)s_ramp_cb, 0);
            s_ramp_dirty = 0;
        }
        ID3D11DeviceContext_PSSetConstantBuffers(s_ctx, 4, 1, &s_ramp_cb);
        ID3D11DeviceContext_PSSetShader(s_ctx, s_ramp_ps, 0, 0);
    } else {
        ID3D11DeviceContext_PSSetShader(s_ctx, s_blit_ps, 0, 0);
    }
    ID3D11DeviceContext_Draw(s_ctx, 3, 0);
    srv = 0;
    ID3D11DeviceContext_PSSetShaderResources(s_ctx, 0, 1, &srv);
    window_show_frame();
    window_frame_shown();
    s_frames++, s_draws_last = s_draws - s_draws0, s_draws0 = s_draws;
    {   /* every 5 s: the game's frames a second, the draws of a frame and the longest time between two frames (the numbers a headless run has no "gfx:" line for) */
        static LARGE_INTEGER was, last;
        static unsigned f_was, d_was, n_was, u_was;
        static double longest;
        LARGE_INTEGER now, hz;
        QueryPerformanceCounter(&now), QueryPerformanceFrequency(&hz);
        if (last.QuadPart && (double)(now.QuadPart - last.QuadPart) * 1000.0 / (double)hz.QuadPart > longest) longest = (double)(now.QuadPart - last.QuadPart) * 1000.0 / (double)hz.QuadPart;
        last = now;
        if (!was.QuadPart) was = now, f_was = s_frames, d_was = s_draws, n_was = s_draws_nothing, u_was = s_up_verts;
        else if (now.QuadPart - was.QuadPart >= 5 * hz.QuadPart && s_frames > f_was) {
            double sec = (double)(now.QuadPart - was.QuadPart) / (double)hz.QuadPart;
            port_log("d3d frames: %.1f a second over %.1f s to frame %u, %u draws a frame (%u of them change nothing and are left), %u vertices uploaded a frame, longest frame %.1f ms, draw shortcuts %s\n",
                     (s_frames - f_was) / sec, sec, s_frames, (s_draws - d_was) / (s_frames - f_was), (s_draws_nothing - n_was) / (s_frames - f_was), (s_up_verts - u_was) / (s_frames - f_was), longest, xb_draw_fast() ? "on" : "off (XB_DRAW_FAST=0)");
            was = now, f_was = s_frames, d_was = s_draws, n_was = s_draws_nothing, u_was = s_up_verts, longest = 0;
        }
    }
}
