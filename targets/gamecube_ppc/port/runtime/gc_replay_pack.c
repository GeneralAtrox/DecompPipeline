/* Load and verify a GpuPack manifest, then apply memory updates in FIFO order.
 * Nearest existing: port/tools/gpu_schema.py - validates packs in Python without loading them into GX. */
#ifdef GC_GPU_REPLAY
#include <windows.h>
#include <ctype.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include "gc_replay_pack.h"

typedef struct Update {
    struct Update *next;
    u8 *data;
    u32 addr, size, offset;
} Update;

static u8 *read_file(const char *dir, const char *leaf, u32 *size)
{
    char path[1024];
    FILE *f = NULL;
    u8 *data = NULL;
    long n;
    int length = snprintf(path, sizeof path, "%s/%s", dir, leaf);
    if (length < 0 || (size_t)length >= sizeof path || fopen_s(&f, path, "rb")) return NULL;
    if (!fseek(f, 0, SEEK_END) && (n = ftell(f)) >= 0 && !fseek(f, 0, SEEK_SET)) {
        data = malloc((size_t)n + 1u);
        if (data && fread(data, 1, (size_t)n, f) == (size_t)n) data[n] = 0, *size = (u32)n;
        else free(data), data = NULL;
    }
    fclose(f);
    return data;
}
static const char *space(const char *p)
{
    while (isspace((unsigned char)*p)) p++;
    return p;
}

static const char *string_end(const char *p)
{
    if (*p++ != '"') return NULL;
    for (; *p && *p != '"'; p++) {
        if (*p == '\\' && *++p == 0) return NULL;
    }
    return *p == '"' ? p + 1 : NULL;
}

static const char *value_end(const char *p, unsigned depth)
{
    if (depth > 16u || !*p) return NULL;
    if (*p == '"') return string_end(p);
    if (*p == '{' || *p == '[') {
        int object = *p == '{';
        char end = object ? '}' : ']';
        p = space(p + 1);
        if (*p == end) return p + 1;
        for (;;) {
            if (object) {
                if (!(p = string_end(p)) || *(p = space(p)) != ':') return NULL;
                p = space(p + 1);
            }
            if (!(p = value_end(p, depth + 1))) return NULL;
            p = space(p);
            if (*p == end) return p + 1;
            if (*p++ != ',') return NULL;
            p = space(p);
        }
    }
    size_t n = strcspn(p, ",]} \t\r\n");
    return n ? p + n : NULL;
}

static const char *field(const char *p, const char *key)
{
    size_t n = strlen(key);
    if (*p != '{') return "";
    for (p = space(p + 1); *p == '"'; p = space(p + 1)) {
        const char *end = string_end(p);
        const char *v = space(space(end) + 1);
        if ((size_t)(end - p) == n + 2u && !memcmp(p + 1, key, n)) return v;
        p = space(value_end(v, 0));
        if (*p != ',') break;
    }
    return "";
}

static int string(const char *p, char *out, size_t cap)
{
    const char *end;
    size_t n;
    if (*p != '"' || !(end = string_end(p))) return 0;
    n = (size_t)(end - p - 2);
    if (!n || n >= cap || memchr(p + 1, '\\', n)) return 0;
    memcpy(out, p + 1, n);
    out[n] = 0;
    return 1;
}
static int path_ok(const char *path)
{
    for (const char *p = path; ; p++) {
        size_t n = strcspn(p, "/");
        if (!n || (n == 1 && p[0] == '.') || (n == 2 && p[0] == '.' && p[1] == '.')) return 0;
        for (size_t i = 0; i < n; i++)
            if ((unsigned char)p[i] < 32u || strchr(":\\*?\"<>|", p[i])) return 0;
        p += n;
        if (!*p) return 1;
    }
}

static int number(const char *p, u32 *out)
{
    char *end;
    if (*p < '0' || *p > '9') return 0;
    errno = 0;
    *out = (u32)strtoul(p, &end, 10);
    return !errno && end == value_end(p, 0);
}

static int load_update(const char *dir, const char *p, GxReplayPack *pack, Update **out)
{
    char leaf[500], addr[16], digest[65], actual[65], *end;
    const char *offset = field(p, "fifo_offset");
    u32 size, a, off = 0;
    Update *u;
    if (!string(field(p, "name"), leaf, sizeof leaf) || strncmp(leaf, "mem/", 4) || !path_ok(leaf) ||
        !string(field(p, "addr"), addr, sizeof addr) || strncmp(addr, "0x", 2) ||
        !number(field(p, "size"), &size) || !string(field(p, "sha256"), digest, sizeof digest) ||
        (*offset && !number(offset, &off)) || off > pack->size) return 0;
    errno = 0;
    a = (u32)strtoul(addr + 2, &end, 16);
    if (errno || *end || end == addr + 2 || !isxdigit((unsigned char)addr[2])) return 0;
    if (!(u = calloc(1, sizeof *u))) return 0;
    *out = u;
    u->addr = a;
    u->offset = off;
    u->data = read_file(dir, leaf, &u->size);
    return u->data && u->size == size && gx_sha256(u->data, size, actual) && !_stricmp(digest, actual);
}

