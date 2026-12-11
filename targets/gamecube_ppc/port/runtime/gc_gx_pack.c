/* Record one XFB interval as GX FIFO and ordered snapshots of the MEM1 pages GX reads.
 * Nearest existing: gc_gx_trace.c - describes draws without retaining FIFO bytes or memory. */
#include <windows.h>
#include <bcrypt.h>
#include <stdlib.h>
#include <string.h>
#include "gc_gx_fcap.h"
#include "scene_host.h"

#define PAGE_BYTES 4096u

int gx_pack_on;
static void end(u32 frame);
static char s_dir[520];
static FILE *s_stream, *s_manifest;
static int s_ok;
static u32 s_frame, s_offset, s_command, s_index;
static u8 *s_pages;
static u8 s_seen[GC_MEM1_SIZE / PAGE_BYTES];

int gx_sha256(const void *data, u32 size, char hex[65])
{
    static BCRYPT_ALG_HANDLE algorithm;
    static const char digits[] = "0123456789abcdef";
    u8 digest[32];
    if (!algorithm && BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0) return 0;
    if (BCryptHash(algorithm, NULL, 0, (PUCHAR)data, size, digest, sizeof digest) < 0) return 0;
    for (u32 i = 0; i < sizeof digest; i++) hex[2u * i] = digits[digest[i] >> 4], hex[2u * i + 1u] = digits[digest[i] & 15u];
    hex[64] = 0;
    return 1;
}

static FILE *open_pack(const char *name)
{
    char path[600];
    FILE *f = NULL;
    sprintf_s(path, sizeof path, "%s/%s", s_dir, name);
    fopen_s(&f, path, "wb");
    return f;
}

static void blob(u32 address, const void *data, u32 size)
{
    char name[50], hex[65];
    FILE *f;
    int ok;
    if (!s_ok) return;
    sprintf_s(name, sizeof name, "mem/%08x_%05u.bin", address, s_index);
    f = open_pack(name);
    if (!f) { s_ok = 0; return; }
    ok = fwrite(data, 1, size, f) == size;
    s_ok = fclose(f) == 0 && ok && gx_sha256(data, size, hex);
    if (!s_ok) return;
    s_ok = fprintf(s_manifest, "%s{\"name\":\"%s\",\"addr\":\"0x%08x\",\"size\":%u,"
                   "\"sha256\":\"%s\",\"fifo_offset\":%u}", s_index ? ",\n" : "", name, address,
                   size, hex, s_command) > 0;
    s_index++;
}

static void append(const u8 *data, u32 size)
{
    if (!s_ok || size > UINT32_MAX - s_offset || fwrite(data, 1, size, s_stream) != size) s_ok = 0;
    else s_offset += size;
}

static void word(u8 *d, u32 x)
{
    d[0] = (u8)(x >> 24), d[1] = (u8)(x >> 16), d[2] = (u8)(x >> 8), d[3] = (u8)x;
}

static void bp(u32 reg, u32 value)
{
    u8 cmd[5] = {GX_LOAD_BP};
    word(cmd + 1, reg << 24 | value);
    append(cmd, sizeof cmd);
}

static void initial_fifo(void)
{
    u8 cmd[5 + sizeof g_gx.xf] = {GX_LOAD_XF};
    for (u32 i = 0; i < _countof(g_gx.cp); i++) {
        u8 cp[6] = {GX_LOAD_CP, (u8)i};
        if (!g_gx.cp[i]) continue;
        word(cp + 2, g_gx.cp[i]);
        append(cp, sizeof cp);
    }
    for (u32 i = 0; i < _countof(g_gx.xf);) {
        u32 first, n;
        while (i < _countof(g_gx.xf) && !g_gx.xf[i]) i++;
        first = i;
        while (i < _countof(g_gx.xf) && g_gx.xf[i]) i++;
        n = i - first;
        if (!n) break;
        word(cmd + 1, (n - 1u) << 16 | first);
        for (u32 x = 0; x < n; x++) word(cmd + 5 + 4 * x, g_gx.xf[first + x]);
        append(cmd, 5u + 4u * n);
    }
    for (u32 i = 0; i < _countof(g_gx.bp); i++) {
        if (i >= 0xE0u && i <= 0xE7u) {
            u32 slot = i - 0xE0u;
            if (g_gx.bp[i] >> 23) bp(i, g_gx.tev_reg[slot]);
            else bp(i, g_gx.tev_kon[slot] | 0x800000u);
        }
        /* Strobes have no register state a draw reads. BP 0x64 is the TLUT source latch. */
        if (i == 0x45 || i == 0x47 || i == 0x48 || i == 0x52 || i == 0x65 || i == 0x66 || i == 0xFE) continue;
        if (g_gx.bp[i] || (i >= 0xE0u && i <= 0xE7u)) bp(i, g_gx.bp[i]);
    }
    if (g_gx.bp[0xFE]) bp(0xFE, g_gx.bp[0xFE]);
}

