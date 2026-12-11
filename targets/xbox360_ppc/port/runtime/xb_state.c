/* The device's render and sampler states. The game sets them through two tables of pointers inside the device: 82093680 calls
 * device[0x40 + state](device, value) and 820936c0 calls device[0x1d4 + state](device, sampler, value), states being byte offsets.
 * The library's rows (image 824b0900 for render states, 824b0dc0 for sampler states) are get, set, default. The kit fills the tables
 * with its own methods, keeps the values and takes the defaults from those rows; a draw reads them from here. */
#include <stdlib.h>   /* getenv: XB_STATE_ROW_CACHE */
#include <string.h>
#include "xb.h"
#include "base.h"
#include "xb_game.h"

#ifndef XB_D3D_FETCH_OFFSET
#define XB_D3D_FETCH_OFFSET 0x480u
#endif

#define SS_ROWS XB_SS_ROWS
#define METHOD(cls, slot) (XB_XACT_BASE + (((u32)(cls) << 8 | (u32)(slot)) << 2))
/* The render states' get table follows the two set tables (0x1D4 + 20 * 4): Too Human's 829a72a8 reads device[0x224 + state](device) and sets the
 * state back only if it differs. A get method is its state's slot with this bit (every count is below 128). The sampler states' get table follows
 * it (0x224 + 101 * 4 = 0x3B8): Too Human's 829a7338 reads device[0x3b8 + state](device, sampler) the same way */
#define RS_GETS 0x224u
#define SS_GETS (RS_GETS + XB_RS_COUNT * 4u)
#define SS_SETS 0x1D4u
/* XB_D3D_STATES_2417 (xb_game.h, the address of the render state rows): XDK 2417 (Full Auto) has 97 render states, not 101, so its four tables sit at
 * 0x60 (render state sets), 0x1e4 (sampler sets), 0x234 (render state gets) and 0x3b8 (sampler gets), as the library's own device set-up
 * (82146150) fills them: device + 0x60 + state and device + 0x234 + state for each row, then each setter called with its default. With the sets at
 * 0x40 every state the game set went 8 rows off (alpha test on with the reference 0xffffffff and comparison 12, a stencil op 12), and no pixel drew.
 * Its rows, by their defaults and setters, are the later rows 0..56 (0..9 no-ops in both), then one of its own (57, four words at +0x2f5c), then the
 * later 57..95: its row 36 writes the back faces' stencil fail into RB_DEPTHCONTROL bits 23..25, as the later row 36 (state 144) does. The sampler
 * states are the later ones, in order */
#ifdef XB_D3D_STATES_2417
#define RS_ROWS XB_D3D_STATES_2417
#define RS_N 97u
#define RS_SETS 0x60u
#undef RS_GETS
#undef SS_SETS
#define SS_SETS (RS_SETS + RS_N * 4u)
#define RS_GETS 0x234u
#undef SS_GETS
#define SS_GETS (RS_GETS + RS_N * 4u)
static u32 rs_slot(u32 i) { return i < 57u ? i : i == 57u ? 100u : i - 1u; }   /* 57, which the later rows have not, kept in a slot no draw reads */
#else
#define RS_ROWS XB_RS_ROWS
#ifdef XB_D3D_STATES_3529
/* XDK 3529 has the first 97 render states in the later order. Its tables follow the ring fields and the device reference count. */
#define RS_N 97u
#define RS_SETS 0x38u
#undef SS_SETS
#define SS_SETS (RS_SETS + RS_N * 4u)
#undef RS_GETS
#define RS_GETS (SS_SETS + XB_SS_COUNT * 4u)
#undef SS_GETS
#define SS_GETS (RS_GETS + RS_N * 4u)
#else
#define RS_N XB_RS_COUNT
#define RS_SETS 0x40u
#endif
static u32 rs_slot(u32 i) { return i; }
#endif
#define GET 0x80u

