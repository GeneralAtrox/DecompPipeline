/* Native PAL cockpit meters and flyby. */
#include <math.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include "scene.h"
#include "menu_state.h"
#include "pal.h"
#include "meter_mesh.h"

typedef struct {
    int height, rising, angle[3];
    unsigned samples[5], band, color;
} Meter;

static Meter meters[2];
static unsigned last_frame = UINT_MAX, sample_slot;

void scene_meter_reset(void)
{
    memset(meters, 0, sizeof meters);
    meters[0].height = meters[1].height = -39321;
    meters[0].color = meters[1].color = meter_palette[0];
    last_frame = sample_slot = 0;
}

static unsigned band(unsigned amplitude)
{
    unsigned i = 0;
    while (i < 31 && (amplitude >> 8) >= meter_thresholds[i + 1])
        ++i;
    return i;
}

static int clamp_int(int x, int low, int high) { return x < low ? low : x > high ? high : x; }
static int least(int a, int b) { return a < b ? a : b; }
static int greatest(int a, int b) { return a > b ? a : b; }

/* Reflect on the first reachable 16.16 position at or beyond each limit. */
static void bob(Meter *m, int low, int high, int step, unsigned ticks)
{
    while (ticks && (m->height < low || m->height > high)) {
        m->rising = m->height < low;
        m->height += m->rising ? step : -step;
        --ticks;
    }
    if (!ticks)
        return;
    int below = (m->height - low + step - 1) / step;
    int above = (high - m->height + step - 1) / step;
    int half = below + above;
    unsigned phase = (m->rising ? below : 2 * half - below);
    phase = (phase + ticks % (2 * half)) % (2 * half);
    int pos = phase <= (unsigned)half ? (int)phase : 2 * half - (int)phase;
    m->height += (pos - below) * step;
    m->rising = phase > 0 && phase <= (unsigned)half;
}

void scene_meter_update(float seconds, int disc, int state, const unsigned level[2])
{
    unsigned frame = (unsigned)(seconds * (1000000.f / 20028.f));
    if (frame < last_frame)
        scene_meter_reset();
    unsigned elapsed = frame / 2 - last_frame / 2;
    unsigned count = frame - last_frame < 5 ? frame - last_frame : 5;
    last_frame = frame;
    for (int c = 0; c < 2; ++c) {
        Meter *m = &meters[c];
        int step = c ? 262 : 327;
        if (disc && state == PLAYING) {
            int delta = -39321 - m->height;
            int limit = (int)(elapsed > 512 ? 512 : elapsed) * step;
            m->height += clamp_int(delta, -limit, limit);
        } else {
            bob(m, disc ? -52428 : -68812, disc ? -26214 : -65536, step, elapsed);
        }
        static const int play_speed[2][3] = {{3, 4, 2}, {4, 2, 3}};
        for (int axis = 0; axis < 3; ++axis) {
            int speed = state == PLAYING                     ? play_speed[c][axis] * 65536
                        : (state == PAUSED || state == CUED) ? (axis == 0   ? 98304
                                                                : axis == 2 ? 32768
                                                                            : 0)
                                                             : (axis == 1 ? 6553 : 0);
            m->angle[axis] = disc ? (int)((m->angle[axis] + (s64)speed * elapsed) % (360 * 65536)) : 0;
        }
        for (unsigned j = 0; j < count; ++j)
            m->samples[(sample_slot + j) % 5] = disc && state == PLAYING ? level[c] : 0;
        unsigned sum = 0, peak = 0;
        for (unsigned j = 0; j < 5; ++j) {
            unsigned value = m->samples[(sample_slot + count + j) % 5];
            sum += value;
            if (j && value > peak)
                peak = value;
        }
        if (elapsed || frame == 0) {
            m->band = band(sum / 5);
            m->color = disc ? meter_palette[band(peak)] : 0xa1ce;
        }
    }
    sample_slot = (sample_slot + count) % 5;
}

typedef struct {
    float x, y, z;
} Vec;
typedef struct {
    int x, y, light;
} ScreenPoint;

/* Each column is one rotated local axis, in PAL Z, Y, X rotation order. */
static Vec transform(const Vec basis[3], Vec v)
{
    return (Vec){basis[0].x * v.x + basis[1].x * v.y + basis[2].x * v.z,
                 basis[0].y * v.x + basis[1].y * v.y + basis[2].y * v.z,
                 basis[0].z * v.x + basis[1].z * v.y + basis[2].z * v.z};
}

