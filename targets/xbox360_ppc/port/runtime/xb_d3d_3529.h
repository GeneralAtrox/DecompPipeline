/* XDK 3529 device layout and graphics entry points. Included by xb_d3d_old.h after the shared draw and recording helpers. */
static __declspec(thread) u32 s_begin_record_device;
static __declspec(thread) u32 s_begin_snapshot_3529, s_begin_live_device;

static int record_immediate_3529(void)
{
    u64 ignored;
    TcArgs draw = {0};
    if (!s_begin_record_device) return 0;
    draw.r[0] = s_begin_record_device;
    draw.r[1] = s_begin_prim;
    draw.r[2] = s_begin_n;
    draw.r[3] = s_begin_data;
    draw.r[4] = s_begin_stride;
    s_begin_pending = 0;
    s_begin_record_device = 0;
    return cb_record(CB_DRAW_UP_3529, 0x821d12f0u, &draw, s_begin_snapshot_3529, &ignored);
}

static void reset_record_cursor_3529(u32 dev)
{
    u32 ring = rd32(dev + 0x3b30u);
    wr32(dev + 0x28u, ring);
    wr32(dev + 0x2cu, ring + RING_BYTES);
    wr32(dev + 0x30u, ring + RING_BYTES - 0x1000u);
    wr32(dev + 0x34c4u, ring);
}

static void release_command_buffer_3529(const TcArgs *a)
{
    u32 buffer = (u32)a->r[0], physical = rd32(buffer + 0x98u);
    TcArgs call = *a;
    xb_d3d_guest_freed(buffer, 4);
    if (physical) {
        /* The native cache flush covers push words. The host submits its own copy. */
        call.r[0] = physical;
        call.r[1] = 0xb1800000u;
        tc_call(0x821574c8u, &call);
    } else {
        u32 lock = rd32(rd32(XB_D3D_DEVICE_HOLDER)) + 0x34f0u;
        call.r[0] = lock;
        tc_call(0x826bec94u, &call);
        call.r[0] = rd32(buffer + 0xa4u);
        tc_call(rd32(buffer + 0xb0u), &call);
        call.r[0] = lock;
        tc_call(0x826bec84u, &call);
    }
}

static void record_tiles_3529(u32 dev, u32 buffer, u32 flags, u32 rects, u32 count)
{
    CbTiles3529 *tiles = &t_rec->tiles;
    memset(tiles, 0, sizeof *tiles);
    if (!(flags & 3u)) return;
    if ((flags & 3u) != 1u || !count || count > sizeof tiles->rect / sizeof tiles->rect[0] ||
        !guest_readable(rects, count * 16u))
        xb_stop("d3d_cb", "invalid or unsupported XDK 3529 tiling description", count);
    tiles->count = count;
    for (u32 i = 0; i < count; ++i) {
        u32 *r = tiles->rect[i];
        for (u32 j = 0; j < 4; ++j) {
            r[j] = rd32(rects + i * 16u + j * 4u);
            wr32(dev + 0x30bcu + i * 16u + j * 4u, r[j]);
        }
        if (r[0] >= r[2] || r[1] >= r[3] || r[2] > 8192u || r[3] > 8192u)
            xb_stop("d3d_cb", "invalid XDK 3529 tile rectangle", i);
        if (r[2] > tiles->width) tiles->width = r[2];
        if (r[3] > tiles->height) tiles->height = r[3];
        wr32(dev + 0x31acu + i * 8u, r[0] & ~31u);
        wr32(dev + 0x31b0u + i * 8u, r[1] & ~31u);
    }
    wr32(dev + 0x30b8u, count);
    wr32(dev + 0x3264u, tiles->width);
    wr32(dev + 0x3268u, tiles->height);
    wr32(dev + 0x326cu, 0);
    wr32(dev + 0x309cu, 2);
    wr8(dev + 0x2a38u, rd8(dev + 0x2a38u) | 0x38u);
    wr32(buffer + 0x6cu, rd32(buffer + 0x6cu) | 0x800u);
    D3D_LOG("d3d XDK 3529 recording %08x: %u tiles, union %ux%u\n", buffer, count, tiles->width, tiles->height);
}