static u32 s_rs[XB_RS_COUNT], s_ss[XB_SAMPLERS][XB_SS_COUNT];
static u8 s_rs_seen[XB_RS_COUNT], s_ss_seen[XB_SS_COUNT];
static u32 s_blend_word;
static int s_blend_packed;
/* What the game's getters see: the device's copy the library keeps, which every setter the game calls changes when it is called, kept or
 * not. A command buffer's setters are made again later on the render thread, where they change only what draws see (s_rs). With one
 * set for both, Too Human's 829a72a8, which sets a state only if the getter says it differs, would read the other buffer's replay */
static u32 s_rs_cpu[XB_RS_COUNT], s_ss_cpu[XB_SAMPLERS][XB_SS_COUNT];
static __declspec(thread) int t_replay;

void xb_state_replaying(int on) { t_replay = on; }

/* The library's setters for render states 40, 44 and 48 keep the device's depth-control word, its own copy of 40 and a dirty bit; the kit's
 * methods do the same, so the game's inline code that saves, changes and restores the word (its depth-only pre-pass) and the draws, which read
 * the word (xb_gpu_draw.h depth_for_draw), see what the console's would. 8274c8c8 keeps z enable off with no depth surface bound (device
 * + XB_DEV_DEPTH_SURFACE); the kit does not: it binds its own depth target, and the slot is written only by calls the kit sees */
static void depth_word(u32 slot, const TcArgs *a)
{
#ifdef XB_DEV_DEPTHCONTROL
    u32 dev = (u32)a->r[0], v = (u32)a->r[1], w;
    if (!dev || (slot != 10 && slot != 11 && slot != 12 && slot != 27)) return;
    w = rd32(dev + XB_DEV_DEPTHCONTROL);
    if (slot == 10) w = (w & ~2u) | (v ? 2u : 0u), wr32(dev + XB_DEV_ZENABLE, v);
    else if (slot == 11) w = (w & ~0x70u) | (v & 7u) << 4;
    else if (slot == 12) w = (w & ~4u) | (v ? 4u : 0u);
    else w = (w & ~1u) | (v != 0);
    wr32(dev + XB_DEV_DEPTHCONTROL, w);
    wr32(dev + 0x10, rd32(dev + 0x10) | XB_DEV_DIRTY_DEPTH);
#else
    (void)slot, (void)a;
#endif
}

/* The same for the colour write masks (212..224), the colour control (96 alpha test, 104 its comparison, 336 alpha to coverage, 340 its offsets) and
 * the mode control (52 fill modes, 56 cull mode), as the library's setters keep them (xb_game.h). The masks' rule for an unbound target (its bits
 * written 0) is not kept, for the reason the depth word's surface rule is not. The dirty bits are the 64-bit word at +0x10, as the library's ld/std */
static void dev_dirty(u32 dev, unsigned long long bits)
{
    unsigned long long d = (unsigned long long)rd32(dev + 0x10) << 32 | rd32(dev + 0x14);
    d |= bits;
    wr32(dev + 0x10, (u32)(d >> 32)), wr32(dev + 0x14, (u32)d);
}

#ifdef XB_D3D_STATES_3529
static void blend_words_3529(u32 dev, u32 slot, u32 value)
{
    static const u8 shifts[] = {0, 8, 5, 16, 24, 21};
    u32 flags = rd32(dev + 0x2d3cu), fields = rd32(dev + 0x2d38u);
    if (slot == 15 || slot == 16) {
        const unsigned shift = 46u - slot;
        flags = (flags & ~(1u << shift)) | ((value & 1u) << shift);
        wr32(dev + 0x2d3cu, flags);
    } else {
        const u32 mask = slot == 20 || slot == 23 ? 7u : 31u;
        const unsigned shift = shifts[slot - 18];
        fields = (fields & ~(mask << shift)) | ((value & mask) << shift);
        wr32(dev + 0x2d38u, fields);
    }
    if (!(flags & 0x80000000u)) fields = 0x00010001u;
    else if (!(flags & 0x40000000u)) {
        fields &= 0xffffu;
        /* In the alpha factors the SDK maps SRC_ALPHA_SAT to ONE. */
        const u32 alpha = (fields & ~0x1010u) | ((fields & 0x1010u) >> 4);
        fields |= alpha << 16;
    }
    wr32(dev + 0x28b8u, fields);
    wr32(dev + 0x28d8u, fields);
    wr32(dev + 0x28dcu, fields);
    wr32(dev + 0x28e0u, fields);
    dev_dirty(dev, 0x407u);
}
#endif

