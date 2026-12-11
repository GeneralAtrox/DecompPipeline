/* BIOS data transforms, included by gba_bios.c. */
typedef struct Output {
    Gba *g;
    uint32_t start, size;
    unsigned pending, halfwords;
} Output;

static void emit(Output *o, unsigned byte)
{
    uint32_t addr = o->start + o->size;
    if (!o->halfwords) gba_write8(o->g, addr, (uint8_t)byte);
    else if (o->size & 1u) gba_write16(o->g, addr - 1, (uint16_t)(o->pending | (byte << 8)));
    else o->pending = byte;
    ++o->size;
}

static void unpack(Gba *g, uint32_t src, uint32_t dst, unsigned type, unsigned vram)
{
    uint32_t hdr = gba_read32(g, src), length = hdr >> 8;
    Output out = {g, vram ? dst & ~1u : dst, 0, 0, vram};
    if (src < 0x02000000 || (hdr & 0xf0) != type) return;
    src += 4;
    while (out.size < length) {
        unsigned flags = gba_read8(g, src++);
        if (type == 0x10) {
            for (unsigned mask = 128; mask && out.size < length; mask >>= 1) {
                unsigned a = gba_read8(g, src++);
                if (flags & mask) {
                    unsigned b = gba_read8(g, src++);
                    unsigned count = (a >> 4) + 3, distance = ((a & 15u) << 8) + b + 1;
                    if (distance > out.size) return;
                    while (count-- && out.size < length) {
                        uint32_t from = out.size - distance;
                        emit(&out, gba_read8(g, out.start + from));
                    }
                } else {
                    emit(&out, a);
                }
            }
        } else {
            unsigned repeat = flags & 0x80u;
            unsigned count = (flags & 127u) + (repeat ? 3u : 1u);
            unsigned byte = repeat ? gba_read8(g, src++) : 0;
            while (count-- && out.size < length)
                emit(&out, repeat ? byte : gba_read8(g, src++));
        }
    }
}

static void bit_unpack(Gba *g, const uint32_t r[16])
{
    uint32_t src = r[0], dst = r[1], info = r[2], word = 0;
    unsigned length = gba_read16(g, info);
    unsigned in = gba_read8(g, info + 2), out = gba_read8(g, info + 3), bits = 0;
    uint32_t offset = gba_read32(g, info + 4);
    if (src < 0x02000000 || !in || in > 8 || (in & (in - 1)) ||
        out < in || out > 32 || (out & (out - 1))) return;
    for (unsigned i = 0; i < length; ++i) {
        unsigned byte = gba_read8(g, src + i);
        for (unsigned shift = 0; shift < 8; shift += in) {
            uint32_t value = (byte >> shift) & ((1u << in) - 1);
            if (value || (offset >> 31)) value += offset & 0x7fffffff;
            word |= value << bits;
            bits += out;
            if (bits == 32) {
                gba_write32(g, dst, word);
                dst += 4;
                bits = 0;
                word = 0;
            }
        }
    }
}

static void huff_unpack(Gba *g, uint32_t src, uint32_t dst)
{
    uint32_t hdr = gba_read32(g, src), table = src + 4, root = table + 1;
    uint32_t end = table + (gba_read8(g, table) + 1u) * 2, node = root;
    uint32_t input = end, stream = 0, word = 0;
    unsigned available = 0, filled = 0, width = hdr & 15;
    unsigned words = ((hdr >> 8) + 3) / 4;
    if (src < 0x02000000 || (hdr & 0xf0) != 0x20 || (width != 4 && width != 8)) return;
    while (words) {
        unsigned branch, descriptor;
        if (!available) {
            unsigned rotate = (input & 3) * 8;
            stream = gba_read32(g, input);
            if (rotate) stream = (stream >> rotate) | (stream << (32 - rotate));
            input += 4;
            available = 32;
        }
        branch = stream >> 31;
        stream <<= 1;
        --available;
        descriptor = gba_read8(g, node);
        node = (node & ~1u) + ((descriptor & 63u) + 1) * 2 + branch;
        if (node >= end) return;
        if (descriptor & (0x80u >> branch)) {
            word |= (uint32_t)(gba_read8(g, node) & ((1u << width) - 1)) << filled;
            node = root;
            filled += width;
            if (filled == 32) {
                gba_write32(g, dst, word);
                dst += 4;
                --words;
                filled = 0;
                word = 0;
            }
        }
    }
}

static void diff_unfilter(Gba *g, uint32_t src, uint32_t dst, unsigned swi)
{
    uint32_t hdr = gba_read32(g, src), size = hdr >> 8;
    unsigned value = 0;
    src += 4;
    if (src < 0x02000004 || (hdr & 255u) != (swi == 0x18 ? 0x82u : 0x81u)) return;
    if (swi == 0x18) {
        for (uint32_t i = 0; i + 1 < size; i += 2) {
            value += gba_read16(g, src + i);
            gba_write16(g, dst + i, (uint16_t)value);
        }
    } else {
        Output out = {g, dst, 0, 0, swi == 0x17};
        for (uint32_t i = 0; i < size; ++i) {
            value = (value + gba_read8(g, src + i)) & 255u;
            emit(&out, value);
        }
    }
}
