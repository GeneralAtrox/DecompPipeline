/* xb_d3d.c, entries of older XDK builds that have no Mega Man 10 or Too Human counterpart (one translation unit with it, for its state; here
 * for the 400-line cap). Each label is the first game's own address, as Too Human's own cases are; another game maps its entry onto it with
 * an XB_LIB_CALLS row. Nearest existing: xb_d3d_res.h's LockRect (821cbf30), which makes the kit's own memory for a kit texture and takes a
 * D3DLOCKED_RECT; here the game made the header and its memory itself (CreateTexture is kept translated) and the caller asks for an address */

/* Where packets go with no GPU behind the device. The game's own code writes packets inline (the XDK's header functions): into the ring at
 * device +0 (the write pointer) while it is not past +8, else it asks 82140638 for room; into a command buffer (Full Auto's tiling one at
 * device +0x3504: +4 the segment, +8 the write pointer, +0xc its end) while the words fit, else it asks 8213f818. A zeroed device sent the
 * first word to address 4. Both now write into the kit's own blocks, again from their start each time room is asked: the host draws through
 * the entries, not from packets */
static u32 s_sink_ring, s_sink_cb;

static u32 sink_ring(void)
{
    if (!s_sink_ring) s_sink_ring = xb_alloc(0x10000u);
    return s_sink_ring;
}

static __declspec(thread) struct { u32 data, dest, count; } s_old_constants;

static void old_constants_flush(void)
{
    /* The caller fills the float constant packet before its next graphics call. */
    if (!s_old_constants.count) return;
    memcpy(tc_base + s_old_constants.dest, tc_base + s_old_constants.data, 16u * s_old_constants.count);
    s_old_constants.count = 0;
}

static struct { u32 targets[5], w, h, tile_w, tile_h; } s_old_tiles;

static int old_tiled_targets(u32 dev)
{
    unsigned i;
    if (!s_old_tiles.w || !s_old_tiles.h) return 0;
    for (i = 0; i < 5; i++) {
        u32 active = rd32(dev + 0x30f8u + 4u * i);
        if (active && active != s_old_tiles.targets[i]) return 0;
    }
    return 1;
}

static void old_view_apply(u32 dev)
{
    /* The host renders the tile union in one pass. A viewport reset to a tile covers that union. */
    if (old_tiled_targets(dev) && !s_view.x && !s_view.y &&
        s_view.w == s_old_tiles.tile_w && s_view.h == s_old_tiles.tile_h) {
        s_view.w = s_old_tiles.w;
        s_view.h = s_old_tiles.h;
        wr32(dev + 0x3210u, s_view.w);
        wr32(dev + 0x3214u, s_view.h);
    }
    view_apply(0);
}

static void old_scissor_apply(u32 dev)
{
    xb_gpu_scissor((int)rd32(dev + 0x3220u), (int)rd32(dev + 0x3224u),
                   (int)rd32(dev + 0x3228u), (int)rd32(dev + 0x322cu));
}

#ifdef XB_D3D_STATES_3529
#include "xb_d3d_3529.h"
#endif