static void dev_words_set(u32 dev, u32 slot, u32 v)
{
#ifdef XB_D3D_STATES_3529
    if (dev && (slot == 15 || slot == 16 || (slot >= 18 && slot <= 23))) blend_words_3529(dev, slot, v);
    if (slot == 76 && dev) {
        wr32(dev + 0x28ccu, v ? 0x43fu : 0x400u);
        wr32(dev + 0x28c4u, (rd32(dev + 0x28c4u) & ~0x10000u) | (v ? 0u : 0x10000u));
        dev_dirty(dev, 0xa0u);
    }
#endif
#ifdef XB_DEV_COLORMASK
    u32 w;
    if (!dev) return;
    if (slot >= 53 && slot <= 56) {
        unsigned k = slot - 53;
        wr32(dev + XB_DEV_COLORMASK_COPY + 4 * k, v);
        w = rd32(dev + XB_DEV_COLORMASK);
        wr32(dev + XB_DEV_COLORMASK, (w & ~(15u << 4 * k)) | (v & 15u) << 4 * k);
        dev_dirty(dev, 1ull << 37);
    } else if (slot == 24 || slot == 26 || slot == 84 || slot == 85) {
        w = rd32(dev + XB_DEV_COLORCONTROL);
        if (slot == 24) w = (w & ~8u) | (v & 1u) << 3;
        else if (slot == 26) w = (w & ~7u) | (v & 7u);
        else if (slot == 84) w = (w & ~16u) | (v & 1u) << 4;
        else w = (w & 0x00ffffffu) | (v & 255u) << 24;
        wr32(dev + XB_DEV_COLORCONTROL, w);
        dev_dirty(dev, slot == 24 ? 0x40200ull : 0x200ull);
    } else if (slot == 13 || slot == 14) {
        w = rd32(dev + XB_DEV_MODECONTROL);
        w = slot == 14 ? (w & ~7u) | (v & 7u) : (w & ~0x7f8u) | (v & 255u) << 3;
        wr32(dev + XB_DEV_MODECONTROL, w);
        dev_dirty(dev, 0x40ull);
    }
#else
    (void)dev, (void)slot, (void)v;
#endif
}

static void dev_words(u32 slot, const TcArgs *a) { dev_words_set((u32)a->r[0], slot, (u32)a->r[1]); }

/* The library's blend-enable setter (8274c238, render state 60) keeps the value in the top bit of device + 0x2e4c, and Too Human reads
 * that field itself: its 8299a790 saves it before a material's draw and sets blend enable back to it afterwards. Left at 0, every
 * material draw switched blending off for the next one and the text's glyphs drew as boxes. The kit's method keeps the bit as the
 * library's would */
static void blend_bit(u32 slot, const TcArgs *a)
{
#ifdef XB_D3D_STATES_3529
    (void)slot;
    (void)a;
#else
    u32 dev = (u32)a->r[0];
    if (slot == 15 && dev) wr32(dev + 0x2e4c, (rd32(dev + 0x2e4c) & 0x7fffffffu) | ((u32)a->r[1] & 1u) << 31);
#endif
}

