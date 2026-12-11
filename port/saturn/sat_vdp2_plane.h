/* VDP2 scroll-plane setup and texel fetch, included by sat_vdp2.c with its private state.
 * Nearest existing: sat_vdp2.c, where these helpers previously lived. */
static void nbg_setup(int n)
{
    Nbg *g = &g_n[n];
    u32 bgon = R(0x20), chctl = n < 2 ? R(0x28) : R(0x2a), pnc = R(0x30 + 2u * (u32)n), plsz = (R(0x3a) >> (2 * n)) & 3u;
    u32 mpofn = (R(0x3c) >> (4 * n)) & 7u, sh = n == 1 ? 8u : 0u;
    static const u8 prio_reg[4] = {0xf8, 0xf8, 0xfa, 0xfa};
    if (n == 0) cram_load(), spr_setup(); /* once a frame, with the first plane */
    if (n == 4) {
        sat_rbg0_setup(g);
        return;
    }
    memset(g, 0, sizeof *g);
    g->on = (bgon >> n) & 1;
    if (!g->on) return;
    g->maps = 2;
    g->tpon = (bgon >> (8 + n)) & 1;
    g->prio = (int)((R(prio_reg[n]) >> ((n & 1) ? 8 : 0)) & 7u);
    g->pn1w = (pnc >> 15) & 1;
    g->cnsm = (pnc >> 14) & 1;
    g->splt = (int)((pnc >> 5) & 7u);
    g->scn = (int)(pnc & 31u);
    g->plw = (plsz & 1u) ? 2 : 1;
    g->plh = (plsz & 2u) ? 2 : 1;
    if (n < 2) {
        g->charpx = (chctl >> sh) & 1u ? 16 : 8;
        g->bitmap = (int)((chctl >> (sh + 1)) & 1u);
        g->cc = (int)((chctl >> (sh + 4)) & 7u);
        g->bmw = ((chctl >> (sh + 2)) & 2u) ? 1024 : 512;
        g->bmh = ((chctl >> (sh + 2)) & 1u) ? 512 : 256;
        g->bmpal = (int)((R(0x2c) >> sh) & 7u) << 4;
    } else {
        g->charpx = (chctl >> (4 * (n - 2))) & 1u ? 16 : 8;
        g->cc = (int)((chctl >> (4 * (n - 2) + 1)) & 1u);
    }
    {
        u32 pagebytes = (u32)(g->charpx == 8 ? 4096 : 1024) * (g->pn1w ? 2u : 4u);
        u32 base = 0x40u + 4u * (u32)n;
        u32 ab = R(base), cd = R(base + 2u);
        u32 mp[4] = {ab & 0x3fu, (ab >> 8) & 0x3fu, cd & 0x3fu, (cd >> 8) & 0x3fu};
        for (int i = 0; i < 4; i++) g->map[i] = (((mpofn << 6) | mp[i]) * pagebytes) & 0x7ffffu;
        g->bmbase = (mpofn << 17) & 0x7ffffu;
    }
    if (n < 2) {
        u32 o = 0x70u + 0x10u * (u32)n;
        g->scx = ((R(o) & 0x7ffu) << 8) | (R(o + 2u) >> 8);
        g->scy = ((R(o + 4u) & 0x7ffu) << 8) | (R(o + 6u) >> 8);
        g->zx = ((R(o + 8u) & 7u) << 8) | (R(o + 10u) >> 8);
        g->zy = ((R(o + 12u) & 7u) << 8) | (R(o + 14u) >> 8);
    } else {
        g->scx = (R(0x90u + 4u * (u32)(n - 2)) & 0x7ffu) << 8;
        g->scy = (R(0x92u + 4u * (u32)(n - 2)) & 0x7ffu) << 8;
    }
    if (!g->zx) g->zx = 0x100;
    if (!g->zy) g->zy = 0x100;
    g->craoff = (int)((R(0xe4) >> (4 * n)) & 7u) << 8;
    g->ccen = (int)((g_ccctl >> n) & 1u);
    g->ccratio = (int)((R(n < 2 ? 0x108 : 0x10a) >> ((n & 1) ? 8 : 0)) & 31u);
    g->sfpr = (int)((R(0xea) >> (2 * n)) & 3u), g->sfcc = (int)((R(0xee) >> (2 * n)) & 3u);
    g->sfcode = (int)(((R(0x24) >> n) & 1u) ? R(0x26) >> 8 : R(0x26) & 0xffu);
    g->pnsf = (int)(((pnc >> 9) & 1u) | ((pnc >> 7) & 2u));
    if (n < 2) g->bmsf = (int)(((R(0x2c) >> (sh + 5)) & 1u) | ((R(0x2c) >> (sh + 3)) & 2u));
}

/* the dot at scroll-space (px, py): 1 and *rgb when it is opaque, and in *sf what the special functions read: bit 0 the
 * character's (or bitmap's) special priority bit SPR, bit 1 its special colour calculation bit SCC, bit 2 the dot's code is
 * one the special code (SFCODE) names, bit 3 the colour's MSB */