static void triangle(u32 *out, const ScreenPoint *a, const ScreenPoint *b, const ScreenPoint *c,
                     const u32 colors[32], int resolution)
{
    int dx = b->x - a->x, dy = b->y - a->y, ex = c->x - a->x, ey = c->y - a->y;
    int area = dy * ex - dx * ey;
    if (area <= 0)
        return;
    int x0 = greatest(5 * resolution, least(a->x, least(b->x, c->x)));
    int x1 = least(325 * resolution - 1, greatest(a->x, greatest(b->x, c->x)));
    int y0 = greatest(0, least(a->y, least(b->y, c->y)));
    int y1 = least(SCENE_H * resolution - 1, greatest(a->y, greatest(b->y, c->y)));
    for (int y = y0; y <= y1; ++y) {
        int wb = ex * (y - a->y) - ey * (x0 - a->x);
        int wc = dy * (x0 - a->x) - dx * (y - a->y);
        for (int x = x0; x <= x1; ++x, wb -= ey, wc += dy) {
            int wa = area - wb - wc;
            if (wa >= 0 && wb >= 0 && wc >= 0)
                out[y * SCENE_W * resolution + x] =
                    colors[(wa * a->light + wb * b->light + wc * c->light + area / 2) / area];
        }
    }
}

void scene_meters_at(u32 *out, int resolution, int panel_y)
{
    static const signed char sides[6][3] = {{1, 2, 3},  {1, -2, -3}, {-2, 1, 3},
                                            {2, -1, 3}, {1, -3, 2},  {1, 3, -2}};
    for (int c = 0; c < 2; ++c) {
        const Meter *m = &meters[c];
        float sn[3], cs[3];
        for (int k = 0; k < 3; ++k) {
            float rad = m->angle[k] * (0.01745329252f / 65536);
            sn[k] = sinf(rad);
            cs[k] = cosf(rad);
        }
        Vec axes[] = {
            {cs[1] * cs[2], cs[0] * sn[2] + sn[0] * sn[1] * cs[2], sn[0] * sn[2] - cs[0] * sn[1] * cs[2]},
            {-cs[1] * sn[2], cs[0] * cs[2] - sn[0] * sn[1] * sn[2], sn[0] * cs[2] + cs[0] * sn[1] * sn[2]},
            {sn[1], -sn[0] * cs[1], cs[0] * cs[1]}};
        u32 colors[32];
        for (int i = 0; i < 32; ++i) {
            int r = clamp_int((m->color & 31) + i - 16, 0, 31);
            int g = clamp_int(((m->color >> 5) & 31) + i - 16, 0, 31);
            int b = clamp_int(((m->color >> 10) & 31) + i - 16, 0, 31);
            colors[i] = (u32)(r << 19 | g << 11 | b << 3);
        }
        int level = (int)m->band;
        float scale = (1.f + level * (2293.f / 131072)) / 65536;
        for (int side = 0; side < 6; ++side) {
            Vec basis[3];
            for (int k = 0; k < 3; ++k) {
                int axis = sides[side][k];
                Vec v = axes[abs(axis) - 1];
                basis[k] = axis < 0 ? (Vec){-v.x, -v.y, -v.z} : v;
            }
            ScreenPoint points[17];
            for (int j = 0; j < 17; ++j) {
                const short *p = meter_vertices[j].point, *d = meter_vertices[j].displacement;
                const short *n = meter_vertices[j].normal_step;
                Vec pos = transform(basis, (Vec){(p[0] + level * d[0]) * scale, (p[1] + level * d[1]) * scale,
                                                 (p[2] + level * d[2]) * scale});
                float zoom = 256.f / (4.8f - pos.z);
                points[j].x = (int)floorf((165.f + ((c ? 1.9f : -1.9f) + pos.x) * zoom) * resolution);
                points[j].y = panel_y * resolution + (int)floorf((128.f - (m->height / 65536.f + pos.y) * zoom) * resolution);
                Vec normal = transform(
                    basis, (Vec){level * n[0] / 65536.f, 1.f + level * n[1] / 65536.f, level * n[2] / 65536.f});
                points[j].light = clamp_int((int)floorf(16.f + 11.3137085f * (normal.y + normal.z)), 0, 31);
            }
            for (int f = 0; f < 16; ++f) {
                const unsigned char *idx = meter_faces[f];
                triangle(out, &points[idx[0]], &points[idx[1]], &points[idx[2]], colors, resolution);
                if (idx[3] != idx[0])
                    triangle(out, &points[idx[0]], &points[idx[2]], &points[idx[3]], colors, resolution);
            }
        }
    }
}

void scene_meters(int panel_y) { scene_meters_at(scene_draw_pixels(), 1, panel_y); }

void scene_space(float t, int fly)
{
    scene_clear(0);
    pal_space(t * .0218166f);
    if (fly)
        pal_ship(t);
}
