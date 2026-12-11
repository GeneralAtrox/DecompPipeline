/* xb_d3d_old.h, entries of XDK 2099 (Kameo) whose shape no 2417 case has. Each label is Kameo's own address; another 2099 game maps its entry onto it
 * with an XB_LIB_CALLS row. The device, its tables and its headers are 2417's (xb_d3d_old.h): the ring at +0, +4 and +8, render target 0 and depth
 * at +0x30f8 and +0x3108, the state tables at +0x60 (XB_D3D_STATES_2417). Nearest existing: xb_d3d_old.h's 82141aa8 (2417 CreateDevice), which
 * makes the device itself; in 2099 the game allocates it and calls the library's start, as Too Human's 827577d0 */

#ifndef XB_D3D_BEGIN_END   /* xb_game.h: the device word BeginVertices leaves the ring pointer past its block in, which the inline end puts back at +0 */
#define XB_D3D_BEGIN_END 0x3554u   /* 2417 (Full Auto's 82314e10); Kameo's 2099 inline end reads +0x3534 (822d1c50) */
#endif
#ifndef XB_D3D_VS_SLOT   /* xb_game.h: the device word SetVertexShader keeps the shader in (2417 +0x4ffc, 8214a410; Kameo's 2099 820c8968 +0x4fd8) */
#define XB_D3D_VS_SLOT 0x4ffcu
#endif
#ifndef XB_D3D_XMEMFREE   /* xb_game.h: the XMemFree the library's resource destruction (2417 8213eca8) gives a header and its data back through */
#define XB_D3D_XMEMFREE 0x820d9970u   /* Full Auto's; 0 keeps the blocks, as the kit's Release (xb_d3d_draw.h 821d8280) frees nothing */
#endif
static const u32 s_d3d_xmemfree = XB_D3D_XMEMFREE;
static void d3d_xmemfree(TcArgs *f)
{
    if (s_d3d_xmemfree) (void)tc_call(s_d3d_xmemfree, f);
}

static int entry_old(u32 target, const TcArgs *a, u64 *r3);

/* A declaration the game fills itself, from an FVF code (820c7878 into device +0x3010, then SetVertexDeclaration on it): its elements at +0x24
 * (12-byte D3DVERTEXELEMENT9, ended by stream 0xff) become a kit declaration (xb_d3d_draw.h 821cd520), one per distinct element list */
static u32 fvf_decl(u32 g)
{
    static u32 key[64], made[64];
    static unsigned n;
    u32 h = 2166136261u, p = g + 0x24u;
    unsigned i, e;
    u64 out = 0;
    TcArgs m;
    for (e = 0; e < 16 && (rd32(p) >> 16) != 0xFFu; e++, p += 12)
        for (i = 0; i < 12; i += 4) h = (h ^ rd32(p + i)) * 16777619u;
    for (i = 0; i < n; i++)
        if (key[i] == h) return made[i];
    memset(&m, 0, sizeof m);
    m.r[0] = m.r[1] = g + 0x24u;
    entry_draw(0x821cd520u, &m, &out);
    if (n < 64) key[n] = h, made[n++] = (u32)out;
    return (u32)out;
}

