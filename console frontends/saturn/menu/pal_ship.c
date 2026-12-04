/* PAL CD-player ship, mesh materials and autopilot (SH-2 06070000 / 06034702). */
#include <windows.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "pal.h"
#include "scene.h"

enum { VERTICES = 182, FACES = 134, MATERIALS = 7, ROUTES = 6, DEGREE = 65536 };
typedef struct {
    u8 vertex[4], material, flags;
} Face;
typedef struct {
    int width, height;
    const u16 *pixels;
} Texture;
typedef struct {
    int count, pos[3], angle[3], speed;
    const u16 *controls;
} Route;
typedef struct {
    int x, y;
    float depth;
} Point;
static const s16 *vertices;
static const Face *faces;
static Texture textures[MATERIALS];
static Route routes[ROUTES];

int pal_ship_load(const u8 *data, size_t size)
{
    size_t off = 4 + VERTICES * 6 + FACES * sizeof(Face);
    if (size < off || ((const u16 *)data)[0] != VERTICES || ((const u16 *)data)[1] != FACES)
        return 0;
    vertices = (const s16 *)(data + 4);
    faces = (const Face *)(vertices + VERTICES * 3);
    for (int i = 0; i < FACES; ++i) {
        if (faces[i].material >= MATERIALS)
            return 0;
        for (int j = 0; j < 4; ++j)
            if (faces[i].vertex[j] >= VERTICES)
                return 0;
    }
    for (int i = 0; i < MATERIALS; ++i) {
        if (size - off < 4)
            return 0;
        const u16 *p = (const u16 *)(data + off);
        const unsigned w = p[0], h = p[1];
        off += 4;
        if (!w || !h || w > 192 || h > 72 || w * h * 2 > size - off)
            return 0;
        textures[i] = (Texture){(int)w, (int)h, p + 2};
        off += w * h * 2;
    }
    for (int i = 0; i < ROUTES; ++i) {
        if (size - off < 32)
            return 0;
        Route *r = &routes[i];
        memcpy(&r->count, data + off, 4);
        memcpy(r->pos, data + off + 4, 12);
        memcpy(r->angle, data + off + 16, 12);
        memcpy(&r->speed, data + off + 28, 4);
        off += 32;
        if (r->count <= 0 || r->count > 4096 || (size_t)r->count * 2 > size - off)
            return 0;
        r->controls = (const u16 *)(data + off);
        off += (size_t)r->count * 2;
    }
    return size == off;
}

typedef struct {
    int pos[3], angle[3], velocity[3], turn[2];
} Pose;
static void steer(Pose *p, unsigned mask)
{
    int *a = p->angle, *v = p->velocity, *turn = p->turn;
    if (mask & 2) {
        if (a[0] < -45 * DEGREE)
            turn[0] = DEGREE;
    } else if (mask & 1) {
        if (a[0] > -135 * DEGREE)
            turn[0] = -DEGREE;
    } else if (a[0] < -91 * DEGREE)
        turn[0] = DEGREE;
    else if (a[0] > -89 * DEGREE)
        turn[0] = -DEGREE;
    else {
        a[0] = -90 * DEGREE;
        turn[0] = 0;
    }
    v[1] = (int)((a[0] + 90 * DEGREE) * .00015);
    if (mask & 2048)
        turn[1] = 4 * DEGREE;
    else if (mask & 4096)
        turn[1] = -4 * DEGREE;
    else {
        if (a[1] < -DEGREE)
            turn[1] = DEGREE;
        else if (a[1] > DEGREE)
            turn[1] = -DEGREE;
        else {
            a[1] = 0;
            turn[1] = 0;
        }
        if (mask & 4) {
            if (a[1] < 90 * DEGREE)
                turn[1] = 2 * DEGREE;
        } else if ((mask & 8) && a[1] > -90 * DEGREE)
            turn[1] = -2 * DEGREE;
        v[0] = (int)(a[1] * .0001);
    }
    if (mask & 64) {
        if (v[2] > -6553)
            v[2] = 0;
    } else if (mask & 16) {
        if (v[2] > -6553)
            v[2] -= 6;
    } else if (mask & 32) {
        if (v[2] > -6553)
            v[2] -= 65;
    } else if (v[2] < 3276)
        v[2] += 6;
    for (int i = 0; i < 3; ++i)
        p->pos[i] += v[i];
    for (int i = 0; i < 2; ++i) {
        a[i] += turn[i];
        if (a[i] > 180 * DEGREE)
            a[i] -= 360 * DEGREE;
        if (a[i] < -180 * DEGREE)
            a[i] += 360 * DEGREE;
        if (v[i] > 65)
            v[i] = -65;
        else if (v[i] < -65)
            v[i] = 65;
        else {
            v[i] = 0;
            turn[i] = 0;
        }
    }
}

static void project(const Pose *p, Point *points, int resolution)
{
    const float radians = .01745329252f / DEGREE;
    float sx = sinf(p->angle[0] * radians), cx = cosf(p->angle[0] * radians);
    float sy = sinf(p->angle[1] * radians), cy = cosf(p->angle[1] * radians);
    float sz = sinf(p->angle[2] * radians), cz = cosf(p->angle[2] * radians);
    for (int i = 0; i < VERTICES; ++i) {
        const s16 *v = vertices + i * 3;
        float x = cz * v[0] - sz * v[1], y = sz * v[0] + cz * v[1];
        float z = -sy * x + cy * v[2];
        float depth = sx * y + cx * z + p->pos[2] - 2 * DEGREE;
        float scale = depth < -256 ? 256.f / depth : -1.f;
        points[i].x = 165 * resolution + (int)floorf(-(cy * x + sy * v[2] + p->pos[0]) * scale * resolution);
        points[i].y = 128 * resolution + (int)floorf((cx * y - sx * z + p->pos[1]) * scale * resolution);
        points[i].depth = depth;
    }
}