int gx_replay_load(const char *dir, GxReplayPack *pack)
{
    char leaf[500], format[40], console[40];
    u32 n, w, h, last = 0;
    char *json = (char *)read_file(dir, "manifest.json", &n);
    const char *p, *root, *end;
    Update **tail = &pack->updates;
    int ok = 0;
    if (!json) return 0;
    root = space(json);
    end = value_end(root, 0);
    if (!end || space(end) != json + n ||
        !string(field(root, "format"), format, sizeof format) || strcmp(format, "gpu_pack_v1") ||
        !string(field(root, "console"), console, sizeof console) || strcmp(console, "gamecube") ||
        !number(field(root, "frame"), &pack->frame) || !number(field(root, "width"), &w) || w != 640u ||
        !number(field(root, "height"), &h) || h != 480u ||
        !string(field(root, "stream"), leaf, sizeof leaf) || !path_ok(leaf)) goto done;
    if (!(pack->stream = read_file(dir, leaf, &pack->size))) goto done;
    p = field(root, "capture_offset");
    if (*p && (!number(p, &pack->capture_offset) || pack->capture_offset > pack->size)) goto done;
    p = field(root, "blobs");
    if (*p++ != '[') goto done;
    for (p = space(p); *p != ']'; p = space(p + 1)) {
        if (*p != '{' || !load_update(dir, p, pack, tail) || (*tail)->offset < last) goto done;
        last = (*tail)->offset;
        tail = &(*tail)->next;
        p = space(value_end(p, 0));
        if (*p == ']') break;
        if (*p != ',') goto done;
    }
    ok = 1;
done:
    free(json);
    return ok;
}

void gx_replay_free(GxReplayPack *pack)
{
    Update *u = pack->updates;
    while (u) {
        Update *next = u->next;
        free(u->data);
        free(u);
        u = next;
    }
    free(pack->stream);
}

static int restore_surface(const Update *u, ID3D11Texture2D *target)
{
    D3D11_TEXTURE2D_DESC d;
    D3D11_SUBRESOURCE_DATA init = {u->data, GX_EFB_W * 4u, 0};
    ID3D11Texture2D *src;
    if (u->size != GX_EFB_W * GX_EFB_H * 4u) return 0;
    ID3D11Texture2D_GetDesc(target, &d);
    d.BindFlags = 0;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, &init, &src))) return 0;
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)target, (ID3D11Resource *)src);
    ID3D11Texture2D_Release(src);
    return 1;
}
static int apply(const Update *u)
{
    u8 *dst;
    int armed, ready;
    if (u->addr >= GX_PACK_TMEM && u->addr < GX_PACK_TMEM + GX_TMEM_SIZE + 4u) {
        if (u->addr == GX_PACK_EFB || u->addr == GX_PACK_DEPTH || u->addr == GX_PACK_EFB_TEXTURE) {
            armed = g_fcap_on;
            g_fcap_on = 0;
            ready = gx_dev_ready();
            g_fcap_on = armed;
            if (!ready) return 0;
            if (u->addr == GX_PACK_EFB_TEXTURE) return gx_tex_pack_load(u->data, u->size);
            return restore_surface(u, u->addr == GX_PACK_EFB ? g_gxd.efb : g_gxd.depth);
        }
        {
            u32 offset = u->addr == GX_PACK_TMEM ? 0 : u->addr - GX_PACK_TMEM - 4u;
            if (offset > GX_TMEM_SIZE || u->size > GX_TMEM_SIZE - offset) return 0;
            gx_tmem_load(offset, u->data, u->size);
        }
        return 1;
    }
    dst = gc_ram(u->addr, u->size);
    if (!dst) return 0;
    for (u32 i = 0; i < u->size; i += 32u) {
        u32 n = u->size - i < 32u ? u->size - i : 32u;
        if (memcmp(dst + i, u->data + i, n)) gx_tex_efb_dirty((u32)(dst + i - gc_mem1), n);
    }
    memcpy(dst, u->data, u->size);
    return 1;
}

int gx_replay_update(u32 offset, void *ctx)
{
    GxReplayPack *pack = ctx;
    while (pack->updates && pack->updates->offset <= offset) {
        Update *u = pack->updates;
        if (u->offset != offset || !apply(u)) return 0;
        pack->updates = u->next;
        free(u->data);
        free(u);
    }
    if (offset == pack->capture_offset) {
        gx_fcap_begin();
        fcap_arm(pack->out);
#ifdef GC_REPLAY_TESTS
        gx_pack_start();
#endif
    }
    return 1;
}
#endif
