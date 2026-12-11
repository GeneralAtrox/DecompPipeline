/* Compact sparse indexed draws before running the CPU shader. The source
 * index can refer to a large shared vertex buffer even for a small draw. */
#ifndef XBP_D3D_VSH_INDEX_H
#define XBP_D3D_VSH_INDEX_H

static u32 s_index_generation[65536], s_generation;
static u16 s_index_slot[65536], s_input_vertex[65536];
static u16 *s_draw_indices;
static u32 s_index_capacity;

static u32 remap_vertices(const u16 *index, u32 count, u32 source_count)
{
    u32 unique = 0;
    if (count > s_index_capacity) {
        u16 *larger = (u16 *)realloc(s_draw_indices, (size_t)count * sizeof *larger);
        if (!larger) return 0;
        s_draw_indices = larger;
        s_index_capacity = count;
    }
    if (++s_generation == 0) {
        memset(s_index_generation, 0, sizeof s_index_generation);
        s_generation = 1;
    }
    for (u32 k = 0; k < count; k++) {
        u32 vertex = index[k];
        if (vertex >= source_count) return 0;
        if (s_index_generation[vertex] != s_generation) {
            s_index_generation[vertex] = s_generation;
            s_index_slot[vertex] = (u16)unique;
            s_input_vertex[unique++] = (u16)vertex;
        }
        s_draw_indices[k] = s_index_slot[vertex];
    }
    return unique;
}
#endif