static int nbg_dot(Band *b, const Nbg *g, u32 px, u32 py, u32 *rgb, u32 *sf)
{
    u32 base, dot, idx, pal = 0, chsf = (u32)g->pnsf, cidx;
    int cx, cy;
    if (g->bitmap) {
        b->lt = sat_text_v2_bm >> (u32)(g - g_n) & 1u; /* clearer text: this bitmap has lettering (the map says where) */
        px &= (u32)g->bmw - 1u; /* every size here is a power of two: masks and shifts, not a divide per pixel per layer */
        py &= (u32)g->bmh - 1u;
        cx = (int)px;
        cy = (int)py;
        base = g->bmbase;
        pal = (u32)g->bmpal;
        chsf = (u32)g->bmsf;
        switch (g->cc) {
        case 0: dot = vb(base + (py * (u32)g->bmw + px) / 2u); dot = (px & 1u) ? dot & 15u : dot >> 4; break;
        case 1: dot = vb(base + py * (u32)g->bmw + px); break;
        case 2:
        case 3: dot = vw(base + (py * (u32)g->bmw + px) * 2u); break;
        default: dot = vl(base + (py * (u32)g->bmw + px) * 4u); break;
        }
    } else {
        u32 cs = (u32)g->charpx, csh = cs == 16u ? 4u : 3u, x, y, charnum, cellidx, cellbytes, cxx, cyy, key;
        int hf, vf, layer = (int)(g - g_n);
        px &= 512u * (u32)g->plw * (u32)g->maps - 1u;
        py &= 512u * (u32)g->plh * (u32)g->maps - 1u;
        key = (py >> csh) << 16 | (px >> csh);
        x = px & 511u;
        y = py & 511u;
        if (b->cell[layer].key != key) { /* a new cell: its name, and whether clearer text took it as lettering */
            SatV2Name nm;
            sat_v2_name_at(g, px, py, &nm);
            b->cell[layer].key = key, b->cell[layer].charnum = nm.charnum, b->cell[layer].pal = nm.pal, b->cell[layer].sf = nm.sf;
            b->cell[layer].hf = nm.hf, b->cell[layer].vf = nm.vf, b->cell[layer].tag = g_v2on ? sat_text_v2_tag(layer, nm.charnum, nm.pal, nm.hf, nm.vf) : 0u;
        }
        charnum = b->cell[layer].charnum, pal = b->cell[layer].pal, hf = b->cell[layer].hf, vf = b->cell[layer].vf, chsf = b->cell[layer].sf, b->lt = b->cell[layer].tag;
        cxx = x & (cs - 1u);
        cyy = y & (cs - 1u);
        if (hf) cxx = cs - 1u - cxx;
        if (vf) cyy = cs - 1u - cyy;
        cellidx = (cyy / 8u) * 2u + cxx / 8u;
        cellbytes = g->cc == 0 ? 32u : g->cc == 1 ? 64u : g->cc <= 3 ? 128u : 256u;
        base = charnum * 0x20u + (cs == 16u ? cellidx * cellbytes : 0u);
        cx = (int)(cxx & 7u);
        cy = (int)(cyy & 7u);
        switch (g->cc) {
        case 0: dot = vb(base + (u32)cy * 4u + (u32)cx / 2u); dot = (cx & 1) ? dot & 15u : dot >> 4; break;
        case 1: dot = vb(base + (u32)cy * 8u + (u32)cx); break;
        case 2:
        case 3: dot = vw(base + ((u32)cy * 8u + (u32)cx) * 2u); break;
        default: dot = vl(base + ((u32)cy * 8u + (u32)cx) * 4u); break;
        }
    }
    switch (g->cc) {
    case 0: if (dot == 0 && !g->tpon) return 0; idx = ((pal & 0x7fu) << 4) | dot; break;
    case 1: if (dot == 0 && !g->tpon) return 0; idx = ((pal & 0x70u) << 4) | dot; if (g == &g_n[1]) b->hist[(idx + (u32)g->craoff) & 0x7ffu]++; break;
    case 2: if ((dot & 0x7ffu) == 0 && !g->tpon) return 0; idx = dot & 0x7ffu; break;
    case 3: if (!(dot & 0x8000u) && !g->tpon) return 0; *rgb = sat_rgb555(dot); *sf = chsf | (dot >> 12 & 8u); return 1;
    default: if (!(dot & 0x80000000u) && !g->tpon) return 0; *rgb = ((dot & 0xffu) << 16) | (dot & 0xff00u) | ((dot >> 16) & 0xffu); *sf = chsf | (dot >> 28 & 8u); return 1;
    }
    cidx = (idx + (u32)g->craoff) & sat_cram_mask;
    *rgb = sat_cram[cidx];
    *sf = chsf | (((u32)g->sfcode >> ((dot >> 1) & 7u) & 1u) << 2) | ((u32)g_cram_msb[cidx] << 3);
    return 1;
}
