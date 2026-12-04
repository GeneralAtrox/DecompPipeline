/* PAL startup mesh animation. All spatial values and angles use 16.16 fixed point.
   The six motion channels, the vertex morph and the camera have independent timing. */
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "pal.h"
#include "scene.h"

enum { NODES = 226, ONE = 65536 };
typedef struct {
    int id, parent, kind, depth_bias, split, brake, stop, morph;
    int pose[6], rate[2][12], vertex[4][3], dv[4][3], normal[4][3], dn[4][2];
} Node;
typedef struct {
    int m[3][4];
} Matrix;
typedef struct {
    int xy[8], depth;
    u16 color, map, order;
} Quad;

static struct {
    Node nodes[NODES];
    int follow, rest_y, arctan[257], sine[1024], y[101], z[101];
    s16 yaw[101], roll[101];
    u16 solid[128], textured[128], color[92], texels[1344];
} seed;
static Node nodes[NODES];
static int ease[NODES], material[NODES];
static Matrix world[NODES];
static Quad quads[NODES * 6];
static int count, clock_step, ready;
static const int decay[] = {65536, 52428, 41943, 33554, 26843, 21474, 17179, 13743, 10995,
                            8796,  7036,  5629,  4503,  3602,  2882,  2305,  0};

int pal_intro_load(const u8 *data, size_t size)
{
    if (size != sizeof seed)
        return 0;
    memcpy(&seed, data, size);
    if ((unsigned)seed.follow >= NODES)
        return 0;
    for (int i = 0; i < NODES; ++i)
        if (seed.nodes[i].parent >= i || seed.nodes[i].parent < -1)
            return 0;
    for (int i = 0; i < 128; ++i)
        if (seed.solid[i] >= 92 || seed.textured[i] >= 92)
            return 0;
    clock_step = -1;
    ready = 1;
    return 1;
}
static int mul(int x, int y) { return (int)(((int64_t)x * y) >> 16); }
static int dot(const int *a, const int *b)
{
    return (int)(((int64_t)a[0] * b[0] + (int64_t)a[1] * b[1] + (int64_t)a[2] * b[2]) >> 16);
}
static void rotate(Matrix *m, int axis, int angle)
{
    int a = (axis + 1) % 3, b = (axis + 2) % 3, t = (angle >> 16) & 1023;
    int s = seed.sine[t], c = seed.sine[(t + 256) & 1023];
    for (int j = 0; j < 3; ++j) {
        int x = m->m[j][a], y = m->m[j][b];
        m->m[j][a] = (int)(((int64_t)x * c + (int64_t)y * s) >> 16);
        m->m[j][b] = (int)(((int64_t)y * c - (int64_t)x * s) >> 16);
    }
}
static void translate(Matrix *m, const int *v)
{
    for (int i = 0; i < 3; ++i)
        m->m[i][3] += dot(m->m[i], v);
}
static void advance(Node *n, int i, int timer)
{
    int *r = n->rate[timer >= n->split];
    int k = ease[i];
    for (int j = 0; j < 6; ++j) {
        r[j] += r[j + 6];
        n->pose[j] -= k ? mul(decay[k], r[j]) : r[j];
    }
    if (k || timer < n->brake) {
        ease[i] = k + 1;
        if (ease[i] > 16 || (k && timer <= 1 - n->stop))
            ease[i] = 16;
    }
    if (timer >= n->morph && timer < n->morph + 16) {
        for (int j = 0; j < 4; ++j) {
            for (int a = 0; a < 3; ++a)
                n->vertex[j][a] -= n->dv[j][a];
            for (int a = 0; a < 2; ++a)
                n->normal[j][a] -= n->dn[j][a];
        }
        ++material[i];
    }
}
static void faces(const Node *n, const Matrix *m, int i, const int *light)
{
    static const int indices[][4] = {{0, 1, 2, 3}, {4, 7, 6, 5}, {0, 4, 5, 1},
                                     {2, 6, 7, 3}, {1, 5, 6, 2}, {0, 3, 7, 4}};
    static const int origin[] = {0, 4, 0, 2, 1, 0};
    static const int depth_pair[][2] = {{1, 3}, {5, 7}, {1, 4}, {2, 7}, {1, 6}, {3, 4}};
    int screen[8][2], camera[8][3], normal[3];
    for (int v = 0; v < 8; ++v) {
        int point[3];
        memcpy(point, n->vertex[v & 3], sizeof point);
        if (v >= 4)
            point[2] = -point[2];
        for (int a = 0; a < 3; ++a)
            camera[v][a] = dot(m->m[a], point) + m->m[a][3];
        int z = camera[v][2];
        if (z < 0 && n->depth_bias)
            camera[v][2] = z += z >> 3;
        for (int a = 0; a < 2; ++a) {
            int64_t numerator = (int64_t)camera[v][a] * 192;
            /* Keep quarter-pixel positions until the target resolution is known. */
            double projected = z ? (double)(numerator * INTRO_HD_SCALE) / z : 16384.0;
            screen[v][a] = (int)floor(fmax(-16384.0, fmin(16384.0, projected)));
        }
    }
    for (int face = 0; face < 6; ++face) {
        for (int a = 0; a < 3; ++a)
            normal[a] = face < 2 ? (face ? m->m[a][2] : -m->m[a][2]) : dot(m->m[a], n->normal[face - 2]);
        if (dot(camera[origin[face]], normal) >= 0)
            continue;
        int depth = (camera[depth_pair[face][0]][2] + camera[depth_pair[face][1]][2]) / 2;
        if (depth <= 9030)
            continue;
        Quad *q = &quads[count];
        int clipped = 0;
        for (int j = 0; j < 4; ++j) {
            const int *v = screen[indices[face][j]];
            if (v[0] < -219 * INTRO_HD_SCALE || v[0] >= 220 * INTRO_HD_SCALE ||
                v[1] < -187 * INTRO_HD_SCALE || v[1] >= 188 * INTRO_HD_SCALE)
                clipped = 1;
            q->xy[j * 2] = v[0] + 163 * INTRO_HD_SCALE;
            q->xy[j * 2 + 1] = v[1] + 123 * INTRO_HD_SCALE;
        }
        if (clipped)
            continue;
        int shade = (ONE + dot(normal, light)) >> 10;
        shade = shade < 0 ? 0 : shade > 127 ? 127 : shade;
        q->map = face < 2 ? (u16)(material[i] >> 1) : 0;
        q->color = seed.color[(face < 2 ? seed.textured : seed.solid)[shade]];
        q->depth = depth;
        q->order = (u16)count;
        ++count;
    }
}
static int by_depth(const void *pa, const void *pb)
{
    const Quad *a = pa, *b = pb;
    if (a->depth != b->depth)
        return a->depth < b->depth ? 1 : -1;
    return a->order - b->order;
}
static void step(int index)
{
    int timer = 98 - index, key = index > 100 ? 100 : index;
    int target_y = nodes[seed.follow].pose[1] - seed.rest_y;
    Matrix camera = {{{ONE, 0, 0, 0}, {0, ONE, 0, 0}, {0, 0, ONE, 0}}};
    int distance = 20 * ONE, rise = abs(target_y);
    int pitch = rise <= distance ? seed.arctan[rise / (20 * 256)]
                                 : 256 * ONE - seed.arctan[(int)((int64_t)distance * 256 / rise)];
    if (target_y < 0)
        pitch = -pitch;
    rotate(&camera, 0, pitch);
    rotate(&camera, 1, seed.yaw[key] * ONE);
    rotate(&camera, 2, seed.roll[key] * ONE);
    int translation[] = {-265216, seed.y[key] - 414112, seed.z[key] + 271994};
    translate(&camera, translation);
    int light[3] = {37837, 37837, -37837};
    if (timer <= 47) {
        int theta = ((47 - timer - 24) * 0x55555 >> 16) & 1023;
        float s = (float)seed.sine[theta], c = (float)seed.sine[(theta + 256) & 1023];
        float scale = ONE / sqrtf(2 * s * s + c * c);
        light[0] = light[1] = -(int)(s * scale);
        light[2] = -(int)(c * scale);
    }
    count = 0;
    for (int i = 0; i < NODES; ++i) {
        Node *n = nodes + i;
        Matrix *m = world + i;
        *m = n->parent < 0 ? camera : world[n->parent];
        int d[3];
        for (int j = 0; j < 3; ++j)
            d[j] = n->pose[j] - (n->kind == 0 && n->parent >= 0 ? nodes[n->parent].pose[j] : 0);
        translate(m, d);
        for (int j = 0; j < 3; ++j)
            rotate(m, j, n->pose[j + 3]);
        advance(n, i, timer);
        faces(n, m, i, light);
    }
    qsort(quads, count, sizeof *quads, by_depth);
}
int pal_intro(int frame, u32 *hd)
{
    if (!ready)
        return 0;
    if (hd)
        memset(hd, 0, SCENE_W * SCENE_H * INTRO_HD_SCALE * INTRO_HD_SCALE * sizeof *hd);
    else
        scene_clear(0);
    if (frame < 94)
        return 1;
    int index = 3 + (frame - 94) / 2;
    if (index > 100)
        index = 100;
    if (clock_step < 0 || index < clock_step) {
        memcpy(nodes, seed.nodes, sizeof nodes);
        memset(ease, 0, sizeof ease);
        for (int i = 0; i < NODES; ++i)
            material[i] = 2;
        clock_step = 1;
    }
    while (clock_step < index)
        step(++clock_step);
    int offset = -mul(98 - index, 0x2f05);
    u32 *out = hd ? hd : scene_draw_pixels();
    for (int j = 0; j < count; ++j) {
        const Quad *q = quads + j;
        int side = q->map <= 4 ? 8 : q->map <= 8 ? 16 : 32;
        const u16 *texture = q->map ? seed.texels + (side == 8 ? 0 : side == 16 ? 64 : 320) : NULL;
        int original[8];
        if (!hd)
            for (int k = 0; k < 8; ++k)
                original[k] = q->xy[k] >> 2;
        pal_quad(out, hd ? INTRO_HD_SCALE : 1, hd ? q->xy : original, texture, side, side, q->color, texture ? q->color : 0x4210, offset);
    }
    return 1;
}