void xb_state_init(u32 device)
{
    unsigned i, k;
    s_blend_packed = 0;
    memset(s_rs, 0, sizeof s_rs), memset(s_rs_cpu, 0, sizeof s_rs_cpu); /* zero states absent from this SDK */
    for (i = 0; i < RS_N; i++) {
        u32 s = rs_slot(i);
        wr32(device + RS_SETS + i * 4, METHOD(XB_CLASS_RS, s));
        wr32(device + RS_GETS + i * 4, METHOD(XB_CLASS_RS, s | GET));
        if (RS_ROWS) s_rs[s] = s_rs_cpu[s] = rd32(RS_ROWS + i * 12 + 8);
    }
    for (i = 0; i < XB_RS_COUNT; i++) dev_words_set(device, i, s_rs[i]);   /* the words start as the states' defaults say, as the library's device starts them */
    for (i = 0; i < XB_SS_COUNT; i++) {
        wr32(device + SS_SETS + i * 4, METHOD(XB_CLASS_SS, i));
        wr32(device + SS_GETS + i * 4, METHOD(XB_CLASS_SS, i | GET));
        for (k = 0; k < XB_SAMPLERS; k++) s_ss[k][i] = s_ss_cpu[k][i] = SS_ROWS ? rd32(SS_ROWS + i * 12 + 8) : 0u;
    }
}

/* XB_STATE_ROW_CACHE (on by default; =0 the rows read each call, as before): which row of the library's tables a function is, kept by its address.
 * The rows are the image's read-only tables; each call read up to 2 x (101 + 20) of their words to find it, and most calls are no row at all
 * (xb_state_row_call, 2.9 ms of a 63 ms gameplay frame on MAGNUS, 2026-11-15). The answer: 0 none, else 0x1000 | sampler 0x200 | get 0x100 | the
 * row. XB_STATE_ROW_CACHE_CHECK=1 reads the rows again for every kept answer and counts disagreements, logged at the first and every 2^20 asks */
static u32 row_scan(u32 fn)
{
    unsigned i;
#ifdef XB_D3D_STATES_2417
    /* Rows 0..9 share placeholder functions with unrelated guest calls. */
    const unsigned first = 10;
#else
    const unsigned first = 0;
#endif
    for (i = first; RS_ROWS && i < RS_N; i++)
        if (rd32(RS_ROWS + i * 12 + 4) == fn) return 0x1000u | rs_slot(i);
        else if (rd32(RS_ROWS + i * 12) == fn) return 0x1100u | rs_slot(i);
    for (i = 0; SS_ROWS && i < XB_SS_COUNT; i++)
        if (rd32(SS_ROWS + i * 12 + 4) == fn) return 0x1200u | i;
        else if (rd32(SS_ROWS + i * 12) == fn) return 0x1300u | i;
    return 0;
}

static int row_cache_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_STATE_ROW_CACHE"); on = !(e && e[0] == '0'); }
    return on;
}

static int row_check_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_STATE_ROW_CACHE_CHECK"); on = e && e[0] == '1'; }
    return on;
}

static volatile long long s_row_cache[2048];   /* address << 32 | answer + 1; 0 an empty slot */
static long long s_row_asks, s_row_bad;

static u32 row_of(u32 fn)
{
    unsigned h = (fn * 2654435761u) >> 21, k;
    u32 r;
    if (!row_cache_on()) return row_scan(fn);
    for (k = 0; k < 8; k++) {
        long long e = s_row_cache[(h + k) & 2047u];
        if (!e) break;
        if ((u32)((unsigned long long)e >> 32) == fn) {
            r = (u32)e - 1u;
            if (row_check_on()) {
                long long n = _InterlockedIncrement64(&s_row_asks);
                if (row_scan(fn) != r && _InterlockedIncrement64(&s_row_bad) == 1) port_log("state row check (XB_STATE_ROW_CACHE_CHECK): %08x kept as %x, the rows say %x\n", fn, r, row_scan(fn));
                if (!(n & 0xfffff)) port_log("state row check (XB_STATE_ROW_CACHE_CHECK): %lld kept answers, %lld differ from the rows\n", n, s_row_bad);
            }
            return r;
        }
    }
    r = row_scan(fn);
    if (k < 8) _InterlockedCompareExchange64(&s_row_cache[(h + k) & 2047u], (long long)((unsigned long long)fn << 32 | (r + 1u)), 0);   /* lost to another thread: asked again */
    return r;
}

