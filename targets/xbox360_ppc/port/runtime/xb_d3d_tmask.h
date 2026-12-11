/* xb_d3d.c, the fetch slots a draw's shaders sample (one translation unit with it; before textures_for_draw). textures_for_draw looked at all 16
 * slots on every draw: the fetch constant, the Resolve copies (128 compared, and a hash of 4 KB of a copy's memory), the table of textures decoded
 * this frame, the hash of a texture's bytes. A converted shader names each texture it samples as register(tN) in its HLSL (shader_convert.py), and
 * Full Auto's draws sample two or three: the other slots were most of the 317 ms of "textures" in a race sample window (2026-12-09). A slot no
 * shader of the draw names is bound empty; what it held cannot reach the picture, and the next draw that samples it looks at it as before. A shader
 * with no HLSL (or none found) takes every slot. XB_TEX_ALL=1: every slot on every draw, as before */
static u32 hlsl_tex_mask(const char *s)
{
    u32 m = 0;
    const char *p = s;
    while ((p = strstr(p, "register(t")) != 0) {
        char *e;
        unsigned long v;
        p += 10, v = strtoul(p, &e, 10);
        if (e != p && v < 31u) m |= 1u << v;
    }
    return m;
}

static int tex_all(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_TEX_ALL"); on = e && e[0] == '1'; }
    return on;
}

static u32 tex_slots_used(const XbShader *vs)   /* bit i: slot i sampled; a draw's pair worked out once a thread */
{
    static __declspec(thread) struct { u32 vs, ps, mask; } c[256];
    const XbShader *ps;
    u32 h, m;
    if (tex_all()) return ~0u;
    h = ((s_vs_container * 2654435761u) ^ (s_ps_container * 40503u)) >> 24;
    if (c[h].mask && c[h].vs == s_vs_container && c[h].ps == s_ps_container) return c[h].mask;
    ps = xb_shader_find(s_ps_container);
    m = !ps || !ps->hlsl || !vs->hlsl ? ~0u : hlsl_tex_mask(ps->hlsl) | hlsl_tex_mask(vs->hlsl) | ((vs->vertex_texture & 1u) ? 1u << 16 : 0u) | 0x80000000u;
    c[h].vs = s_vs_container, c[h].ps = s_ps_container, c[h].mask = m;
    return m;
}
