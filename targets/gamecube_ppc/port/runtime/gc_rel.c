/* Resolve the fixed addresses used to translate REL modules to sections linked by the guest OS.
 * Nearest existing: targets/gamecube_ppc/tools/gcrel.py places and relocates the same sections for translation. */
#include "gc.h"

enum { MODULE_LIST_LIMIT = 256u };
static const u32 OS_MODULE_LIST = 0x800030c8u;

static int live_ram(u32 address, u32 size)
{
    u32 offset = address - 0x80000000u;
    return offset < GC_MEM1_SIZE && size <= GC_MEM1_SIZE - offset;
}

static u32 section_address(u32 module, const GcRelSection *section)
{
    u32 table = rd32(module + 0x10u);
    if (section->index >= rd32(module + 0xcu)) return 0;
    if (!live_ram(table, (section->index + 1u) * 8u)) return 0;
    u32 slot = table + section->index * 8u;
    if (rd32(slot + 4u) != section->size) return 0;
    u32 addr = rd32(slot) & ~1u;
    return live_ram(addr, section->size) ? addr : 0;
}

static u32 module_address(u32 id)
{
    u32 module = rd32(OS_MODULE_LIST);
    for (u32 n = 0; n < MODULE_LIST_LIMIT && live_ram(module, 0x14u); n++, module = rd32(module + 4u)) {
        if (rd32(module) == id) return module;
    }
    return 0;
}

u32 gc_rel_addr(u32 address)
{
    for (unsigned i = 0; i < gc_rel_section_count; i++) {
        const GcRelSection *section = &gc_rel_sections[i];
        if (address - section->address >= section->size) continue;
        u32 module = module_address(section->module);
        u32 live = module ? section_address(module, section) : 0;
        if (live) return live + (address - section->address);
        gc_stop("rel_section", "the translated address has no loaded REL section", address);
    }
    return address;
}

u32 gc_rel_entry(u32 address)
{
    if (!gc_rel_section_count) return address;
    u32 module = rd32(OS_MODULE_LIST);
    for (u32 n = 0; n < MODULE_LIST_LIMIT && live_ram(module, 0x14u); n++, module = rd32(module + 4u)) {
        u32 id = rd32(module);
        for (unsigned i = 0; i < gc_rel_section_count; i++) {
            const GcRelSection *section = &gc_rel_sections[i];
            if (!section->executable || section->module != id) continue;
            u32 live = section_address(module, section);
            if (live && address - live < section->size) return section->address + (address - live);
        }
    }
    return address;
}
