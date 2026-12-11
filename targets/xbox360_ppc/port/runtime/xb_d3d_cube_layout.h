/* The memory a 2D fetch of a cube face names. Each mip stores six page-aligned faces.
 * Level 0 uses the fetch pitch; lower levels use power-of-two sizing and tile alignment.
 * The packed tail shares a page per face, so match the fetch dimensions as well as its page. */
static unsigned cube_texel_bytes(u32 format)
{
    switch (format) {
    case 2: case 8: case 9: return 1;
    case 3: case 4: case 5: case 10: case 15: case 24: case 27: case 30: return 2;
    case 6: case 7: case 16: case 17: case 25: case 28: case 31: case 33:
    case 36: case 50: case 54: case 55: case 56: case 62: case 63: return 4;
    case 26: case 29: case 32: case 34: case 37: case 57: return 8;
    case 35: case 38: return 16;
    default: return 0;
    }
}

static u32 cube_face_stride(u32 size, u32 pitch, u32 bytes)
{
    return ((pitch * ((size + 31u) & ~31u) * bytes) + 4095u) & ~4095u;
}

static void resolved_cube_note(u32 header, unsigned face, unsigned level)
{
    u32 f0 = rd32(header + HDR_BASE - 4), f1 = rd32(header + HDR_BASE);
    u32 f5 = rd32(header + HDR_BASE + 16), size = (rd32(header + HDR_SIZE) & 0x1fffu) + 1;
    u32 pow2 = 1, base = f1 & 0x1ffff000u, mip = f5 & 0x1ffff000u;
    u32 fmt = f1 & 63u, bytes = cube_texel_bytes(fmt), stored, pitch, stride, k;
    ResolvedTexture entry = {0};
    entry.base = base;
    entry.header = header;
    entry.backing = RESOLVED_CUBE;
    if (!level) resolved_store(entry);
    if (!bytes || (level && !mip)) return;

    while (pow2 < size) pow2 <<= 1;
    stored = pow2;
    if (!level) {
        pitch = ((f0 >> 22) & 0x1ffu) << 5;
        if (pitch < size) pitch = (size + 31u) & ~31u;
        stride = cube_face_stride(size, pitch, bytes);
    } else {
        u32 align = (f0 >> 31) || bytes >= 8 ? 32u : 256u / bytes;
        base = mip;
        for (k = 1; k <= level; k++) {
            if (stored > 1) stored >>= 1;
            pitch = (stored + align - 1u) & ~(align - 1u);
            stride = cube_face_stride(stored, pitch, bytes);
            if (k == level || (stored <= 16 && (f5 & 0x800u))) break;
            base += 6u * stride;
        }
    }
    entry.base = (base + face * stride) & 0x1ffff000u;
    entry.backing = RESOLVED_FACE;
    entry.format = fmt == 54 ? 7 : fmt;
    entry.face = face;
    entry.level = level;
    entry.size = size >> level;
    if (!entry.size) entry.size = 1;
    resolved_store(entry);
}