void gx_pack_init(void)
{
    char at[20];
    DWORD n = GetEnvironmentVariableA("GC_WRITE_GPUPACK", s_dir, sizeof s_dir);
    if (!n || n >= sizeof s_dir) return;
    s_frame = 1;
    n = GetEnvironmentVariableA("GC_GPUPACK_FRAME", at, sizeof at);
    if (n && n < sizeof at) {
        char *end;
        unsigned long value = strtoul(at, &end, 10);
        if (*end || !value) { port_log("gx: GC_GPUPACK_FRAME must be a positive frame number\n"); return; }
        s_frame = (u32)value;
    }
}

void gx_pack_surface(u32 address, ID3D11Texture2D *tex, const u32 *header, u32 words)
{
    D3D11_TEXTURE2D_DESC d;
    u8 *pixels, *data;
    u32 n, prefix = words * (u32)sizeof *header;
    if (!s_ok) return;
    ID3D11Texture2D_GetDesc(tex, &d);
    n = d.Width * d.Height * 4u;
    pixels = gx_read_pixels(tex, 0, 0, d.Width, d.Height);
    if (!pixels) { s_ok = 0; return; }
    if (!prefix) blob(address, pixels, n);
    else if ((data = malloc(prefix + n)) != NULL) {
        memcpy(data, header, prefix);
        memcpy(data + prefix, pixels, n);
        blob(address, data, prefix + n);
        free(data);
    } else s_ok = 0;
    free(pixels);
}

void gx_pack_start(void)
{
    char mem[600], game[7] = "gc";
    if (!s_frame || gc_gx_frames() != s_frame - 1u) return;
    sprintf_s(mem, sizeof mem, "%s/mem", s_dir);
    s_pages = VirtualAlloc(NULL, GC_MEM1_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (!scene_make_dir(mem) || !s_pages || !(s_stream = open_pack("stream.bin")) ||
        !(s_manifest = open_pack("manifest.json.tmp"))) {
        end(s_frame);
        return;
    }
    if (strlen(gc_game_id) == 6 && strspn(gc_game_id, "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz") == 6)
        memcpy(game, gc_game_id, 6);
    s_ok = fprintf(s_manifest, "{\"format\":\"gpu_pack_v1\",\"console\":\"gamecube\",\"game\":\"%s\","
                   "\"scene\":\"xfb\",\"frame\":%u,\"width\":640,\"height\":480,\"stream\":\"stream.bin\",\"blobs\":[\n",
                   game, s_frame) > 0;
    gx_pack_on = 1;
    initial_fifo();
    blob(GX_PACK_TMEM, gx_tmem(0), GX_TMEM_SIZE);
    if (g_gxd.ready) {
        gx_pack_surface(GX_PACK_EFB, g_gxd.efb, NULL, 0);
        gx_pack_surface(GX_PACK_DEPTH, g_gxd.depth, NULL, 0);
        gx_tex_pack_save();
    }
}

void gx_pack_cmd(const u8 *data, u32 size)
{
    s_command = s_offset;
    append(data, size);
}

void gx_pack_mem(const u8 *data, u32 size)
{
    u32 offset = (u32)(data - gc_mem1), first = offset / PAGE_BYTES, last = (offset + size - 1u) / PAGE_BYTES;
    for (u32 page = first; s_ok && page <= last; page++) {
        u32 base = page * PAGE_BYTES;
        const u8 *src = gc_mem1 + base;
        u8 *old = s_pages + base;
        if (s_seen[page] && !memcmp(old, src, PAGE_BYTES)) continue;
        memcpy(old, src, PAGE_BYTES);
        s_seen[page] = 1;
        blob(base, old, PAGE_BYTES);
    }
}

static void end(u32 frame)
{
    char tmp[600], path[600];
    gx_pack_on = 0;
    s_frame = 0;
    if (s_stream) s_ok = fclose(s_stream) == 0 && s_ok;
    if (s_manifest) {
        int ok = fputs("\n]}\n", s_manifest) >= 0;
        s_ok = fclose(s_manifest) == 0 && s_ok && ok;
    }
    if (s_ok) {
        sprintf_s(tmp, sizeof tmp, "%s/manifest.json.tmp", s_dir);
        sprintf_s(path, sizeof path, "%s/manifest.json", s_dir);
        s_ok = MoveFileExA(tmp, path, MOVEFILE_REPLACE_EXISTING);
    }
    if (s_pages) VirtualFree(s_pages, 0, MEM_RELEASE);
    port_log("gx: GpuPack frame %u %s %s\n", frame, s_ok ? "written to" : "could not be written to", s_dir);
}

void gx_pack_check_end(void)
{
    if (gc_gx_frames() >= s_frame) end(gc_gx_frames());
}