static int entry_old(u32 target, const TcArgs *a, u64 *r3)
{
#ifdef XB_D3D_STATES_3529
    if (entry_3529(target, a, r3)) return 1;
#endif
    switch (target) {
    case 0x82337220:   /* 2417 GetTickCount: the race's update loop (82257fb0) can wait between presents. */
        *r3 = (u32)(tc_timebase() / 49875u);
        return 1;
    case 0x8214ace8:   /* XUI's file reader vtable getter, called by 82374b50 when loading ui.xzp for the event screen. */
        *r3 = rd32((u32)a->r[0] + 0xcu);
        return 1;
    case 0x8213eca8: {   /* 2417 resource destruction, without a GPU fence wait. Packed textures.pit headers are archive views. */
        u32 header = (u32)a->r[0], flags = rd32(header), type = (flags >> 16) & 7u;
        u32 base = 0, mip = 0;
        TcArgs free_args = *a;
        *r3 = 0;
        if (find_res(header)) {   /* The kit owns this header and its host texture. */
            return 1;
        }
        if (!(flags & 0x02000000u)) {
            if (type == 1 || type == 2) base = rd32(header + 0xcu) & ~3u;
            else if (type == 3) base = rd32(header + 0x14u) & ~0xfffu, mip = rd32(header + 0x24u) & ~0xfffu;
            else return 0;
        }
        if (type == 3 && !(flags & 0x03000000u)) {   /* An interior address stays with the archive allocation. */
            if (base) (void)xb_free_block(base);
            if (mip && mip != base) (void)xb_free_block(mip);
            (void)xb_free_block(header);
        } else {
            free_args.r[1] = 0xb1800000u;
            if (base) { free_args.r[0] = base; (void)tc_call(0x820d9970u, &free_args); }
            if (mip && mip != base) { free_args.r[0] = mip; (void)tc_call(0x820d9970u, &free_args); }
            free_args.r[0] = header;
            free_args.r[1] = 0x24800000u;
            (void)tc_call(0x820d9970u, &free_args);
        }
        return 1;
    }
    case 0x8213ef80: {   /* Full Auto (XDK 2417): the lock of a resource's memory (resource, ..., address in r9, size in r10; flags the 9th argument).
                          * First stop 8213b688 (a texture level's lock, kept) under the game's 821cc330, which fills a surface with a colour, from
                          * 82190678 at start-up. The body finds the device through VdGlobalDevice and, unless the flags say not to, waits for the GPU
                          * to finish with the memory (a fence packet into the ring when the device is this thread's, else it widens the pending
                          * range at device +0x2c98); it records the locked lines at +8 or +0xc for the unlock's cache flush (8213f268, kept: a no-op
                          * here), adds 0x1000 to the lock count at +0 and returns the address, turned into its write-combined view with flag 0x10.
                          * The kit has no GPU, so there is nothing to wait for and nothing to flush: the count and the address are what is left */
        u32 res = (u32)a->r[0], addr = (u32)a->r[6], flags = (u32)a->s[0];
        if (flags & 0x10u) addr = ((((addr >> 20) + 0x200u) & 0x1000u) + (addr & 0x1fffffffu)) - 0x40000000u;
        wr32(res, rd32(res) + 0x1000u);
        *r3 = addr;
        return 1;
    }
    case 0x82143720: {   /* Full Auto (XDK 2417): ClearF(device, flags, D3DRECT *, D3DVECTOR4 * colour, z in f1 (its slot is r7's), stencil in r8). First
                          * stop 82190678 with flags 0x3f, no rect and a colour vector on its stack; the body takes 0xF as render targets 0..3, 0x10 depth
                          * and 0x20 stencil (as Too Human's Clear, 82765b00) and writes the clear's packets into the ring. The colour is four floats,
                          * not a D3DCOLOR; one rect or none */
        u32 fl = (u32)a->r[1], rect = (u32)a->r[2], cv = (u32)a->r[3], stencil = (u32)a->r[5] & 0xffu, host = 0, i;
        float rgba[4] = {0, 0, 0, 0};
        if (fl & ~0x3Fu) xb_stop("d3d_clear", "clear flags the host has no case for", fl);
        for (i = 0; cv && i < 4; i++) {
            u32 w = rd32(cv + 4 * i);
            memcpy(&rgba[i], &w, 4);
        }
        host |= (fl & 0xF) << 4;   /* render target i: 0x10 << i (xb_gpu_clear) */
        if (fl & 0x10) host |= 0x100;
        if (fl & 0x20) host |= 0x200;
        unsigned count = 1;
#ifdef XB_D3D_STATES_3529
        /* BeginTiling clears its local tile. The host renders into the union. */
        if (lib_up(0) == 0x82462b58u) {
            if (t_replay) count = (u32)a->r[6];
            else tiling_clear_rects_3529((u32)a->r[0], &rect, &count);
        }
#endif
        D3D_LOG("d3d ClearF flags %x colour %g %g %g %g z %g stencil %x rect %08x\n", fl, rgba[0], rgba[1], rgba[2], rgba[3], a->f[0], stencil, rect);
        if (rect) xb_gpu_clear_rects(host, rgba, (float)a->f[0], stencil, rect, count);
        else xb_gpu_clear(host, rgba, (float)a->f[0], stencil);
        *r3 = 0;
        return 1;
    }
    case 0x8213a2f8: {   /* 2417 SetGammaRamp: RGB base/slope pairs, composed with the display's transfer curve. */
        u32 dev = (u32)a->r[0], ramp = (u32)a->r[2];
        unsigned i;
        for (i = 0; i < 384; i++) {
            u32 pair = rd32(ramp + 4u * i);
            wr32(dev + 0x36fcu + 4u * i, xenos_ramp_pair_2417(pair));
        }
        *r3 = 0;
        return 1;
    }
    case 0x821399d8: {   /* 2417 SetViewport clamps dimensions to the bound surface before storing the viewport. */
        u32 dev = (u32)a->r[0], v = (u32)a->r[1], surf = rd32(dev + 0x30f8u), w, h;
        u32 zmin = rd32(v + 16), zmax = rd32(v + 20);
        XbRes *r;
        if (!surf) surf = rd32(dev + 0x3108u);
        *r3 = 0;
        if (!surf) return 1;
        r = find_res(surf);
        if (old_tiled_targets(dev)) w = s_old_tiles.w, h = s_old_tiles.h;
        else if (r) w = r->arg[0], h = r->arg[1];
        else header_decode(surf, &w, &h);
        s_view.x = rd32(v + 0);
        s_view.y = rd32(v + 4);
        s_view.w = rd32(v + 8);
        s_view.h = rd32(v + 12);
        if (w < s_view.x + s_view.w) s_view.w = w - s_view.x;
        if (h < s_view.y + s_view.h) s_view.h = h - s_view.y;
        memcpy(&s_view.zmin, &zmin, 4);
        memcpy(&s_view.zmax, &zmax, 4);
        wr32(dev + 0x3208u, s_view.x);
        wr32(dev + 0x320cu, s_view.y);
        wr32(dev + 0x3210u, s_view.w);
        wr32(dev + 0x3214u, s_view.h);
        wr32(dev + 0x3218u, zmin);
        wr32(dev + 0x321cu, zmax);
        D3D_LOG("d3d SetViewport (2417) %u,%u %ux%u z %g..%g\n", s_view.x, s_view.y, s_view.w, s_view.h, s_view.zmin, s_view.zmax);
        old_view_apply(dev);
        *r3 = 0;
        return 1;
    }
    case 0x82139910: {   /* 2417 SetScissorRect stores the guest rectangle even when the test is disabled. */
        u32 dev = (u32)a->r[0], rc = (u32)a->r[1], k;
        for (k = 0; k < 4; k++) wr32(dev + 0x3220u + 4u * k, rd32(rc + 4u * k));
        old_scissor_apply(dev);
        *r3 = 0;
        return 1;
    }
    case 0x8274e4e0: {   /* XDK 6534 and 6995 SetScissorRect(device, RECT *): Too Human's 8274e4e0 (never called there), first stop Soulcalibur IV's 823de820 on
                          * its render thread. The body keeps the rectangle at +0x3184..+0x3190 and clips it to the viewport for its packet: the words, and the host's */
        u32 dev = (u32)a->r[0], rc = (u32)a->r[1], k;
        for (k = 0; k < 4; k++) wr32(dev + 0x3184u + 4u * k, rd32(rc + 4u * k));
        xb_gpu_scissor((int)rd32(rc), (int)rd32(rc + 4u), (int)rd32(rc + 8u), (int)rd32(rc + 12u));
        *r3 = 0;
        return 1;
    }
    case 0x823decb8: {   /* XDK 6534: a stream's fetch constant from a vertex buffer (device, stream, buffer, offset), with no stride: Soulcalibur IV's own address,
                          * first stop the game's 823b31b8 on its render thread, which binds no declaration first, so the shader's own fetches give the layout.
                          * The body's writes, as it makes them: fetch constant 95 - stream (slot / 3 at +0x480, 0x18 bytes, cleared unless its type bits say
                          * vertex; the slot's first word typed 1), the pair {address, size less offset with endian 1}, the slot's dirty bit at +0x18. The
                          * stream as the kit's SetStreamSource keeps it, stride 0: the draw takes it from the shader's fetch (fetch_stride) */
        u32 dev = (u32)a->r[0], s = (u32)a->r[1], vb = (u32)a->r[2], off = (u32)a->r[3], c = 0x5fu - s, slot = c / 3u, at, data, k;
        u32 hdr = dev + (slot + 0x30u) * 0x18u;
        u64 dirty;
        if (s >= 16 || !vb) xb_stop("d3d_stream", "a stream's fetch constant past the 16 streams or with no buffer", s);
        if ((rd32(hdr) & 3u) == 0 || (rd32(hdr) & 3u) == 2) for (k = 0; k < 0x18u; k += 4) wr32(hdr + k, 0);
        wr32(hdr, (rd32(hdr) & ~3u) | 1u);
        at = hdr + 8u * (c - 3u * slot);
        data = rd32(vb + 0x18u) + off;
        wr32(at + 4u, ((rd32(vb + 0x1cu) - off) & ~0x30000000u) | 0x10000000u);
        wr32(at, ((((data >> 20) + 0x200u) & 0x1000u)) + (data & 0x1fffffffu));
        dirty = rd64(dev + 0x18u) | (0x8000000000000000ull >> ((slot + 0x20u) & 63u));
        wr64(dev + 0x18u, dirty);
        s_stream[s].buffer = vb, s_stream[s].offset = off, s_stream[s].stride = 0;
        *r3 = 0;
        return 1;
    }
    case 0x823dec60: {   /* XDK 6534 SetBlendState(device, render target, D3DBLENDSTATE): Soulcalibur IV's own address (Too Human has none), first stop 823a4850
                          * on its render thread with (0, 0x10001). The body keeps the packed word (the hardware's blend control: source bits 0-4, operation 5-7,
                          * destination 8-12, the alpha's the same from bit 16) at +0x2938 for target 0, +0x2938 + 4 * (index + 7) for another, and marks it
                          * dirty. Target 0's packed word controls the host blend even when the ordinary AlphaBlendEnable render state is off. */
        u32 dev = (u32)a->r[0], rt = (u32)a->r[1], w = (u32)a->r[2], slot = rt ? rt + 7u : 0u;
        if (rt >= 4) xb_stop("d3d_state", "a blend state past the four render targets", rt);
        wr32(dev + 0x2938u + 4u * slot, w);
        wr64(dev + 0x10u, rd64(dev + 0x10u) | 0x20000u | (1ull << (10u - slot)));
        if (!rt) xb_blend_packed(w);
        *r3 = 0;
        return 1;
    }
    case 0x821370b0:     /* Full Auto (XDK 2417): (device, flags): the game's 8218ecb8 on its render thread (82190130), and 823158d8, 82315d00. The body writes
                          * the whole state into the ring again (the window offset, the scissor, the six clip planes through 8213a388, the depth range) and
                          * marks every dirty bit (+0x10..+0x30): a re-emit after the ring was handed on. The host keeps its own state */
        return state_only(target, a, r3, "the device's whole state into the ring again");
    case 0x82139dc0:     /* Full Auto (XDK 2417): SetRenderTarget(device, index, surface): the game's 821997e0, 82199840, 82199890 on its render thread */
    case 0x8213a128: {   /* SetDepthStencilSurface(device, surface): the game's 821997e0, 82199840, 821998e0. Each body keeps the surface in the device
                          * (+0x30f8 + 4 * index, +0x3108), counts the binding in the header's word +0 (0x80000 each, the old one's taken off with the
                          * device's fence at its +4, and destroyed through 8213eca8 when nothing else holds it) and, for target 0 or a depth surface
                          * with no target 0, resets the viewport and scissor (821371f0). Here the device's word and the count, then the host binds it
                          * as the kit's SetRenderTarget and SetDepthStencilSurface do; a surface whose last binding goes is left to the game's Release */
        u32 dev = (u32)a->r[0], ds = target == 0x8213a128u, surf = (u32)(ds ? a->r[1] : a->r[2]);
        u32 slot = dev + (ds ? 0x3108u : 0x30f8u + 4u * ((u32)a->r[1] & 3u)), old = rd32(slot);
        int done;
        if (old) wr32(old + 4, rd32(dev + 0x289cu)), wr32(old, rd32(old) - 0x80000u);
        if (surf) wr32(surf, rd32(surf) + 0x80000u);
        wr32(slot, surf);
        done = entry_res(ds ? 0x821ca070u : 0x821ca348u, a, r3);
        /* render target 0, or a depth surface with no render target 0: the library's 821371f0 resets the viewport to the whole surface (z 0..1) and
         * the scissor with it. Full Auto's last pass of each frame binds the device's back buffer and draws the picture with no SetViewport of its own:
         * kept from the 1x1 pass before it, the SEGA logo went into one pixel */
        if (!ds ? ((u32)a->r[1] & 3u) == 0 && surf : surf && !rd32(dev + 0x30f8u)) {
            XbRes *r = find_res(surf);
            u32 w = 0, h = 0, k, v[6];
            float one = 1.0f;
            if (r) w = r->arg[0], h = r->arg[1];
            else header_decode(surf, &w, &h);
            s_view.x = s_view.y = 0, s_view.w = w, s_view.h = h, s_view.zmin = 0.0f, s_view.zmax = 1.0f;
            v[0] = v[1] = v[4] = 0, v[2] = w, v[3] = h, memcpy(&v[5], &one, 4);
            for (k = 0; k < 6; k++) wr32(dev + 0x3208u + 4u * k, v[k]);
            wr32(dev + 0x3220u, 0), wr32(dev + 0x3224u, 0);
            wr32(dev + 0x3228u, 0x7fffffffu), wr32(dev + 0x322cu, 0x7fffffffu);
            old_scissor_apply(dev);
            old_view_apply(dev);
        }
        return done;
    }
    case 0x8214f4b8:     /* Full Auto (XDK 2417): the start of predicated tiling's recording (device, ...): first stop 823158d8 (BeginTiling, linked apart with
                          * PersistDisplay: 3 tiles of 1280x720 from the table at 826e124c, the viewport, scissor and ClearF through the mapped entries) on the
                          * render thread. The body copies the device's counters (+0x34e0..+0x3540), opens two command buffers at +0x3504 and +0x34f0 (8213f818)
                          * and copies the tile rects (+0x32c8, +0x33b8, 0xf0 bytes each) into the first. The host draws a frame once, untiled */
        return state_only(target, a, r3, "the start of predicated tiling's recording (the host draws untiled)");
    case 0x823158d8: {   /* 2417 BeginTiling: capture the tile union and the surfaces it covers. */
        u32 dev = (u32)a->r[0], n = (u32)a->r[2], tiles = (u32)a->r[3], col = (u32)a->r[4], i;
        float rgba[4] = {0, 0, 0, 0};
        memset(&s_old_tiles, 0, sizeof s_old_tiles);
        for (i = 0; i < 5; i++) s_old_tiles.targets[i] = rd32(dev + 0x30f8u + 4u * i);
        for (i = 0; tiles && i < n; i++, tiles += 16) {
            u32 right = rd32(tiles + 8), bottom = rd32(tiles + 12);
            u32 w = right - rd32(tiles), h = bottom - rd32(tiles + 4);
            if (right > s_old_tiles.w) s_old_tiles.w = right;
            if (bottom > s_old_tiles.h) s_old_tiles.h = bottom;
            if (w > s_old_tiles.tile_w) s_old_tiles.tile_w = w;
            if (h > s_old_tiles.tile_h) s_old_tiles.tile_h = h;
        }
        old_view_apply(dev);
        for (i = 0; col && i < 4; i++) {
            u32 w = rd32(col + 4 * i);
            memcpy(&rgba[i], &w, 4);
        }
        D3D_LOG("d3d BeginTiling (2417) flags %x colour %08x: cleared\n", (u32)a->r[1], col);
        xb_gpu_clear(0x10 | 0x300, rgba, 1.0f, 0);
        *r3 = 0;
        return 1;
    }
    case 0x82149bc8: {   /* Full Auto (XDK 2417): SetShaderConstantB(device, first, BOOL *, count): first stop 821b8fa8 under the loading screen's pass
                          * (8219df68, vertical blank 2862), first 0, count 4. The body: bit (first + i) of the device's words at +0x2780 from each
                          * BOOL's bit 0, then the dirty bit 0x80000000 of the doubleword at +0x20. The host reads those words at draw submission. */
        u32 dev = (u32)a->r[0], first = (u32)a->r[1], src = (u32)a->r[2], n = (u32)a->r[3], i;
        for (i = 0; i < n; i++, first++) {
            u32 w = dev + 4u * (0x9e0u + (first >> 5)), bit = 1u << (first & 31u);
            wr32(w, (rd32(w) & ~bit) | ((rd32(src + 4u * i) & 1u) << (first & 31u)));
        }
        wr32(dev + 0x24u, rd32(dev + 0x24u) | 0x80000000u);
        *r3 = 0;
        return 1;
    }
    case 0x82141aa8: {   /* Full Auto (XDK 2417): Direct3D_CreateDevice, as the kit's (xb_d3d_res.h 821c6c50), then the device's ring pointed at the sink:
                          * the ring's write pointer at +0, its end at +4 and the mark past which room is asked at +8 (half the block: a packet group fits past it) */
        int done = entry_res(0x821c6c50u, a, r3);
        u32 dev = rd32((u32)a->r[5]);
        wr32(dev + 0, sink_ring());
        wr32(dev + 4, sink_ring() + 0xF000u);   /* the hard end a reserve (8213f7b0) checks */
        wr32(dev + 8, sink_ring() + 0x8000u);
        wr32(dev + 0xc, 1);   /* the device's reference count, 1 as the library's CreateDevice leaves it: its AddRef 82141b48 and Release 82141b60 run translated */
        {   /* the device's own back buffer and depth surface in its slots (+0x30f8 render target 0, +0x3108 depth), as the library's CreateDevice leaves
             * them: the game's 82190678 reads both right after (an inline GetRenderTarget and GetDepthStencilSurface) and binds them again for each
             * frame's last pass (82199840). Left 0, that pass drew into no target and the front buffer was never written: every frame black. The
             * kit's own surfaces, as Mega Man 10's device gives them (xb_d3d_draw.h 821c9660, 821c9620) */
            u64 own = 0;
            entry_draw(0x821c9660u, a, &own), wr32(dev + 0x30f8u, (u32)own);
            entry_draw(0x821c9620u, a, &own), wr32(dev + 0x3108u, (u32)own);
            /* Each with the two references the library's leave (its own and the binding): 2417 keeps the count in header word 0 in steps of
             * 0x80000 (SetRenderTarget 82139dc0 and SetDepthStencilSurface run translated, a release before each bind). From 0 the first release
             * made 0xfff80000, whose bit 0x02000000 says "a texture's level" to the loading screen's pass (8219e2a8 reads the parent at +0x2c,
             * 0 here): a fault at vertical blank 2856, after the attract movie */
            wr32(rd32(dev + 0x30f8u), rd32(rd32(dev + 0x30f8u)) + 0x100000u);
            wr32(rd32(dev + 0x3108u), rd32(rd32(dev + 0x3108u)) + 0x100000u);
        }
        return done;
    }
    case 0x82140638:     /* Full Auto (XDK 2417): room in the ring (device): first callers 821370b0, 821372b8 and inline code once the write pointer at +0 is past
                          * +8. The body kicks what was written and waits for the GPU; the answer is the new write pointer, which the caller stores at +0 */
        *r3 = sink_ring();
        return 1;
    case 0x8213f818: {   /* Full Auto (XDK 2417): room in a command buffer (its block: +4 the segment, +8 the write pointer, +0xc the end, +0x10 the device):
                          * first stop the game's 8218ecb8 writing a predication word into the tiling buffer at device +0x3504. The body links a new
                          * 0x1080-byte segment from 8213fd40 and answers its first free word (segment + 4), +8 and +0xc set to it and to segment + 0x107c */
        u32 cb = (u32)a->r[0];
        if (!s_sink_cb) s_sink_cb = xb_alloc(0x10000u);
        wr32(cb + 4, s_sink_cb);
        wr32(cb + 8, s_sink_cb + 4);
        wr32(cb + 0xc, s_sink_cb + 0x107cu);
        *r3 = s_sink_cb + 4;
        return 1;
    }
    case 0x82316058:     /* Full Auto (XDK 2417), linked apart with BeginTiling: (device, ...): first stop the game's 8219f258 with 1, 3, -1, -1, 3 (the body reads
                          * only the device). It clears bit 1 of the device byte +0x28c0, writes a word (0x85000000) into the tiling buffer at +0x3504 and,
                          * outside tiling (bit 4 clear), opens a command buffer through 8214f5f8 and re-emits the state (821370b0), answering E_OUTOFMEMORY
                          * when that fails, else 0. The host has no command buffers: the byte, and 0 */
        wr8((u32)a->r[0] + 0x28c0u, rd8((u32)a->r[0] + 0x28c0u) & 0xFDu);
        return state_only(target, a, r3, "a command buffer opened outside tiling (the host draws directly)");
    case 0x82315d00: {   /* Full Auto (XDK 2417): EndTiling(device, flags, tile rects, destination texture, colour block, ...): the game's 8218ecb8 at 8218f158 with
                          * flags 0, the tile table 826e124c and the texture at 826f8de8. The body walks the tiles from its own table (826e124c again), not the
                          * argument, resolving each into the texture (the ones before the last cleared with BeginTiling's colour and z, +0x34c0, +0x34d0),
                          * as the kit's EndTiling (xb_d3d_res.h 821d0708), whose third argument is a source rect: so it goes on without one */
        TcArgs b = *a;
        b.r[2] = 0;
        memset(&s_old_tiles, 0, sizeof s_old_tiles);
        return entry_res(0x821d0708u, &b, r3);
    }
    case 0x8213c608: {   /* Full Auto (XDK 2417): SetTexture(device, stage, texture): first stop the game's 821cbe80 (stage 10, the texture at 826f8e40) under
                          * 8219d490 on the render thread. The body keeps the texture at device +4 * (0xc68 + stage), counts the binding in the header's word +0
                          * (0x80000; the old one's taken off with the fence at its +4, destroyed through 8213eca8 when nothing holds it) and merges the header's
                          * fetch constant (+0x10..+0x24) with the device's sampler bits at +0x18 * (0x30 + stage). Here the slot and the count, then the kit's
                          * SetTexture (xb_d3d_res.h 821cc448). */
        u32 dev = (u32)a->r[0], t = (u32)a->r[2], stage = (u32)a->r[1] & 31u, slot = dev + 4u * (0xc68u + stage), old = rd32(slot), k;
        if (old) wr32(old + 4, rd32(dev + 0x289cu)), wr32(old, rd32(old) - 0x80000u);
        if (t) wr32(t, rd32(t) + 0x80000u);
        wr32(slot, t);
        if (t) {
            u32 fetch = dev + 0x480u + 24u * stage;
            const u32 sampler_bits = 0xfffu << 10; /* word 0 bits 10..21, which the XDK preserves on bind */
            wr32(fetch, (rd32(t + 0x10u) & ~sampler_bits) | (rd32(fetch) & sampler_bits));
            for (k = 1; k < 6; k++) wr32(fetch + 4u * k, rd32(t + 0x10u + 4u * k));
        }
        if (stage >= XB_VS_TEX_STAGE) {
            if (stage == XB_VS_TEX_STAGE) s_texture[stage] = t;
            *r3 = 0;
            return 1;
        }
        return entry_res(0x821cc448u, a, r3);
    }
    case 0x82149fc8:     /* Full Auto (XDK 2417): SetPixelShader(device, shader): first stop the game's 821b7c50 under 821adb38 on the render thread */
    case 0x8214a410: {   /* SetVertexShader(device, shader): 821b7c50 too. Each body counts the shader at its +4, gives the old one back (82149d18, 82149dd0),
                          * keeps the new one at device +0x3290 (pixel) or +0x4ffc (vertex) and then takes the pixel shader's literal constants into the
                          * device or the vertex shader's fetches (8214a2b8, which reads the 0x250-byte block only the vertex create 8214a1e0 makes). A pixel
                          * shader's container was bound as the vertex one while the two were the other way round (the draw at 823152c0 stopped on f8d1aa8c).
                          * The shaders are the kit's own headers (the creates are mapped), so here the count and the device's word, then the kit's
                          * SetVertexShader and SetPixelShader (xb_d3d_draw.h 821cd248, 821cd088) */
        u32 dev = (u32)a->r[0], sh = (u32)a->r[1], ps = target == 0x82149fc8u, slot = dev + (ps ? 0x3290u : 0x4ffcu), old = rd32(slot);
        if (sh) wr32(sh + 4, rd32(sh + 4) + 1);
        if (old) wr32(old + 4, rd32(old + 4) - 1);
        wr32(slot, sh);
        return entry_draw(ps ? 0x821cd088u : 0x821cd248u, a, r3);
    }
    case 0x8214a478: {   /* Full Auto (XDK 2417): SetVertexDeclaration(device, declaration): first stop the game's 821b7c50 after the shaders. The body counts
                          * the declaration at its +4, keeps it at device +0x2c90 and gives the old one back through XMemFree (820d9970) at a count of 0,
                          * then marks the state dirty. The declarations are the kit's (the create is mapped), so they are never given to the game's heap:
                          * the count and the device's word, then the kit's SetVertexDeclaration (xb_d3d_draw.h 821cd418) */
        u32 dev = (u32)a->r[0], d = (u32)a->r[1], old = rd32(dev + 0x2c90u);
        if (d) wr32(d + 4, rd32(d + 4) + 1);
        if (old) wr32(old + 4, rd32(old + 4) - 1);
        wr32(dev + 0x2c90u, d);
        return entry_draw(0x821cd418u, a, r3);
    }
    case 0x82139c48: {   /* Full Auto (XDK 2417): SetStreamSource(device, stream, vertex buffer, offset, stride): first stop the game's 821b7c50 after the
                          * declaration, stream 0, stride 0x14. The body counts the binding in the buffer's word +0 (0x80000; the old one's taken off with the
                          * fence at its +4, destroyed through 8213eca8 when nothing holds it), keeps offset and buffer at device +0x310c + 8 * stream and a
                          * quarter of the stride in the byte +0x3190 + stream. Here those and the kit's stream record, as its SetStreamSource (xb_d3d_res.h
                          * 821c9428) keeps it; that case writes Too Human's device fields (+0x30ac on), which in this build are others (+0x30f4 on) */
        u32 dev = (u32)a->r[0], st = (u32)a->r[1] & 15u, vb = (u32)a->r[2], slot = dev + 0x310cu + 8u * st, old = rd32(slot + 4);
        if (vb) wr32(vb, rd32(vb) + 0x80000u);
        if (old) wr32(old + 4, rd32(dev + 0x289cu)), wr32(old, rd32(old) - 0x80000u);
        wr32(slot, (u32)a->r[3]);
        wr32(slot + 4, vb);
        wr8(dev + 0x3190u + st, (u8)((u32)a->r[4] >> 2));
        if (vb) {   /* the stream's fetch constant (stream s is constant 95 - s, device +8 * (0xef - s)), as the dirty-state flush would write it: the data's GPU
                     * address plus the offset, and the buffer's size word */
            u32 data = (rd32(vb + HDR_BUF_DATA) & ~3u) + (u32)a->r[3];
            wr32(dev + 8u * (0xefu - st), (((((data >> 20) & 0xfffu) + 0x200u) & 0x1000u) + (data & 0x1fffffffu)) | 3u);
            wr32(dev + 8u * (0xefu - st) + 4u, rd32(vb + HDR_BUF_DATA + 4u));
        }
        s_stream[st].buffer = vb, s_stream[st].offset = (u32)a->r[3], s_stream[st].stride = (u32)a->r[4];
        D3D_LOG("d3d SetStreamSource (2417) %u := %08x + %u, stride %u\n", st, vb, (u32)a->r[3], (u32)a->r[4]);
        *r3 = 0;
        return 1;
    }
    case 0x82139d40: {   /* Full Auto (XDK 2417): SetIndices(device, index buffer): 821b7c50. The body counts the binding as SetStreamSource does and keeps it at
                          * device +0x30f4. Here that and the kit's record (s_indices, as the kit's SetIndices 821c9548 keeps it) */
        u32 dev = (u32)a->r[0], ib = (u32)a->r[1], old = rd32(dev + 0x30f4u);
        if (ib) wr32(ib, rd32(ib) + 0x80000u);
        if (old) wr32(old + 4, rd32(dev + 0x289cu)), wr32(old, rd32(old) - 0x80000u);
        wr32(dev + 0x30f4u, ib);
        s_indices = ib;
        *r3 = 0;
        return 1;
    }
    case 0x82148508: {   /* Full Auto (XDK 2417): the device's dirty state into the ring (device, ...): first stop 823152c0 (one of the draws linked apart,
                          * 82314b50, 82314e98, 823152c0, 82315500, each calling it before its packet) under the game's 821b7c50. The body writes each group
                          * the dirty bits at +0x10..+0x30 name (82146f60, 82147288, 82147e08) and clears them. Nothing reads the packets (the sink): the bits
                          * are cleared. The draws' own packets go to the sink as well; taking them to the host is the picture's step */
        u32 dev = (u32)a->r[0], k;
        for (k = 0x10u; k < 0x38u; k += 4) wr32(dev + k, 0);
        return state_only(target, a, r3, "the dirty state into the ring (the host keeps its own)");
    }
    case 0x8213f7b0: {   /* Full Auto (XDK 2417): a reserve of n words in the ring (device, n): first stop 823162f8 (linked apart after PersistDisplay) under the
                          * game's 8219d0a0, 0x15 words. The body asks for room (82140638) while the write pointer at +0 plus 4n is past the end at +4, waits
                          * for the GPU (8213fe08) and answers the write pointer, where the caller writes its packets and stores the pointer past them */
        u32 dev = (u32)a->r[0], cur = rd32(dev);
        if (cur + 4u * (u32)a->r[1] > rd32(dev + 4)) wr32(dev, cur = sink_ring());
        *r3 = cur;
        return 1;
    }
    case 0x823162f8: {   /* 2417 float constant packet: 821b8fa8 fills the c64 instance palette through the returned pointer. */
        u32 first = (u32)a->r[2] & 0x1ffu, count = (u32)a->r[3];
        if (count > 512u - first) xb_stop("d3d_state", "a float constant packet past the device's registers", first << 16 | count);
        if (!s_old_constants.data) s_old_constants.data = xb_alloc(512u * 16u);
        s_old_constants.dest = (u32)a->r[0] + 0x780u + 16u * first;
        s_old_constants.count = count;
        *r3 = s_old_constants.data;
        return 1;
    }
    case 0x823152c0:     /* Full Auto (XDK 2417): DrawVertices(device, primitive type, first vertex, vertex count), linked apart with the other draws (82314b50..823157a0):
                          * first stop the game's 821b7c50. The body flushes the dirty state (82148508), keeps the first vertex at device +0x2d14 (VGT_INDX_OFFSET,
                          * register 0x2102) and writes DRAW_INDX (c0012201) with the count from bit 16 and auto-index (0x80), in pieces of under 0xffff. The host
                          * draws it as the kit's DrawVertices (xb_d3d_draw.h 821d18f0), the device the source of its fetch constants */
        s_fetch_dev = (u32)a->r[0];
        return entry_draw(0x821d18f0u, a, r3);
    case 0x82315500: {   /* Full Auto (XDK 2417): DrawIndexedVertices(device, primitive type, r5 unread, start index, index count). The body reads the index buffer
                          * SetIndices bound (device +0x30f4): its data at +0xc, 32-bit indices when the header's top bit is set (DRAW_INDX gets 0x800), and sets
                          * the device's VGT_INDX_OFFSET (+0x2d14) to 0: no base vertex. The kit's DrawIndexedVertices (xb_d3d_draw.h 829fcfc0) with base 0 */
        TcArgs b = *a;
        b.r[2] = 0;
        s_fetch_dev = (u32)a->r[0];
        return entry_draw(0x829fcfc0u, &b, r3);
    }
    case 0x82314b50: {   /* Full Auto (XDK 2417): BeginVertices(device, primitive type, vertex count, stride). The body flushes the dirty state, writes a
                          * DRAW_INDX_2 of count * stride / 4 words of vertex data into the ring (8213fd40 reserves them), keeps the ring pointer past it at
                          * device +0x3554 and answers where the caller writes the vertices (0 out of memory). The end (82314e10, two instructions, also written
                          * inline) only puts +0x3554 back into the ring's write pointer at +0, so the draw is made at this thread's next call, as Too Human's
                          * BeginVertices (829fc210); the kit's 821d0e58 gives the memory */
        u32 dev = (u32)a->r[0];
        int done = entry_draw(0x821d0e58u, a, r3);
        s_fetch_dev = dev, s_begin_decl = s_bound_decl, s_begin_index = 0, s_begin_pending = 1;
        wr32(dev + 0x3554u, rd32(dev));
        return done;
    }
    case 0x82314e10:     /* Full Auto (XDK 2417): EndVertices(device): the ring's write pointer at +0 from +0x3554. The draw BeginVertices left was made on the
                          * way here (xb_lib_entry's begin_flush) */
        wr32((u32)a->r[0], rd32((u32)a->r[0] + 0x3554u));
        *r3 = 0;
        return 1;
    case 0x82314e20:     /* Full Auto (XDK 2417): DrawVerticesUP(device, primitive type, vertex count, vertex data, stride): first stop 8238f6b8 at vertical
                          * blank 3001, the sign-in screen (signin_720.xur) after Start on the title, prim 5 (strip), 0x24 vertices of 8 bytes. The body is
                          * BeginVertices (82314b50), a copy of count * stride bytes and the end; the kit's DrawVerticesUP (xb_d3d_draw.h 821d12f0) */
        s_fetch_dev = (u32)a->r[0];
        return entry_draw(0x821d12f0u, a, r3);
    case 0x82314e98: {   /* Full Auto (XDK 2417): BeginIndexedVertices(device, primitive type, base vertex, vertex count, index count, index format, stride,
                          * void ** indices, and on the stack void ** vertices), as Too Human's 829fc6f0. Format 1 is 32-bit indices: the body reserves index
                          * count words for them and sets 0x800 (32-bit) in its DRAW_INDX, else (count + 1) / 2 words. Both blocks come from the ring
                          * (8213fd40) and the end is the one BeginVertices has (+0x3554); the draw waits for this thread's next call the same way. Zero is
                          * success, 0x8007000e out of memory. A base vertex moves where the indices count from; the vertices given here start at index 0 */
        static __declspec(thread) u32 room, buf;
        u32 dev = (u32)a->r[0], st = (u32)a->r[6], nv = (u32)a->r[3], ni = (u32)a->r[4], wide = (u32)a->r[5] == 1u, need = nv * st + ni * (wide ? 4u : 2u) + 4u;
        static int said;
        if ((st & 3u) || !st || nv > 0x10000u || ni > 0x100000u) xb_stop("d3d_draw", "BeginIndexedVertices with a stride not of words or past its limits", st);
        if ((u32)a->r[2] && !said++) port_log("d3d BeginIndexedVertices (2417) with base vertex %u: drawn from index 0 (not handled yet)\n", (u32)a->r[2]);
        if (need > room) {
            room = need * 2 < 0x10000u ? 0x10000u : need * 2;
            buf = xb_alloc(room);
        }
        s_begin_data = buf, s_begin_prim = (unsigned)a->r[1], s_begin_n = nv, s_begin_stride = st;
        s_begin_index = (buf + nv * st + 3u) & ~3u, s_begin_icount = ni, s_begin_iwide = wide;
        s_fetch_dev = dev, s_begin_decl = s_bound_decl, s_begin_pending = 1;
        wr32(dev + 0x3554u, rd32(dev));
        wr32((u32)a->r[7], s_begin_index);
        wr32((u32)a->s[0], s_begin_data);
        *r3 = 0;
        return 1;
    }
    default:
        return 0;
    }
}
