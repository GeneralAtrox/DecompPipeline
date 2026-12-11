/* Shared guest resolve and presentation state for xb_d3d.c. */

/* XB_DIAG_RESOLVE=1, a diagnostic: a frame's copies in order (R Resolve, E EndTiling: flags/predication, the game's two callers), logged with their
 * source and destination headers whenever the order differs from the last one logged, at most 3000 lines. It lists, by frame, where a run's copy
 * order changes, so a stretch before the scene marker (which is only known once it is drawn) is covered too */
static u32 s_predication;   /* SetPredication's tile mask (xb_d3d_draw.h) */
static void resolve_sig(char kind, u32 fl, u32 src, u32 dst)
{
    static int on = -1;
    static char key[1024], last[1024], full[2048];
    static unsigned frame = ~0u, nk, nf, lines;
    if (on < 0) on = getenv("XB_DIAG_RESOLVE") != NULL;
    if (!on) return;
    if (s_frame != frame) {
        if (frame != ~0u && strcmp(key, last) && lines < 3000u) lines++, strcpy(last, key), port_log("diag resolve frame %u:%s\n", frame, full);
        frame = s_frame, nk = nf = 0, key[0] = full[0] = 0;
    }
    if (nk < sizeof key - 48u) nk += (unsigned)sprintf(key + nk, " %c%x/%x@%08x,%08x", kind, fl, s_predication & 0xffffu, lib_up(0), lib_up(1));
    if (nf < sizeof full - 80u) nf += (unsigned)sprintf(full + nf, " %c%x/%x %08x>%08x @%08x,%08x", kind, fl, s_predication & 0xffffu, src, dst, lib_up(0), lib_up(1));
}

static void recover_target(u32 dev, unsigned index)
{
    if (!dev || s_target[index]) return;
#ifdef XB_D3D_HEADERS_2417
    s_target[index] = rd32(dev + 0x30f8u + 4u * index);
#else
    s_target[index] = rd32(dev + 0x3098u + 4u * index);
#endif
    if (s_target[index]) {
        s_target_host[index] = host_tex(s_target[index], 0);
        xb_gpu_bind_target(index, s_target_host[index]);
    }
}

static unsigned resolve_depth_alias_half(unsigned index, u32 dst)
{
#ifdef XB_D3D_HEADERS_2417
    XbRes *colour, *depth;
    u32 depth_fmt;
    if (!dst || xb_d3d_texture_format(dst) != 36) return 0;
    colour = find_res(s_target[index]), depth = find_res(s_depth);
    if (!colour || !depth || colour->surface_base == ~0u || colour->surface_base != depth->surface_base) return 0;
    depth_fmt = depth->arg[2] & 63u;
    /* 2417 can bind a 32_FLOAT view of the depth surface as a color target for Resolve. */
    if ((colour->arg[2] & 63u) != 36 || (depth_fmt != 22 && depth_fmt != 23) ||
        colour->arg[0] != depth->arg[0] || colour->arg[1] != depth->arg[1] || colour->arg[3] != depth->arg[3]) return 0;
    /* Each 80-sample tile spans 40 pixels at 4x MSAA and 80 at 1x or 2x. */
    return depth->arg[3] == 2 ? 20u : 40u;
#else
    (void)index, (void)dst;
    return 0;
#endif
}

/* A 1x1 RGBA8 resolve also supplies the CPU with the downsampled scene luminance.
 * The texture fetch can use the host copy, but a guest load sees the backing bytes. */
static void resolve_read_pixel(u32 dst, XbHostTex *out)
{
    u32 fetch = rd32(dst + HDR_BASE), at = (fetch & 0x1ffff000u) | 0x20000000u, value;
    u32 order = (fetch >> 6) & 3u, w, h;
    if (!(fetch & 0x1ffff000u) || !guest_readable(at, 4)) return;
    header_decode(dst, &w, &h);
    if (w != 1 || h != 1 || !xb_gpu_read_pixel(out, &value)) return;
    if (order == 0 || order == 3) value = _byteswap_ulong(value);
    if (order == 1 || order == 3) value = (value << 16) | (value >> 16);
    wr32(at, value);
}