static int begin_record_3529(const TcArgs *a, u64 *r3)
{
    u32 dev = (u32)a->r[0], buffer = (u32)a->r[1], flags = (u32)a->r[2], tags = (u32)a->r[3];
    if (t_rec) xb_stop("d3d_cb", "BeginCommandBuffer while this thread records another", t_rec->cb);
    /* The guest keeps its descriptor, inheritance tags and a writable cursor for the SDK's inline setters. */
    for (unsigned i = 0; i < 10; ++i) {
        u32 tag = tags ? rd32(tags + 4u * i) : 0;
        wr32(buffer + 0x18u + 4u * i, tag);
        wr32(buffer + 0x40u + 4u * i, tag);
        wr32(dev + 4u * i, ~tag);
    }
    wr32(buffer + 8u, 0);
    wr32(buffer + 0x6cu, (rd32(buffer + 0x6cu) & ~0x1c8fu) | ((flags & 0x10u) ? 0x480u : 0) | 2u);
    memset(tc_base + buffer + 0x70u, 0, 0x24u);
    wr32(dev + 0x3354u, buffer);
    wr32(dev + 0x3090u, ~0u);
    wr32(dev + 0x3094u, 0);
    wr32(dev + 0x3098u, 0);
    wr32(dev + 0x2a30u, 0);
    wr32(dev + 0x2a34u, 0);
    memset(tc_base + dev + 0x400u, 0, 0x300u);
    wr8(dev + 0x2a38u, (u8)(rd8(dev + 0x2a38u) & ~0x38u));
    reset_record_cursor_3529(dev);
    int begun = cb_entry(0x82743190u, a, r3);
    record_tiles_3529(dev, buffer, flags, (u32)a->r[5], (u32)a->r[6]);
    return begun;
}

static XbHostTex *tiled_surface_3529(u32 surface, int depth)
{
    u32 w, h, type = header_decode(surface, &w, &h);
    if (w < t_tiles_3529->width) w = t_tiles_3529->width;
    if (h < t_tiles_3529->height) h = t_tiles_3529->height;
    return host_tex_as(surface, depth, type, w, h);
}

static void targets_3529(u32 dev)
{
    TcArgs args = {0};
    u64 result;
    args.r[0] = dev;
    for (u32 i = 0; i < 4; ++i) {
        u32 surface = rd32(dev + 0x2f88u + 4u * i);
        if (surface != s_target[i]) {
            args.r[1] = i;
            args.r[2] = surface;
            entry_res(0x821ca348u, &args, &result);
        }
        if (surface && t_tiles_3529) {
            s_target_host[i] = tiled_surface_3529(surface, 0);
            xb_gpu_bind_target(i, s_target_host[i]);
        }
    }
    u32 depth = rd32(dev + 0x2f98u);
    if (depth != s_depth) {
        args.r[1] = depth;
        entry_res(0x821ca070u, &args, &result);
    }
    if (depth && t_tiles_3529) xb_gpu_bind_depth(tiled_surface_3529(depth, 1));
}

static void device_start_3529(u32 dev, u32 pp)
{
    u32 ring = xb_alloc(RING_BYTES);
    wr32(dev + 0x28u, ring);
    wr32(dev + 0x2cu, ring + RING_BYTES);
    wr32(dev + 0x30u, ring + RING_BYTES - 0x1000u);
    wr32(dev + 0x34u, 1);
    wr32(dev + 0x3b30u, ring);
    wr32(dev + 0x4e10u, ~0u);
    wr32(dev + 0x4e14u, ~0u);
    if (pp) {
        read_mode(pp, "XDK 3529 device start");
        memcpy(tc_base + dev + 0x3370u, tc_base + pp, 0x7cu);
        wr32(dev + 0x3060u, s_mode.width);
        wr32(dev + 0x3064u, s_mode.height);
        wr32(dev + 0x306cu, 0x3f800000u);
        xb_gpu_game_size(s_mode.width, s_mode.height);
        wr32(rd32(XB_D3D_DEVICE_HOLDER), dev);
        xb_vblank_start(dev);
    } else {
        wr8(dev + 0x2a38u, rd8(dev + 0x2a38u) | 0x80u);
        wr8(dev + 0x2a39u, rd8(dev + 0x2a39u) | 0x40u);
        wr32(dev + 0x34ccu, ~0u);
    }
    xb_state_init(dev);
    wr32(dev + 0x2d54u, xb_rs(40));
    wr32(dev + 0x2d58u, xb_rs(108));
    wr32(dev + 0x28b4u, ((xb_rs(44) & 7u) << 4) | (xb_rs(48) ? 4u : 0u));
    wr32(dev + 0x28f8u, xb_rs(228));
    wr32(dev + 0x2900u, xb_rs(232));
    wr32(dev + 0x28fcu, xb_rs(236));
}

