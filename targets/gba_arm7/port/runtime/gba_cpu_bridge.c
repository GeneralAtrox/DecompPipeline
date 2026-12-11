#include "gba_port.h"
#include "base.h"

enum { IRQ_RETURN = 0x00000100 };
static unsigned s_inside_irq;

static void irq_poll(gba_cpu_t *cpu)
{
    Gba *g = &gba_machine;
    uint32_t handler;
    gba_cpu_t saved;
    if (s_inside_irq || (cpu->ctl & 0x80) || !gba_irq_pending(g)) return;
    handler = gba_le32(g->iwram + 0x7ffc);
    if (!handler) return;
    saved = *cpu;
    s_inside_irq = 1;
    cpu->ctl = (cpu->ctl & 0x40) | 0x92;
    cpu->spsr = gba_cpsr(&saved);
    cpu->r[0] = 0x04000000;
    cpu->r[13] = 0x03007fa0;
    cpu->r[14] = IRQ_RETURN;
    gba_jump(cpu, handler, handler & 1);
    gba_run_until(cpu, IRQ_RETURN);
    s_inside_irq = 0;
    if (!cpu->halted) *cpu = saved;
}

void gba_cpu_tick(gba_cpu_t *cpu, unsigned cycles)
{
    Gba *g = &gba_machine;
    unsigned frame = g->frames;
    gba_step(g, cycles);
    if (g->frames != frame) gba_host_frame();
    irq_poll(cpu);
}

static void wait_cpu(gba_cpu_t *cpu)
{
    Gba *g = &gba_machine;
    while ((g->halted || (!s_inside_irq && gba_bios_waiting(g))) && !cpu->halted) {
        gba_cpu_tick(cpu, gba_next_event(g));
        if (!s_inside_irq) gba_bios_waiting(g);
    }
}

static void bus_tick(gba_cpu_t *cpu)
{
    /* The translator ABI currently charges peripheral progress at bus and
       dispatch boundaries. Generated code can also report explicit cycles. */
    gba_cpu_tick(cpu, 1);
}

uint32_t gba_r8(gba_cpu_t *cpu, uint32_t a)
{
    bus_tick(cpu);
    return gba_read8(&gba_machine, a);
}
uint32_t gba_r16(gba_cpu_t *cpu, uint32_t a)
{
    bus_tick(cpu);
    return gba_read16(&gba_machine, a);
}
uint32_t gba_r32(gba_cpu_t *cpu, uint32_t a)
{
    bus_tick(cpu);
    return gba_read32(&gba_machine, a);
}
void gba_w8(gba_cpu_t *cpu, uint32_t a, uint32_t v)
{
    bus_tick(cpu);
    gba_write8(&gba_machine, a, (uint8_t)v);
    wait_cpu(cpu);
}
void gba_w16(gba_cpu_t *cpu, uint32_t a, uint32_t v)
{
    bus_tick(cpu);
    gba_write16(&gba_machine, a, (uint16_t)v);
    wait_cpu(cpu);
}
void gba_w32(gba_cpu_t *cpu, uint32_t a, uint32_t v)
{
    bus_tick(cpu);
    gba_write32(&gba_machine, a, v);
    wait_cpu(cpu);
}

void gba_unhandled(gba_cpu_t *cpu, uint32_t address)
{
    const uint8_t *code = gba_guest_ptr(&gba_machine, address, cpu->t ? 2u : 4u);
    cpu->halted = 1;
    cpu->fault_pc = address;
    port_log("gba: no translated code at %08x (%s), opcode=%08x, lr=%08x, irq=%u\n",
             address, cpu->t ? "Thumb" : "ARM",
             code ? (cpu->t ? gba_le16(code) : gba_le32(code)) : 0u, cpu->r[14], s_inside_irq);
    port_exit("unhandled GBA guest address", PORT_EXIT_HALTED);
}

void gba_swi(gba_cpu_t *cpu, uint32_t n)
{
    uint32_t cpsr = gba_cpsr(cpu);
    gba_cpu_tick(cpu, 1);
    unsigned frame = gba_machine.frames;
    if (!gba_bios_swi(&gba_machine, n, cpu->r, &cpsr)) {
        port_log("gba: unhandled BIOS SWI %02x\n", n);
        port_exit("unhandled GBA BIOS call", PORT_EXIT_HALTED);
        return;
    }
    if (gba_machine.frames != frame) gba_host_frame();
    if (!n) {
        cpu->ctl = cpsr & 0xdf;
        cpu->n = cpu->z = cpu->c = cpu->v = cpu->spsr = 0;
        gba_jump(cpu, cpu->r[15], (cpsr >> 5) & 1);
        cpu->halted = 1; /* unwind translated calls to the dispatcher */
    } else {
        wait_cpu(cpu);
    }
}

void gba_cpu_run(void)
{
    gba_cpu_t cpu = {0};
    cpu.ctl = 0x1f;
    cpu.r[13] = 0x03007f00;
    cpu.pc = 0x08000000;
    for (;;) {
        wait_cpu(&cpu);
        gba_cpu_tick(&cpu, 1);
        if (!cpu.t && cpu.pc == 0x08000000 && gba_machine.rom_size >= 4) {
            uint32_t header = gba_le32(gba_machine.rom);
            if ((header & 0xff000000u) == 0xea000000u)
                cpu.pc = 0x08000008u + (uint32_t)((int32_t)(header << 8) >> 6);
        }
        gba_dispatch(&cpu);
        if (cpu.halted) {
            if (cpu.fault_pc) return;
            cpu.halted = 0;
        }
    }
}