/* Filter the original ship materials in HD, including transparent edges. */
static u32 material_hd(const Texture *t, float x, float y, u32 background)
{
    int ix = (int)x, iy = (int)y, nx = min(ix + 1, t->width - 1), ny = min(iy + 1, t->height - 1);
    int fx = (int)((x - ix) * 16), fy = (int)((y - iy) * 16);
    const u16 *a = t->pixels + iy * t->width, *b = t->pixels + ny * t->width;
    unsigned pixel[] = {a[ix], a[nx], b[ix], b[nx]};
    int weight[] = {(16-fx)*(16-fy), fx*(16-fy), (16-fx)*fy, fx*fy};
    unsigned rb = 0, g = 0;
    for (int i = 0; i < 4; ++i) {
        unsigned p = pixel[i];
        u32 rgb = p ? ((p & 31) << 19) | ((p & 992) << 6) | ((p >> 7) & 248) : background;
        rb += (rgb & 0xff00ff) * weight[i];
        g += (rgb & 0xff00) * weight[i];
    }
    return ((rb >> 8) & 0xff00ff) | ((g >> 8) & 0xff00);
}

static void texture_triangle(u32 *out, const Texture *t, Point a, Point b, Point c, int second, int scale)
{
    int x0 = max(5 * scale, min(a.x, min(b.x, c.x))), x1 = min(325 * scale - 1, max(a.x, max(b.x, c.x)));
    int y0 = max(0, min(a.y, min(b.y, c.y))), y1 = min(SCENE_H * scale - 1, max(a.y, max(b.y, c.y)));
    float dx1 = (float)(b.x - a.x), dy1 = (float)(b.y - a.y);
    float dx2 = (float)(c.x - a.x), dy2 = (float)(c.y - a.y);
    float det = dx1 * dy2 - dx2 * dy1;
    if (det == 0)
        return;
    float inv = 1.f / det;
    for (int y = y0; y <= y1; ++y) {
        float u = ((x0 - a.x) * dy2 - (y - a.y) * dx2) * inv;
        float v = ((y - a.y) * dx1 - (x0 - a.x) * dy1) * inv;
        for (int x = x0; x <= x1; ++x, u += dy2 * inv, v -= dy1 * inv) {
            if (u < 0 || v < 0 || u + v > 1)
                continue;
            float tx = (second ? u : u + v) * (t->width - 1);
            float ty = (second ? u + v : v) * (t->height - 1);
            u32 *dst = out + y * SCENE_W * scale + x;
            if (scale > 1) {
                *dst = material_hd(t, tx, ty, *dst);
                continue;
            }
            unsigned px = t->pixels[(int)(ty + .5f) * t->width + (int)(tx + .5f)];
            if (px)
                *dst = ((px & 31) << 19) | ((px & 992) << 6) | ((px >> 7) & 248);
        }
    }
}

static void draw_ship(const Pose *p, u32 *out, int scale)
{
    Point pts[VERTICES];
    int order[FACES], count = 0;
    float depth[FACES];
    project(p, pts, scale);
    for (int i = 0; i < FACES; ++i) {
        const u8 *v = faces[i].vertex;
        Point a = pts[v[0]], b = pts[v[1]], c = pts[v[2]], d = pts[v[3]];
        if (a.depth >= 0 || b.depth >= 0 || c.depth >= 0 || d.depth >= 0)
            continue;
        float winding = (float)(b.x - a.x) * (d.y - a.y) - (float)(b.y - a.y) * (d.x - a.x);
        /* The two PAL booster decals share a texture and have mirrored vertex order.
           Both are submitted to VDP1 on the same frame. */
        if (winding < 0 && faces[i].material != 2)
            continue;
        depth[i] = a.depth + b.depth + c.depth + d.depth;
        int j = count++;
        while (j && depth[order[j - 1]] > depth[i]) {
            order[j] = order[j - 1];
            --j;
        }
        order[j] = i;
    }
    for (int i = 0; i < count; ++i) {
        const Face *f = faces + order[i];
        const u8 *v = f->vertex;
        texture_triangle(out, textures + f->material, pts[v[0]], pts[v[1]], pts[v[2]], 0, scale);
        texture_triangle(out, textures + f->material, pts[v[0]], pts[v[2]], pts[v[3]], 1, scale);
    }
}
void pal_ship_at(float time, u32 *out, int scale)
{
    static int route = -1, step;
    static Pose pose;
    int tick = (int)(time * (1000000.f / 20028.f)), current = 0;
    int cycle = 0;
    for (int i = 0; i < ROUTES; ++i)
        cycle += routes[i].count;
    tick %= cycle;
    while (tick >= routes[current].count)
        tick -= routes[current++].count;
    if (route != current || tick < step) {
        route = current;
        step = 0;
        memset(&pose, 0, sizeof pose);
        memcpy(pose.pos, routes[route].pos, sizeof pose.pos);
        memcpy(pose.angle, routes[route].angle, sizeof pose.angle);
        pose.velocity[2] = routes[route].speed;
        steer(&pose, 0);
    }
    while (step < tick)
        steer(&pose, routes[route].controls[step++]);
    draw_ship(&pose, out, scale);
}
void pal_ship(float time) { pal_ship_at(time, scene_draw_pixels(), 1); }
