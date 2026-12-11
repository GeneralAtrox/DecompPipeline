/* Freezes the TA lists, modeled PVR registers and VRAM for a standalone replay.
 * Nearest existing: hw_check.c - logs selected TA fields and texture digests instead of replayable bytes. */
#include <ctype.h>
#include <string.h>
#include "pvr_fcap.h"
#include <bcrypt.h>

int pvr_gpu_pack_sha256(const u8 *data, u32 size, char hex[65])
{
    static const char digits[] = "0123456789abcdef";
    BCRYPT_ALG_HANDLE algorithm;
    u8 digest[32];
    NTSTATUS status;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0) return 0;
    status = BCryptHash(algorithm, NULL, 0, (u8 *)data, size, digest, sizeof digest);
    BCryptCloseAlgorithmProvider(algorithm, 0);
    if (status < 0) return 0;
    for (unsigned i = 0; i < sizeof digest; i++) {
        hex[2 * i] = digits[digest[i] >> 4];
        hex[2 * i + 1] = digits[digest[i] & 15u];
    }
    hex[64] = 0;
    return 1;
}

static int ensure_dir(const char *dir)
{
    unsigned long attrs = port_file_attributes(dir);
    return attrs == INVALID_FILE_ATTRIBUTES ? port_create_directory(dir, NULL) :
        (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0;
}

static int write_stream(FILE *f, const PvrPackHeader *h, const PvrPass *passes)
{
    if (fwrite(h, sizeof *h, 1, f) != 1) return 0;
    for (u32 p = 0; p < h->pass_count; p++) {
        const PvrPass *pass = &passes[p];
        u32 desc[2 + PVRX_LISTS] = {pass->autosort != 0, pass->z_clear != 0};
        for (u32 l = 0; l < PVRX_LISTS; l++) {
            if (pass->end[l] < pass->start[l]) return 0;
            desc[2 + l] = pass->end[l] - pass->start[l];
            if (desc[2 + l] % 32u) return 0;
        }
        if (fwrite(desc, sizeof desc, 1, f) != 1) return 0;
        for (u32 l = 0; l < PVRX_LISTS; l++) {
            const void *data = (const void *)(uintptr_t)pass->start[l];
            if (desc[2 + l] && fwrite(data, 1, desc[2 + l], f) != desc[2 + l]) return 0;
        }
    }
    return 1;
}

int pvr_gpu_pack_write(const char *dir, const PvrPass *passes, u32 count)
{
    PvrPackHeader h = {{'D', 'C', 'T', 'A'}, 1u};
    char mem[520], path[560], manifest[560], pending[560], hash[65], game[80];
    const char *id = PORT_GAME_ID;
    const u8 *vram = pvr_vram();
    FILE *f;
    int ok;
    if (snprintf(mem, sizeof mem, "%s/mem", dir) >= (int)sizeof mem || !ensure_dir(dir) || !ensure_dir(mem)) return 0;
    snprintf(manifest, sizeof manifest, "%s/manifest.json", dir);
    snprintf(pending, sizeof pending, "%s/manifest.tmp", dir);
    /* Each request creates one pack. Keep an existing completed pack intact. */
    if (port_file_attributes(manifest) != INVALID_FILE_ATTRIBUTES) return 0;
    h.frame = g_gfx.frames;
    h.pass_count = count < PVRX_MAX_PASSES ? count : PVRX_MAX_PASSES;
    h.regs = g_pvr;
    h.regs.fog_dirty = 0;
    h.palette_format = pvr_palette_format();
    for (u32 i = 0; i < 1024u; i++) h.palette[i] = pvr_palette_entry(i);
    snprintf(path, sizeof path, "%s/stream.bin", dir);
    f = port_fopen(path, "wb");
    if (!f) return 0;
    ok = write_stream(f, &h, passes);
    if (fclose(f) || !ok || !pvr_gpu_pack_sha256(vram, PVRX_VRAM_SIZE, hash)) return 0;
    snprintf(path, sizeof path, "%s/vram.bin", mem);
    f = port_fopen(path, "wb");
    if (!f) return 0;
    ok = fwrite(vram, 1, PVRX_VRAM_SIZE, f) == PVRX_VRAM_SIZE;
    if (fclose(f) || !ok) return 0;
    snprintf(game, sizeof game, "%s", id);
    for (char *c = game; *c; c++) {
        unsigned char ch = (unsigned char)*c;
        *c = (ch >= 'A' && ch <= 'Z') ? (char)tolower(ch) :
            ((ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '_') ? *c : '-';
    }
    f = port_fopen(pending, "wb");
    if (!f) return 0;
    ok = fprintf(f, "{\"format\":\"gpu_pack_v1\",\"console\":\"dreamcast\",\"game\":\"%s\","
                 "\"scene\":\"ta-%u\",\"frame\":%u,\"width\":640,\"height\":480,\"stream\":\"stream.bin\","
                 "\"blobs\":[{\"name\":\"mem/vram.bin\",\"addr\":\"0x05000000\",\"size\":%u,\"sha256\":\"%s\"}]}\n",
                 game, h.frame, h.frame, PVRX_VRAM_SIZE, hash) > 0;
    return fclose(f) == 0 && ok && port_move_file(pending, manifest, 0);
}