static void resolve_colour(XbHostTex *src, u32 dst, int bias, XbResolveMode mode, const TcArgs *a)
{
    int fmt = xb_d3d_texture_format(dst);
    XbHostTex *out = fmt == 36 ? host_tex_zf(dst) : host_tex(dst, 0);
#ifdef XB_D3D_HEADERS_2417
    if (fmt == 6) mode |= XB_RESOLVE_UNORM8;
#endif
    /* 0..1 formats (8, 5_6_5, 8_8_8_8, 8_8, 16, 16_16, 16_16_16_16) clamp too, as the console's copy does: held as float, Full Auto's depth-of-field
     * factors (16, format 24) reached 64 and drew blocky halos (2026-12-09). XB_RESOLVE_UNORM=0 copies them as they are, as before */
    static int unorm = -1;
    if (unorm < 0) { const char *e = getenv("XB_RESOLVE_UNORM"); unorm = !(e && e[0] == '0'); }
    if (fmt == 7 || fmt == 50 || fmt == 54 || (unorm && (fmt == 2 || fmt == 4 || fmt == 6 || fmt == 10 || (fmt >= 24 && fmt <= 26)))) mode |= XB_RESOLVE_CLAMP;
    if (fmt != 36 && dst && xb_cube_on() && ((rd32(dst + HDR_BASE + 16u) >> 9) & 3u) == 3u) {
        unsigned level = a ? (u32)a->r[5] : 0, face = a ? (u32)a->r[6] : 0;
        u32 rect = a ? (u32)a->r[2] : 0, point = a ? (u32)a->r[4] : 0;
        unsigned levels = 1u + ((rd32(dst + HDR_BASE + 12u) >> 6) & 15u);
        if (!xb_gpu_resolve_cube(src, out, bias, dst, mode, face, level, levels, rect, point)) return;
        resolved_cube_note(dst, face, level);
    } else {
#ifdef XB_D3D_STATES_3529
        if (a && (a->r[2] || a->r[4])) xb_gpu_resolve_rect(src, out, bias, dst, mode, (u32)a->r[2], (u32)a->r[4]);
        else
#endif
            xb_gpu_resolve(src, out, bias, dst, mode);
        if (fmt == 6 && !find_res(dst)) resolve_read_pixel(dst, out);
        if (!(mode & XB_RESOLVE_TILED) || endtiling_note()) resolved_note(dst, fmt == 36 ? RESOLVED_SCALAR : RESOLVED_COLOUR);
    }
    s_last_resolved = dst;
    s_resolved_ring[s_resolved_at++ & 15u] = dst;
}

#ifdef XB_D3D_HEADERS_2417
#define GAMMA_RAMP_OFFSET 0x36fcu
#else
#define GAMMA_RAMP_OFFSET 0x3a9cu
#endif

static void present_gamma(u32 dev, u32 front)
{
    u32 fmt = front ? xb_d3d_texture_format(front) : 0, pairs[384], any = 0;
    static u32 said, was_first, was_last;
    unsigned k;
    if (xb_gamma_ramp_on() && dev && (fmt == 7u || fmt == 54u))
        for (k = 0; k < 384u; k++) any |= pairs[k] = rd32(dev + GAMMA_RAMP_OFFSET + 4u * k);
    xb_gpu_gamma_ramp(any ? pairs : 0);
    if (said < 4u && (!said || (any && (pairs[0] != was_first || pairs[383] != was_last)))) {
        said++;
        port_log("d3d gamma ramp: front buffer format %u, %s; red 0 %08x, red 127 %08x, blue 127 %08x\n", fmt,
                 any ? "shown through the ramp" : "shown as stored", any ? pairs[0] : 0u,
                 any ? pairs[127] : 0u, any ? pairs[383] : 0u);
        if (any) was_first = pairs[0], was_last = pairs[383];
    }
}