/* The kit's method for a state call: its own method by address, a row's set or get function by the rows, or 0 */
static u32 state_method(u32 target, u32 entry)
{
    u32 r;
    if (target >= METHOD(XB_CLASS_RS, 0) && target < XB_XACT_BASE + 0x2000) return target;
    r = row_of(entry);
    return r && !(r & 0x100u) ? METHOD(r & 0x200u ? XB_CLASS_SS : XB_CLASS_RS, r & 0xffu) : 0;
}

static void ss_fetch_word(u32 dev, u32 sampler, u32 slot, u32 value);

void xb_state_recorded(u32 target, u32 entry, const TcArgs *a)
{
    u32 m = state_method(target, entry), slot;
    if (!m) return;
    m = (m - XB_XACT_BASE) >> 2, slot = m & 255;
    if (slot & GET) return;
    if (m >> 8 == XB_CLASS_SS) { if ((u32)a->r[1] < XB_SAMPLERS && slot < XB_SS_COUNT) s_ss_cpu[(u32)a->r[1]][slot] = (u32)a->r[2], ss_fetch_word((u32)a->r[0], (u32)a->r[1], slot, (u32)a->r[2]); }
    else if (slot < XB_RS_COUNT) s_rs_cpu[slot] = (u32)a->r[1], blend_bit(slot, a), depth_word(slot, a), dev_words(slot, a);
}

void xb_blend_packed(u32 value)
{
    s_blend_word = value;
    s_blend_packed = 1;
}

u32 xb_rs(unsigned state)
{
    /* A packed blend setter updates the effective render target state, leaving the
     * ordinary D3D render states (and their getters) alone. ONE/ZERO/ADD copies. */
    if (s_blend_packed) {
        switch (state) {
        case 60: return (s_blend_word & 0x1fff1fffu) != 0x00010001u;
        case 64: return 1;
        case 72: return s_blend_word & 31u;
        case 76: return (s_blend_word >> 8) & 31u;
        case 80: return (s_blend_word >> 5) & 7u;
        case 84: return (s_blend_word >> 16) & 31u;
        case 88: return (s_blend_word >> 24) & 31u;
        case 92: return (s_blend_word >> 21) & 7u;
        }
    }
    return s_rs[state / 4];
}
u32 xb_ss(unsigned sampler, unsigned state) { return s_ss[sampler][state / 4]; }

void xb_ss_set(unsigned sampler, unsigned slot, u32 value)
{
    if (sampler >= XB_SAMPLERS || slot >= XB_SS_COUNT) xb_stop("d3d_state", "a sampler state past the tables", sampler << 8 | slot);
    if (!s_ss_seen[slot]) port_log("d3d sampler state %u first set to %x\n", slot * 4, value);
    s_ss_seen[slot] = 1;
    s_ss[sampler][slot] = value;
    if (!t_replay) s_ss_cpu[sampler][slot] = value;
}

/* A row's own set function called directly, not through the device's table: Too Human's 829a5600 calls render states 15, 76 and 77 and sampler
 * states 4, 5 and 7 so. The kit's method for that row takes it, so a draw sees the value either way. A get row goes the same way */
int xb_state_row_call(u32 target, const TcArgs *a, u64 *r3)
{
    u32 r = row_of(target);
    return r ? xb_state_call(METHOD(r & 0x200u ? XB_CLASS_SS : XB_CLASS_RS, (r & 0xffu) | (r & 0x100u ? GET : 0u)), a, r3) : 0;
}

