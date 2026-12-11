/* Records a texture's console format, sampler and source byte identity.
 * Nearest existing: pvr_keys.c - names replacement textures with a different key and has no capture metadata. */
#include <stdlib.h>
#include <string.h>
#include "pvr_fcap.h"

static int texture_hash(const PvrBatch *b, u32 addr, u32 w, u32 h, char hash[65])
{
    u32 first = 0, entries = 0, start = addr & (PVRX_VRAM_SIZE - 1u);
    u32 n = pvr_texture_bytes(b->tcw, w, h, g_pvr_drawn->stride);
    u32 available = PVRX_VRAM_SIZE - start;
    u8 *wrapped;
    int ok;
    pvr_palette_range(b->tcw, &first, &entries);
    if (!entries && n <= available) return pvr_gpu_pack_sha256(pvr_vram() + start, n, hash);
    if (n > PVRX_VRAM_SIZE) return 0;
    wrapped = malloc((size_t)n + (entries + 1u) * sizeof(u32));
    if (!wrapped) return 0;
    if (available > n) available = n;
    memcpy(wrapped, pvr_vram() + start, available);
    memcpy(wrapped + available, pvr_vram(), n - available);
    if (entries) {
        u32 format = pvr_palette_format();
        memcpy(wrapped + n, &format, sizeof format);
        n += sizeof format;
        for (u32 i = 0; i < entries; i++, n += sizeof(u32)) {
            u32 entry = pvr_palette_entry(first + i);
            memcpy(wrapped + n, &entry, sizeof entry);
        }
    }
    ok = pvr_gpu_pack_sha256(wrapped, n, hash);
    free(wrapped);
    return ok;
}

void pvr_capture_texture(char *out, size_t cap, const PvrBatch *b)
{
    static const char *const fmt[] = {"ARGB1555", "RGB565", "ARGB4444", "YUV422", "BUMP", "PAL4", "PAL8", "RESERVED"};
    static const char *const filter[] = {"point", "bilinear", "trilinear_a", "trilinear_b"};
    u32 addr = ((b->tcw & 0x1fffffu) << 3) & (PVRX_VRAM_SIZE - 1u);
    u32 w = 8u << ((b->tsp >> 3) & 7u), h = 8u << (b->tsp & 7u);
    u32 layout = pvr_tcw_layout(b->tcw);
    u32 mips = (layout >> 31) && !(layout & (1u << 26)) ? 4u + ((b->tsp >> 3) & 7u) : 1u;
    char hash[65];
    const char *u = b->tsp & (1u << 16) ? "clamp" : b->tsp & (1u << 18) ? "mirror" : "repeat";
    const char *v = b->tsp & (1u << 15) ? "clamp" : b->tsp & (1u << 17) ? "mirror" : "repeat";
    if (!texture_hash(b, addr, w, h, hash)) {
        port_log("pvr: texture fingerprint unavailable for tcw %08x\n", b->tcw);
        return;
    }
    snprintf(out, cap, "{\"slot\":0,\"fmt\":\"%s\",\"addr\":\"0x%08x\",\"tcw\":\"%08x\",\"w\":%u,\"h\":%u,"
             "\"mips\":%u,\"wrap\":[\"%s\",\"%s\"],\"filter\":\"%s\",\"sha256\":\"%s\"}",
             fmt[(b->tcw >> 27) & 7u], 0x05000000u + addr, b->tcw, w, h, mips, u, v, filter[(b->tsp >> 13) & 3u], hash);
}
