/* xb_d3d.c, XB_VTX_KEEP: a draw that must be converted again only because its palette changed keeps its other inputs' rows (one translation unit
 * with xb_d3d.c, after xb_d3d_vtx.h's vertex cache and before xb_d3d_vconv.h, whose key and conversion call it).
 *
 * What was measured (MAGNUS, Too Human gameplay blanks 2100-2149, 2026-11-25): of about 1,565 draws a frame, 95% find their rows in the vertex cache
 * already (the key is a hash of every byte the conversion reads, so a draw whose bytes did not change is never converted again). The rest, about 83
 * draws and 177,000 vertices a frame, are 4.4 ms of xb_vconv_run, and 99.7% of those vertices read an indexed fetch: a skinned mesh's bone palette.
 * XB_VTX_REUSE=1, which keys a palette draw by the palette rows it actually read, keeps no more of them: the bones themselves move every frame.
 * The vertex bytes, the indices and the layout of those draws do not change; only the inputs fetched from the palette do.
 *
 * So a draw's key is made in two parts (vcache_key_fast): S, the hash of everything but the palettes' bytes, and the palettes' bytes after it. A draw
 * that is not in the cache but whose S was converted before (s_vk: S to the full key it was kept under, the entry looked up and its frame marked
 * used, so the sweep cannot free it this frame) converts only its palette inputs (mode 2); every other input's rows are copied from that entry
 * (xb_vconv.c mode 3). Those rows are a function of what S hashes: the stream bytes at the draw (or the indices and the vertex range they reach),
 * the other streams' bytes over the vertices the draw reaches, the fetch words, the stream bases, the layout, the shader and the vertex numbers. A
 * change to any of those bytes, made in place at the same address or anywhere else, changes S, and nothing is copied. The rows must also be laid
 * out alike: the same inputs and the same count of rows (a draw of distinct rows, XB_VTX_UNIQUE, has its own count; its order follows from the
 * indices, which S covers). Off (the default; XB_VTX_KEEP=1 turns it on): the key is made as before, byte for byte, and every input is converted.
 * Default off because it was measured with no gain: copying the kept rows costs about what converting them does (MAGNUS sampler, blanks 845-2200:
 * xb_vconv_run 4.59 ms with it on, 3.93 and 4.28 with it off; docs/proofs/2026-11-25-x360-vconv.md). Kept as a measured, proven switch.
 *
 * XB_VTX_KEEP_CHECK=1: every draw that copied rows is converted again in full the old way into a scratch block and its bytes compared with the
 * draw's; differences are counted and logged every 100 frames (none is the proof). XB_VTX_CHECK still compares every draw with the old loop */
static int vkeep_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_VTX_KEEP"); on = e && e[0] == '1' && !vtx_old(); }
    return on;
}

static int vkeep_check_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_VTX_KEEP_CHECK"); on = e && e[0] == '1'; }
    return on;
}

#define VK_SLOTS 4096u
static struct { unsigned long long s, key; } s_vk[VK_SLOTS];   /* S to the full key its last conversion was kept under (under s_vc_lock) */
static __declspec(thread) unsigned long long t_vk_pal, t_vk_s, t_vk_key;   /* the draw's palettes' hash (0: none read), its S, its full key */
static __declspec(thread) struct { const float *v; unsigned rows, nat; } t_vk_src;   /* the kept rows a draw copies from, set by vkeep_begin */
static LONG64 s_vk_draws, s_vk_rows, s_vk_copied, s_vk_conv, s_vk_miss, s_vk_ck_draws, s_vk_ck_bytes, s_vk_ck_bad, s_vk_ck_bad_draws;

static unsigned long long vk_pal(unsigned long long h, unsigned long long reach_sz, unsigned long long bytes)   /* vcache_key_fast: a palette */
{
    if (!vkeep_on()) return vc_mix(vc_mix(h, reach_sz), bytes);   /* as before: in the key where it is read */
    t_vk_pal = vc_mix(t_vk_pal ^ 0x70616c65ull, bytes) | 1u;
    return vc_mix(h, reach_sz);
}

static unsigned long long vk_end(unsigned long long h)   /* vcache_key_fast's key: S, then the palettes' bytes after it */
{
    if (!t_vk_pal) return h | 1u;
    t_vk_s = h | 1u;
    return vc_mix(h, t_vk_pal) | 1u;
}