/* XB_SS_FETCH_WORD (on by default; =0 the old path): a sampler's address states (0 u, 4 v, 8 w) also go into the clamp bits (10..12, 13..15,
 * 16..18) of that slot's fetch constant word 0 in the device (+0x480, 24 bytes a slot), as the library's own setters do; the kit's methods take
 * the call, so the device kept whatever clamp the texture's header gave. Too Human's final copy (pixel shader fdb5892c) sets clamp (sampler states
 * u, v = 2) and its fetch word stayed 8a000002 (wrap) where Xenia's fetch constant holds 8a004802 (th_drawdiff, intro, 2026-11-15) */
static int ss_fetch_word_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_SS_FETCH_WORD"); on = !(e && e[0] == '0' && !e[1]); }
    return on;
}

static void ss_fetch_word(u32 dev, u32 sampler, u32 slot, u32 value)
{
    u32 at, w, sh;
    if (!ss_fetch_word_on() || !dev || slot > 2 || sampler >= 16 || value > 7) return;
    at = dev + XB_D3D_FETCH_OFFSET + 24u * sampler, sh = 10 + 3 * slot;
    w = rd32(at);
    wr32(at, (w & ~(7u << sh)) | value << sh);
}

/* What a call is to the states, for a command buffer that records (xb_d3d_cb.h): 0 none, 1 a setter, 2 a getter. The kit's own methods
 * by their slot, the game's entries by the rows */
int xb_state_kind(u32 target, u32 entry)
{
    u32 r;
    if (target >= METHOD(XB_CLASS_RS, 0) && target < XB_XACT_BASE + 0x2000) return (((target - XB_XACT_BASE) >> 2) & GET) ? 2 : 1;
    r = row_of(entry);
    return !r ? 0 : r & 0x100u ? 2 : 1;
}

int xb_state_call(u32 target, const TcArgs *a, u64 *r3)
{
    u32 m = (target - XB_XACT_BASE) >> 2, slot = m & 255;
    if (m >> 8 == XB_CLASS_RS && (slot & GET)) {
        if ((slot & ~GET) >= XB_RS_COUNT) xb_stop("d3d_state", "a render state past the table", slot);
        *r3 = s_rs_cpu[slot & ~GET];
        return 1;
    }
    if (m >> 8 == XB_CLASS_SS && (slot & GET)) {
        if ((u32)a->r[1] >= XB_SAMPLERS || (slot & ~GET) >= XB_SS_COUNT) xb_stop("d3d_state", "a sampler state past the tables", (u32)a->r[1] << 8 | slot);
        *r3 = s_ss_cpu[(u32)a->r[1]][slot & ~GET];
        return 1;
    }
    if (m >> 8 == XB_CLASS_SS) {
        xb_ss_set((u32)a->r[1], slot, (u32)a->r[2]);
        if (!t_replay) ss_fetch_word((u32)a->r[0], (u32)a->r[1], slot, (u32)a->r[2]);
    } else {
        if (slot >= XB_RS_COUNT) xb_stop("d3d_state", "a render state past the table", slot);
        if (!s_rs_seen[slot]) port_log("d3d render state %u first set to %x\n", slot * 4, (u32)a->r[1]);
        s_rs_seen[slot] = 1;
        s_rs[slot] = (u32)a->r[1];
        /* A blend enable or separate-alpha setter regenerates the control word.
         * Individual factors and operations do so only while their state is active. */
        if (slot == 15 || slot == 16 || (s_rs[15] && slot >= 18 && slot <= 23 && (slot < 21 || s_rs[16])))
            s_blend_packed = 0;
        if (!t_replay) s_rs_cpu[slot] = (u32)a->r[1], blend_bit(slot, a), depth_word(slot, a), dev_words(slot, a);
    }
    *r3 = 0;
    return 1;
}
