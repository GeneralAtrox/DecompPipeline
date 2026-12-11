/* D3D8 state blocks record the supported device state a title sets between
 * Begin and End, or capture all supported state in the requested category. */
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"

#define INVALID_CALL 0x8876086Cu
#define OUT_OF_MEMORY 0x8007000Eu

typedef struct BlockState {
    XbpD3d device;
    f32x constants[192][4];
} BlockState;

typedef struct StateBlock {
    BlockState values;
    u8 mask[sizeof(BlockState)];
    u32 token;
    struct StateBlock *next;
} StateBlock;

static StateBlock *s_blocks;
static u8 s_record_mask[sizeof(BlockState)];
static u32 s_token;
static int s_recording;

void xbp_block_sync_recording(void)
{
    /* LTCG inlines BeginStateBlock, including its CDevice recording bit. */
    if (!s_recording && g_xd.device && (rd32(g_xd.device + 8u) & 0x20u)) {
        memset(s_record_mask, 0, sizeof s_record_mask);
        s_recording = 1;
    }
}

void xbp_block_mark(const void *field, size_t size)
{
    if (s_recording) {
        size_t offset = (size_t)((const u8 *)field - (const u8 *)&g_xd);
        memset(s_record_mask + offset, 1, size);
    }
}

void xbp_block_mark_constant(u32 at)
{
    if (s_recording)
        memset(s_record_mask + offsetof(BlockState, constants) + at * sizeof g_xbp_vc[0], 1, sizeof g_xbp_vc[0]);
}

#define MARK(mask, member) memset((mask) + offsetof(BlockState, device.member), 1, sizeof g_xd.member)

static void select_state(u8 *mask, u32 type)
{
    if (type != 3u) {
        MARK(mask, tex); MARK(mask, pal); MARK(mask, tss); MARK(mask, tfactor); MARK(mask, pshader); MARK(mask, fog);
        MARK(mask, ps_const); MARK(mask, ps_written);
        MARK(mask, zenable); MARK(mask, fill); MARK(mask, stencil); MARK(mask, simple);
    }
    if (type != 2u) {
        MARK(mask, stream); MARK(mask, stride); MARK(mask, ib); MARK(mask, base_vertex);
        MARK(mask, xf); MARK(mask, vp); MARK(mask, vshader); MARK(mask, cull); MARK(mask, front);
        MARK(mask, constant_mode);
        memset(mask + offsetof(BlockState, constants), 1, sizeof g_xbp_vc);
    }
}

static void copy_masked(void *dest, const void *src, const u8 *mask, size_t size)
{
    u8 *d = dest;
    const u8 *s = src;
    for (size_t i = 0; i < size; i++)
        if (mask[i]) d[i] = s[i];
}

static void transfer(StateBlock *block, int apply)
{
    const u8 *constants = block->mask + offsetof(BlockState, constants);
    xbp_d3d_tss_sync();
    if (apply) {
        copy_masked(&g_xd, &block->values.device, block->mask, sizeof g_xd);
        if (g_xd.tss_guest) {
            u8 *table = xbp_ram(g_xd.tss_guest, sizeof g_xd.tss);
            if (table) copy_masked(table, g_xd.tss, block->mask + offsetof(BlockState, device.tss), sizeof g_xd.tss);
        }
        copy_masked(g_xbp_vc, block->values.constants, constants, sizeof g_xbp_vc);
        if (block->mask[offsetof(BlockState, device.ib)]) xbp_d3d_sync_indices();
    } else {
        copy_masked(&block->values.device, &g_xd, block->mask, sizeof g_xd);
        copy_masked(block->values.constants, g_xbp_vc, constants, sizeof g_xbp_vc);
    }
}

static u32 create(u32 type, u32 out)
{
    StateBlock *block;
    if (!out || !xbp_ram(out, 4u)) return INVALID_CALL;
    block = (StateBlock *)calloc(1, sizeof *block);
    if (!block) return OUT_OF_MEMORY;
    if (type) select_state(block->mask, type);
    else memcpy(block->mask, s_record_mask, sizeof block->mask);
    transfer(block, 0);
    block->token = ++s_token;
    block->next = s_blocks;
    s_blocks = block;
    wr32(out, block->token);
    return 0;
}

int xbp_block_call(const char *name, XbCpu *c, u32 *ret)
{
    StateBlock **at;
    u32 token;
    int apply, capture, remove;
    if (!strcmp(name, "D3D::ClearStateBlockFlags")) {
        memset(s_record_mask, 0, sizeof s_record_mask);
        return *ret = 0, 1;
    }
    if (!strcmp(name, "D3DDevice_BeginStateBlock")) {
        if (s_recording) return *ret = INVALID_CALL, 1;
        memset(s_record_mask, 0, sizeof s_record_mask);
        s_recording = 1;
        if (g_xd.device) wr32(g_xd.device + 8u, rd32(g_xd.device + 8u) | 0x20u);
        return *ret = 0, 1;
    }
    if (!strcmp(name, "D3DDevice_EndStateBlock")) {
        if (g_xd.device) wr32(g_xd.device + 8u, rd32(g_xd.device + 8u) & ~0x20u);
        s_recording = 0;
        *ret = create(0, D3A(0));
        memset(s_record_mask, 0, sizeof s_record_mask);
        return 1;
    }
    if (!strcmp(name, "D3DDevice_CreateStateBlock")) {
        u32 type = D3A(0);
        return *ret = type >= 1u && type <= 3u && !s_recording ? create(type, D3A(1)) : INVALID_CALL, 1;
    }
    apply = !strcmp(name, "D3DDevice_ApplyStateBlock");
    capture = !strcmp(name, "D3DDevice_CaptureStateBlock");
    remove = !strcmp(name, "D3DDevice_DeleteStateBlock");
    if (!apply && !capture && !remove) return -1;
    token = D3A(0);
    at = &s_blocks;
    while (*at && (*at)->token != token) at = &(*at)->next;
    if (!*at || s_recording) return *ret = INVALID_CALL, 1;
    if (remove) {
        StateBlock *block = *at;
        *at = block->next;
        free(block);
    } else transfer(*at, apply);
    return *ret = 0, 1;
}