static void draw_state_3529(u32 dev)
{
    u32 vs = rd32(dev + 0x3084u), ps = rd32(dev + 0x3080u);
    TcArgs binding = {0};
    u64 status;
    targets_3529(dev);
    s_view.x = rd32(dev + 0x3058u);
    s_view.y = rd32(dev + 0x305cu);
    s_view.w = rd32(dev + 0x3060u);
    s_view.h = rd32(dev + 0x3064u);
    s_view.zmin = rdf32(dev + 0x3068u);
    s_view.zmax = rdf32(dev + 0x306cu);
    view_apply(0);
    xb_gpu_depth_word(rd32(dev + 0x28b4u));
    xb_blend_packed(rd32(dev + 0x28b8u));
    xb_gpu_dev_words(rd32(dev + 0x285cu), rd32(dev + 0x28bcu), rd32(dev + 0x28c8u));
    binding.r[0] = dev;
    u32 vte = rd32(dev + 0x28ccu) & 1u;
    if (xb_rs(304) != vte) {
        binding.r[1] = vte;
        xb_state_row_call(rd32(XB_RS_ROWS + 76u * 12u + 4u), &binding, &status);
    }
    if (s_bound_vs != vs) {
        binding.r[1] = vs;
        entry_draw(0x821cd248u, &binding, &status);
    }
    if (s_bound_ps != ps) {
        binding.r[1] = ps;
        entry_draw(0x821cd088u, &binding, &status);
    }
    s_fetch_dev = dev;
    s_snap_mask = t_snap ? tc_base + t_snap + CB_SNAP_AT + CB_SNAP_SIZE : NULL;
}

static void patch_fetches_3529(u32 dev, const TcArgs *a, u32 stride)
{
    static __declspec(thread) u32 scratch;
    u32 decl = rd32(dev + 0x2d10u);
    TcArgs patch = *a;
    s_patched_fetch_code = 0;
    if (!s_bound_vs || !decl || !xb_shader_find(s_vs_container)) return;
    u32 code = rd32(s_bound_vs + 0x20u), bytes = rd32(s_bound_vs + 0x370u);
    if (!bytes || bytes > 0x10000u || !guest_readable(code, bytes))
        xb_stop("d3d_draw", "unreadable vertex shader microcode", code);
    u32 descriptor = s_bound_vs + 0x368u + rd32(s_bound_vs + 0x380u);
    u32 program = rd32(descriptor), size = rd32(descriptor + 4);
    if (program > bytes || size > bytes - program)
        xb_stop("d3d_draw", "vertex program is outside its microcode", descriptor);
    if (!scratch) scratch = xb_alloc(0x10010u);
    /* The SDK patches the selected program. The converter's fetch offsets are from the microcode block's start. */
    memcpy(tc_base + scratch, tc_base + code, bytes);
    patch.r[0] = s_bound_vs;
    patch.r[1] = scratch + program;
    patch.r[2] = decl;
    patch.r[3] = dev + 0x2fe0u;
    if (stride) {
        patch.r[3] = scratch + 0x10000u;
        memcpy(tc_base + (u32)patch.r[3], tc_base + dev + 0x2fe0u, 16);
        wr8((u32)patch.r[3], (u8)(stride / 4u));
    }
    patch.r[4] = 0;   /* The primary vertex program. */
    tc_call(XB_D3D_PATCH_FETCHES, &patch);
    s_patched_fetch_code = scratch;
}