/* draw_vertices, a draw not in the cache: the rows its S was last kept with, if they are still there */
static void vkeep_begin(unsigned long long key, unsigned n, unsigned nat)
{
    unsigned i, j, s;
    t_vk_src.v = 0, t_vk_key = key;
    if (!key || !t_vk_s) return;
    AcquireSRWLockShared(&s_vc_lock);
    for (s = (unsigned)(t_vk_s >> 52), j = 0; j < 8 && s_vk[s].s != t_vk_s; j++) s = (s + 1u) & (VK_SLOTS - 1u);
    if (j < 8)
        for (i = (unsigned)(s_vk[s].key >> 50), j = 0; j < 16 && !t_vk_src.v; j++, i = (i + 1u) & (VC_SLOTS - 1u))
            if (s_vc[i].v && s_vc[i].key == s_vk[s].key && s_vc[i].n == n && s_vc[i].nat == nat) {
                if ((unsigned)s_vc[i].frame != s_frame) InterlockedExchange(&s_vc[i].frame, (LONG)s_frame);
                t_vk_src.v = s_vc[i].v, t_vk_src.rows = s_vc[i].nu ? s_vc[i].nu : n, t_vk_src.nat = nat;
            }
    ReleaseSRWLockShared(&s_vc_lock);
    if (!t_vk_src.v) s_vk_miss++;
}

static void vkeep_note(void)   /* the draw was converted: its S now goes with its full key */
{
    unsigned s, j, at;
    if (!t_vk_s || !t_vk_key) return;
    AcquireSRWLockExclusive(&s_vc_lock);
    for (s = at = (unsigned)(t_vk_s >> 52), j = 0; j < 8; j++, s = (s + 1u) & (VK_SLOTS - 1u))
        if (s_vk[s].s == t_vk_s || !s_vk[s].s) { at = s; break; }
    s_vk[at].s = t_vk_s, s_vk[at].key = t_vk_key;   /* a full probe overwrites its first slot */
    ReleaseSRWLockExclusive(&s_vc_lock);
}

static void vkeep_log(void)   /* with XB_VTX_KEEP_CHECK or XB_VTX_STATS */
{
    static unsigned said_frame = ~0u;
    static int stats = -1;
    if (stats < 0) { const char *e = getenv("XB_VTX_STATS"); stats = e && *e == '1'; }
    if (s_frame % 100u || said_frame == s_frame || !(vkeep_check_on() || stats)) return;
    said_frame = s_frame;
    port_log("vtx keep (XB_VTX_KEEP) to frame %u: %lld draws copied rows (%lld rows), %lld inputs copied, %lld converted; %lld palette draws with no rows kept\n",
             s_frame, s_vk_draws, s_vk_rows, s_vk_copied, s_vk_conv, s_vk_miss);
    if (vkeep_check_on())
        port_log("vtx keep check (XB_VTX_KEEP_CHECK) at frame %u: %lld draws converted again in full, %lld bytes compared, %lld bytes differ in %lld draws\n",
                 s_frame, s_vk_ck_draws, s_vk_ck_bytes, s_vk_ck_bad, s_vk_ck_bad_draws);
}

/* vconv_planned's conversion: xb_vconv_run, with the inputs that are not read from a palette copied from the rows vkeep_begin found */
static void vkeep_run(const XbVcEl *el, unsigned nat, unsigned n, const u32 *vindex, float *v, const float *half, const float (*byte)[256], u32 (*slow)(unsigned, u32))
{
    XbVcEl e2[32];
    const float *src = t_vk_src.v;
    unsigned k, copied = 0;
    t_vk_src.v = 0;
    if (src && t_vk_src.rows == n && t_vk_src.nat == nat && nat <= 32) {
        memcpy(e2, el, (size_t)nat * sizeof *el);
        for (k = 0; k < nat; k++)
            if (el[k].mode != 2) e2[k].mode = 3, e2[k].from = src + (size_t)k * 4u, copied++;
    }
    if (!copied) {
        xb_vconv_run(el, nat, n, vindex, v, half, byte, slow);
        vkeep_note(), vkeep_log();
        return;
    }
    xb_vconv_run(e2, nat, n, vindex, v, half, byte, slow);
    s_vk_draws++, s_vk_rows += n, s_vk_copied += copied, s_vk_conv += nat - copied;
    if (vkeep_check_on()) {   /* the old way, every input converted, against the rows just made */
        size_t bytes = (size_t)n * nat * 16u, i, bad = 0;
        float *r = (float *)malloc(bytes + 16u);
        if (!r) xb_stop("d3d_draw", "no memory for the vertex keep check", (u32)bytes);
        xb_vconv_run(el, nat, n, vindex, r, half, byte, slow);
        for (i = 0; i < bytes; i++) bad += ((const unsigned char *)v)[i] != ((const unsigned char *)r)[i];
        s_vk_ck_draws++, s_vk_ck_bytes += (LONG64)bytes, s_vk_ck_bad += (LONG64)bad, s_vk_ck_bad_draws += bad != 0;
        if (bad && s_vk_ck_bad_draws <= 8)
            port_log("vtx keep check MISMATCH frame %u: %u of %u bytes differ (%u rows, %u inputs, %u copied, shader %08x)\n", s_frame, (unsigned)bad, (unsigned)bytes, n, nat, copied, s_vs_container);
        free(r);
    }
    vkeep_note(), vkeep_log();
}
