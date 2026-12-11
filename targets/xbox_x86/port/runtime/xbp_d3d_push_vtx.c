/* The Kelvin vertex array interface uses one physical address and format per
 * attribute. Assemble indices until END so strips and fans span DMA packets,
 * then reuse the D3D8 vertex shader and primitive submission paths. */
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "frame_capture.h"

enum {
    SET_COMPOSITE_MATRIX = 0x0680, SET_TRANSFORM_PROGRAM = 0x0B00, SET_TRANSFORM_CONSTANT = 0x0B80,
    SET_ARRAY_OFFSET = 0x1720, SET_ARRAY_FORMAT = 0x1760, SET_BEGIN_END = 0x17FC,
    ARRAY_ELEMENT16 = 0x1800, ARRAY_ELEMENT32 = 0x1808, DRAW_ARRAYS = 0x1810,
    SET_EXECUTION_MODE = 0x1E94, SET_PROGRAM_LOAD = 0x1E9C, SET_PROGRAM_START = 0x1EA0,
    SET_CONSTANT_LOAD = 0x1EA4, PROGRAM_MODE = 2, MAX_BATCH = 0x100000
};

static u32 s_offset[16], s_format[16], s_primitive, s_count, s_capacity;
static u32 s_mode, s_program_load, s_program_start, s_constant_load;
static u32 s_microcode[INSN_MAX][4];
static u32 *s_indices;
static XbpHv *s_vertices;
static f32x s_composite[16];
static int s_composite_set, s_invalid;

static int reserve(u32 count)
{
    u32 *indices;
    if (count <= s_capacity) return 1;
    if (count > MAX_BATCH) return 0;
    indices = (u32 *)realloc(s_indices, count * sizeof *indices);
    if (!indices) return 0;
    s_indices = indices;
    s_capacity = count;
    return 1;
}

static void append(u32 first, u32 count)
{
    if (!s_primitive || s_invalid) return;
    if (s_count + count > s_capacity && !reserve(s_count + count + 256u)) {
        s_invalid = 1;
        return;
    }
    for (u32 k = 0; k < count; k++) s_indices[s_count++] = first + k;
}

static int fetch_vertex(u32 index, f32x inputs[16][4])
{
    static const f32x default_value[4] = {0, 0, 0, 1}, default_color[4] = {1, 1, 1, 1};
    for (u32 entry = 0; entry < 16u; entry++) {
        u32 format = s_format[entry] & 0xFFu, size = xbp_vsh_type_bytes(format);
        u32 stride = s_format[entry] >> 8;
        u64 offset = s_offset[entry] + (u64)index * stride;
        const u8 *data;
        memcpy(inputs[entry], entry == 3u ? default_color : default_value, sizeof inputs[entry]);
        if (!(format >> 4) || !size) continue;
        if (offset >= XBP_RAM_SIZE || !(data = xbp_ram(XBP_KSEG | (u32)offset, size))) return 0;
        xbp_vsh_fetch(format, data, inputs[entry]);
    }
    return 1;
}

static void draw_batch(void)
{
    XbpVsh shader = {0};
    int program = (s_mode & 3u) == PROGRAM_MODE;
    f32x matrix[16];
    XbpHv *vertices;
    static u32 vertex_capacity;
    if (!s_count || s_invalid || !xbp_gpu_ready()) return;
    xbp_d3d_tss_sync();
    if (s_count > vertex_capacity) {
        vertices = (XbpHv *)realloc(s_vertices, s_count * sizeof *vertices);
        if (!vertices) return;
        s_vertices = vertices;
        vertex_capacity = s_count;
    }
    if (program) {
        for (u32 i = s_program_start; i < INSN_MAX; i++) {
            memcpy(shader.code[shader.n++], s_microcode[i], sizeof shader.code[0]);
            if (s_microcode[i][3] & 1u) break;
        }
        if (!shader.n) return;
    } else if (!s_composite_set) xbp_d3d_wvp(matrix);
    for (u32 k = 0; k < s_count; k++) {
        f32x inputs[16][4];
        if (!fetch_vertex(s_indices[k], inputs)) {
            if (g_fcap_on) xbp_fcap_skip("NV2A vertex array address outside RAM", 0);
            return;
        }
        xbp_vsh_push_vertex(program ? &shader : NULL, inputs, s_composite_set ? s_composite : matrix,
                            s_composite_set, &s_vertices[k]);
    }
    xbp_d3d_submit(s_primitive, s_vertices, s_count, NULL, s_count, program || s_composite_set);
}

int xbp_push_vertex_method(u32 method, u32 value)
{
    if (method >= SET_ARRAY_OFFSET && method < SET_ARRAY_FORMAT)
        s_offset[(method - SET_ARRAY_OFFSET) / 4u] = value & XBP_RAM_MASK;
    else if (method >= SET_ARRAY_FORMAT && method < SET_ARRAY_FORMAT + 64u)
        s_format[(method - SET_ARRAY_FORMAT) / 4u] = value;
    else if (method >= SET_COMPOSITE_MATRIX && method < SET_COMPOSITE_MATRIX + 64u) {
        memcpy(&s_composite[(method - SET_COMPOSITE_MATRIX) / 4u], &value, 4);
        s_composite_set = 1;
    } else if (method >= SET_TRANSFORM_PROGRAM && method < SET_TRANSFORM_CONSTANT) {
        if (s_program_load < INSN_MAX * 4u) {
            s_microcode[s_program_load / 4u][s_program_load % 4u] = value;
            s_program_load++;
        }
    } else if (method >= SET_TRANSFORM_CONSTANT && method < SET_TRANSFORM_CONSTANT + 128u) {
        if (s_constant_load < 192u * 4u) {
            u32 slot = s_constant_load / 4u, word = s_constant_load % 4u;
            memcpy(&g_xbp_vc[slot][word], &value, 4);
            xbp_block_mark_constant(slot);
            s_constant_load++;
        }
    } else switch (method) {
    case SET_BEGIN_END:
        if (!value) draw_batch();
        s_primitive = value;
        s_count = 0;
        s_invalid = 0;
        break;
    case ARRAY_ELEMENT16:
        append(value & 0xFFFFu, 1);
        append(value >> 16, 1);
        break;
    case ARRAY_ELEMENT32:
        append(value, 1);
        break;
    case DRAW_ARRAYS:
        append(value & 0x00FFFFFFu, (value >> 24) + 1u);
        break;
    case SET_EXECUTION_MODE: s_mode = value; break;
    case SET_PROGRAM_LOAD: s_program_load = value <= INSN_MAX ? value * 4u : INSN_MAX * 4u; break;
    case SET_PROGRAM_START: s_program_start = value; break;
    case SET_CONSTANT_LOAD: s_constant_load = value <= 192u ? value * 4u : 192u * 4u; break;
    default: return 0;
    }
    return 1;
}
