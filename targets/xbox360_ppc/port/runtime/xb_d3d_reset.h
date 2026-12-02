/* xb_d3d_draw.h's entry_draw, the device reset (one translation unit with xb_d3d.c, for its state; here for the 400-line cap) */

/* Too Human's device reset (device): first stop 829a4aa0 right after the devices, then on the render thread between frames. A render
 * target is set to none only when it is not the device's own colour surface (+0x39f0), the depth surface only when it is not the
 * device's own (+0x39e8); then samplers, streams, shaders and indices to none, as 821c6920 */
static int device_reset_entry(const TcArgs *a, u64 *r3)
{
    u32 dev = (u32)a->r[0], own = rd32(dev + 0x39f0), own_depth = rd32(dev + 0x39e8);
    unsigned i;
    xb_gpu_filter_reset();   /* XB_SET_FILTER: every draw state is set again */
    if (s_target[0] && s_target[0] != own) {
        static int said;
        if (said++ < 20) port_log("d3d device reset unbinds render target 0 (%08x) on host thread %lu\n", s_target[0], GetCurrentThreadId());
    }
    for (i = 0; i < 4; i++)
        if (s_target[i] != own) { s_target[i] = 0; s_target_host[i] = 0; wr32(dev + 0x3098 + 4 * i, 0); xb_gpu_bind_target(i, 0); }
    if (s_depth != own_depth) { s_depth = 0; wr32(dev + 0x30a8, 0); xb_gpu_bind_depth(0); }
    memset(s_texture, 0, sizeof s_texture);
    memset(s_stream, 0, sizeof s_stream);
    s_bound_decl = s_bound_vs = s_bound_ps = s_indices = 0;
    *r3 = 0;
    return 1;
}