static int entry_2099(u32 target, const TcArgs *a, u64 *r3)
{
    switch (target) {
    case 0x820d92d0: {   /* XDK 2099 device start (device, D3DPRESENT_PARAMETERS *): Kameo's 820ec830 allocates 0x5080 bytes (820ccd38), sets +0x5050 and calls
                          * it; non-zero is success, then the game keeps the device at 82766abc. The body stores the device through the holder word (820d9330),
                          * sets up the ring through Vd imports (820ce270), fills the state tables (820d8c88) and makes the back buffer and depth surface.
                          * Here the holder, the kit's state tables, the ring at the sink and the kit's own surfaces in the device's slots, as 82141aa8 leaves them */
        u32 dev = (u32)a->r[0];
        u64 own = 0;
        read_mode((u32)a->r[1], "XDK 2099 device start");
        wr32(rd32(XB_D3D_DEVICE_HOLDER), dev);
        xb_state_init(dev);
        wr32(dev + 0, sink_ring());
        wr32(dev + 4, sink_ring() + 0xF000u);
        wr32(dev + 8, sink_ring() + 0x8000u);
        wr32(dev + 0xc, 1);
        entry_draw(0x821c9660u, a, &own), wr32(dev + 0x30f8u, (u32)own);
        entry_draw(0x821c9620u, a, &own), wr32(dev + 0x3108u, (u32)own);
        wr32(rd32(dev + 0x30f8u), rd32(rd32(dev + 0x30f8u)) + 0x100000u);   /* two references, as 2417's (xb_d3d_old.h 82141aa8) */
        wr32(rd32(dev + 0x3108u), rd32(rd32(dev + 0x3108u)) + 0x100000u);
        {   /* The presentation set 820d8e60 makes: the front buffer texture at +0x3678 (820c7088) that Present (820d0048) resolves into and hands
             * to Swap, and its own colour and depth surfaces at +0x367c and +0x3674. Here a kit texture of the mode's size (xb_d3d_res.h 821cc0c8,
             * the front buffer format Mega Man 10's start-up asks for) and the kit's own surfaces, one more reference each */
            TcArgs m;
            memset(&m, 0, sizeof m);
            m.r[0] = s_mode.width, m.r[1] = s_mode.height, m.r[2] = 1, m.r[5] = 0x28280106u, m.r[7] = 3;
            entry_res(0x821cc0c8u, &m, &own), wr32(dev + 0x3678u, (u32)own);
            wr32(dev + 0x367cu, rd32(dev + 0x30f8u)), wr32(dev + 0x3674u, rd32(dev + 0x3108u));
            wr32(rd32(dev + 0x30f8u), rd32(rd32(dev + 0x30f8u)) + 0x80000u);
            wr32(rd32(dev + 0x3108u), rd32(rd32(dev + 0x3108u)) + 0x80000u);
        }
        *r3 = 1;
        return 1;
    }
    case 0x820cef88:     /* XDK 2099 DrawIndexedVertices(device, primitive type, base vertex, start index, index count): first stop the game's 820e5f48 after
                          * Start on the title. Unlike 2417's (82315500, r5 unread) the body keeps r5 as the base vertex at device +0x2d14 (VGT_INDX_OFFSET).
                          * The kit's DrawIndexedVertices (xb_d3d_draw.h 829fcfc0) with that base */
        s_fetch_dev = (u32)a->r[0];
        wr32((u32)a->r[0] + 0x2d14u, (u32)a->r[2]);
        return entry_draw(0x829fcfc0u, a, r3);
    case 0x820c89d0: {   /* XDK 2099 SetVertexDeclaration(device, declaration), 2417's (xb_d3d_old.h 8214a478) but for one the game filled itself
                          * from an FVF code (the game's 82265558: 820c7878 into device +0x3010), which stands in as the kit's own of the same elements */
        TcArgs b = *a;
        if (b.r[1] && !decl_find((u32)b.r[1])) b.r[1] = fvf_decl((u32)b.r[1]);
        return entry_old(0x8214a478u, &b, r3);
    }
    case 0x820ce1b8:     /* XDK 2099: wait until the GPU is done with a resource (resource): compares its fence word (+4) with the device's (+0x2888, +0x289c)
                          * and waits through 820cdd80. The host draws each call when it is made, so nothing is ever in flight */
        return state_only(target, a, r3, "XDK 2099 resource wait for the GPU (nothing in flight on the host)");
    case 0x820ce270:     /* XDK 2099 ring buffer set-up (device, block): Kameo's 820b1528 right after the device start, with two 6 MB physical buffers it
                          * allocated (8228a5b0); the body hands them to VdInitializeRingBuffer, VdEnableRingBufferRPtrWriteBack and
                          * VdSetSystemCommandBufferGpuIdentifierAddress. No GPU reads a ring here: the device's ring stays at the sink (820d92d0) */
        return state_only(target, a, r3, "XDK 2099 ring buffer set-up (the host has no GPU ring)");
    case 0x820c8810: {   /* XDK 2099: a vertex shader's fetch constants into the device (device, shader): the tail of SetVertexShader (820c8968), also called by
                          * the game's 820b7128 itself. The body counts the shader at +4, gives the old one at device +0x3294 back (820c8258), keeps the new one
                          * there and copies the fetch words of its 0x250-byte create block into the device (+0x480 on). The shaders are the kit's headers (the
                          * creates are mapped), so here the count and the word, then the kit's SetVertexShader (xb_d3d_draw.h 821cd248) */
        u32 dev = (u32)a->r[0], sh = (u32)a->r[1], old = rd32(dev + 0x3294u);
        if (sh) wr32(sh + 4, rd32(sh + 4) + 1);
        if (old) wr32(old + 4, rd32(old + 4) - 1);
        wr32(dev + 0x3294u, sh);
        return entry_draw(0x821cd248u, a, r3);
    }
    case 0x820c8b70: {   /* XDK 2099: the shader register split (device, -, vs, ps): the word kept at device +0x28a4, then a register packet and the
                          * ring's flush (820c4698) - the host has no GPU ring, so the word only */
        u32 dev = (u32)a->r[0], w = (u32)a->r[3];
        w = (w & ~0x7f00u) | (((u32)a->r[2] << 8) & 0x7f00u);
        w = ((w << 4) | (w >> 28)) & 0x0007fff0u & ~0x800u;
        wr32(dev + 0x28a4u, w ? w : 0x40400u);
        return state_only(target, a, r3, "XDK 2099 shader register split (the host has no GPU ring)");
    }
    default:
        return 0;
    }
}