#include "xb_d3d_patch_3529.h"

static void draw_indexed_up_3529(const TcArgs *a)
{
    static __declspec(thread) u32 gathered, capacity;
    u32 dev = t_snap ? t_snap : (u32)a->r[0];
    u32 first = (u32)a->r[2], nv = (u32)a->r[3], ni = (u32)a->r[4], stride = (u32)a->s[0];
    u32 indices = tc_port_address((u32)a->r[5]), wide = (a->r[6] & 4u) != 0;
    u64 vertices = tc_port_address((u32)a->r[7]) + (t_snap ? 0 : (u64)first * stride);
    u64 bytes = (u64)ni * stride, size = (u64)nv * stride;
    if (!ni || !nv) return;
    if (!stride || bytes > 0x1000000u || size > 0x1000000u || vertices + size > 0x100000000ull ||
        !guest_readable((u32)vertices, (u32)size) || !guest_readable(indices, ni * (wide ? 4u : 2u)))
        xb_stop("d3d_draw", "DrawIndexedVerticesUP with unreadable input", (u32)vertices);
    draw_state_3529(dev);
    if (!made_shaders_converted()) return;
    patch_fetches_3529(dev, a, stride);
    if (bytes > capacity) {
        capacity = (u32)(bytes * 2u);
        if (capacity < 0x10000u) capacity = 0x10000u;
        gathered = xb_alloc(capacity);
    }
    for (u32 i = 0; i < ni; ++i) {
        u32 index = draw_index_at(indices, i, wide) - first;
        if (index >= nv) xb_stop("d3d_draw", "DrawIndexedVerticesUP references a vertex outside its range", index + first);
        memcpy(tc_base + gathered + i * stride, tc_base + (u32)vertices + index * stride, stride);
    }
    draw_vertices((u32)a->r[1], ni, gathered, stride);
}

#include "xb_d3d_query_3529.h"

static int entry_3529(u32 target, const TcArgs *a, u64 *r3)
{
    switch (target) {
    case CB_DRAW_UP_3529:
        draw_state_3529(t_snap);
        patch_fetches_3529(t_snap, a, (u32)a->r[4]);
        draw_vertices((u32)a->r[1], (u32)a->r[2], (u32)a->r[3], (u32)a->r[4]);
        *r3 = 0;
        return 1;
    case 0x82467a88u:   /* BeginCommandBuffer(device, buffer, flags, inherited tags, persistent tags, rects, count). */
        return begin_record_3529(a, r3);
    case 0x824679c0u:   /* Release the guest storage of a command buffer. */
        release_command_buffer_3529(a);
        *r3 = 0;
        return 1;
    case 0x82468268u: { /* Set the current tile predication mask. Zero restores unconditional execution. */
        u32 dev = (u32)a->r[0], mask = (u32)a->r[2], buffer = rd32(dev + 0x3354u);
        if (t_replay) {
            s_predication = mask;
        } else {
            if (!buffer) xb_stop("d3d_cb", "SetPredication requires a recording", dev);
            wr32(buffer + 0x6cu, rd32(buffer + 0x6cu) | 0x40u);
            wr32(dev + 0x3090u, mask ? 0 : ~0u);
            wr32(dev + 0x3094u, mask);
            wr32(dev + 0x3098u, !!mask);
            wr32(dev + 0x2a30u, 0);
            wr32(dev + 0x2a34u, mask);
            wr8(dev + 0x2a38u, rd8(dev + 0x2a38u) & ~2u);
        }
        *r3 = 0;
        return 1;
    }
    case 0x82468128u: { /* Query bytes used and available in the recording's guest scratch area. */
        u32 dev = (u32)a->r[0], cursor = rd32(dev + 0x28u), start = rd32(dev + 0x3b30u);
        wr32((u32)a->r[1], cursor - start);
        wr32((u32)a->r[2], rd32(dev + 0x2cu) - cursor);
        *r3 = 0;
        return 1;
    }
    case 0x82467f28u: { /* EndCommandBuffer(device). The D3D calls are ready to be submitted on the presenting device. */
        u32 dev = (u32)a->r[0], buffer = rd32(dev + 0x3354u);
        int ended = cb_entry(0x82743650u, a, r3);
        wr32(buffer + 0x6cu, (rd32(buffer + 0x6cu) & ~15u) | 1u);
        wr32(dev + 0x3354u, 0);
        reset_record_cursor_3529(dev);
        return ended;
    }
    case 0x8246bb88u:   /* Startup for the presenting device (device, presentation parameters). */
    case 0x8246bdf0u:   /* Startup for the recording device (device). */
        device_start_3529((u32)a->r[0], target == 0x8246bb88u ? (u32)a->r[1] : 0);
        *r3 = 1;
        return 1;
    case 0x824643a8u: { /* Reserve more room for the caller's inline command writes. */
        u32 dev = (u32)a->r[0], ring = rd32(dev + 0x3b30u);
        wr32(dev + 0x28u, ring);
        *r3 = ring;
        return 1;
    }
    case 0x82464818u:   /* IsFencePending(fence). Finish the submitted host work before reporting completion. */
    case 0x82464490u:   /* BlockOnFence(device, fence, flags). Fence zero requires no wait. */
        if ((u32)a->r[target == 0x82464818u ? 0 : 1]) xb_gpu_wait_commands();
        *r3 = 0;
        return 1;
    case 0x824647a0u:   /* BlockUntilIdle: host graphics work is issued in order and pending immediate vertices have been submitted. */
        return state_only(target, a, r3, "wait for the device's command queue");
    case 0x8246aa70u: { /* Present preparation: the console queues a scanout update and marks the device ready. */
        u32 slot = (u32)a->r[0] + 0x2a39u;
        wr8(slot, rd8(slot) | 0x20u);
        *r3 = 0;
        return 1;
    }
    case 0x82463460u: { /* The recording block's segment, write cursor and end at +4, +8 and +0xc. */
        u32 cb = (u32)a->r[0], segment = rd32(cb + 4u);
        if (!segment) segment = xb_alloc(0x1080u);
        wr32(cb + 4u, segment);
        wr32(cb + 8u, segment + 4u);
        wr32(cb + 0xcu, segment + 0x107cu);
        *r3 = segment + 4u;
        return 1;
    }
    case 0x8246f3f0u: { /* Close the recording. The host has already issued its clears and resolves in order. */
        u32 dev = (u32)a->r[0], flags = rd8(dev + 0x2a39u);
        wr32(dev + 0x3290u, 0);
        wr32(dev + 0x3294u, 0);
        if (flags & 0x40u) {
            static const u32 saved[] = {0x28u, 0x2cu, 0x34c4u, 0x34c0u, 0x34b8u, 0x34bcu};
            for (u32 i = 0; i < sizeof saved / sizeof saved[0]; ++i)
                wr32(dev + saved[i], rd32(dev + 0x32f0u + 4u * i));
            wr32(dev + 0x30u, rd32(dev + 0x2cu) - 0xa0u);
            wr8(dev + 0x2a39u, (u8)(flags & ~0x40u));
        } else {
            wr32(dev + 0x32d4u, 0);
            wr32(dev + 0x32acu, 0);
            wr32(dev + 0x32c0u, 0);
        }
        *r3 = (flags & 0x40u) != 0;
        return 1;
    }
    case 0x8245e268u: { /* BeginVertices(device, primitive type, vertex count, stride). */
        u32 dev = (u32)a->r[0];
        /* Inline setters can update the device before the next call consumes these vertices. */
        if (!s_begin_snapshot_3529) s_begin_snapshot_3529 = xb_alloc(CB_SNAP_AT + CB_SNAP_SIZE);
        if (t_rec) memcpy(tc_base + s_begin_snapshot_3529, tc_base + dev, 16u);
        memcpy(tc_base + s_begin_snapshot_3529 + CB_SNAP_AT, tc_base + dev + CB_SNAP_AT, CB_SNAP_SIZE);
        s_begin_index = 0;
        s_begin_pending = 1;
        if (t_rec) s_begin_record_device = dev;
        else {
            draw_state_3529(dev);
            patch_fetches_3529(dev, a, (u32)a->r[3]);
            s_begin_decl = s_bound_decl;
            s_begin_live_device = dev;
            s_fetch_dev = s_begin_snapshot_3529;
        }
        wr32(dev + 0x3314u, rd32(dev + 0x28u));
        return entry_draw(0x821d0e58u, a, r3);
    }
    case 0x8245ed58u: { /* DrawVertices(device, primitive, first vertex, count). */
        u32 dev = t_snap ? t_snap : (u32)a->r[0], first = (u32)a->r[2], count = (u32)a->r[3];
        /* The SDK's stream setter stages the stride and stream 0 GPU address here. */
        u32 stride = 4u * rd8(dev + 0x2fe0u), base = rd32(dev + XB_VERTEX_FETCH(0u)) & 0x1ffffffcu;
        u64 start = (base | 0x20000000u) + (u64)first * stride;
        u64 bytes = (u64)count * stride;
        draw_state_3529(dev);
        *r3 = 0;
        if (!count || !made_shaders_converted()) return 1;
        const XbShader *vs = xb_shader_find(s_vs_container);
        if (!vs || vs->n_inputs) {
            if (!base || !stride || start + bytes > 0x40000000ull || !guest_readable((u32)start, (u32)bytes))
                xb_stop("d3d_draw", "DrawVertices with an unreadable stream 0", (u32)start);
            patch_fetches_3529(dev, a, 0);
        }
        s_vfirst = first;
        draw_vertices((u32)a->r[1], count, (u32)start, stride);
        s_vfirst = 0;
        return 1;
    }
    case 0x8245ecb8u:   /* DrawIndexedVerticesUP(device, primitive, first vertex, vertices, indices, index data, format, vertex data, stride). */
        draw_indexed_up_3529(a);
        *r3 = 0;
        return 1;
    case 0x8245f5d8u:     /* DrawIndexedTessellatedVertices. */
    case 0x8245f160u: {   /* DrawIndexedVertices(device, primitive, base vertex, start index, index count). */
        u32 dev = t_snap ? t_snap : (u32)a->r[0];
        u32 vb = rd32(dev + 0x2f9cu), fetch = rd32(dev + XB_VERTEX_FETCH(0u));
        TcArgs draw = *a;
        draw_state_3529(dev);
        const u32 mode = rd32(dev + 0x28f8u) & 3u, prim = (u32)a->r[1];
        const int quad = prim == 18u && mode == 2u;
        if (target == 0x8245f5d8u && (quad || (prim == 4u && mode == 1u))) {
            if (made_shaders_converted()) {
                patch_fetches_3529(dev, a, 0);
                draw_patches_3529(dev, a, quad);
            }
            *r3 = 0;
            return 1;
        }
        if (target == 0x8245f5d8u && ((u32)a->r[1] >= 16u || (rd32(dev + 0x28f8u) & 3u) == 2u ||
            rd32(dev + 0x2900u) != 0x3f800000u || rd32(dev + 0x28fcu) != 0x3f800000u)) {
            port_log("d3d tessellation: primitive %u, mode %u, level %g to %g\n", (u32)a->r[1], rd32(dev + 0x28f8u) & 3u,
                     rdf32(dev + 0x2900u), rdf32(dev + 0x28fcu));
            port_log("d3d tessellation shaders %08x/%08x, first patch %u, start %u, count %u, index buffer %08x\n",
                     s_vs_container, s_ps_container, (u32)a->r[2], (u32)a->r[3], (u32)a->r[4], rd32(dev + 0x2f84u));
            xb_stop("d3d_draw", "tessellation requires subdivision or patch evaluation", target);
        }
        if (!made_shaders_converted()) { *r3 = 0; return 1; }
        patch_fetches_3529(dev, a, 0);
        s_indices = rd32(dev + 0x2f84u);
        s_stream[0].buffer = vb;
        s_stream[0].stride = 4u * rd8(dev + 0x2fe0u);
        s_stream[0].offset = vb ? (fetch & 0x1ffffffcu) - (rd32(vb + HDR_BUF_DATA) & 0x1ffffffcu) : 0;
        return entry_draw(0x829fcfc0u, &draw, r3);
    }
    default:
        return entry_query_3529(target, a, r3);
    }
}
