"""The GBA ARM7TDMI translator's equivalence oracle: assembles the programs in gba_equiv_progs (hand-written ARM and
Thumb coverage plus seeded random sequences), translates them with gba_translate, builds the C with MSVC at /W4 /WX
against rt/gba_cpu.h and a flat-memory harness, runs every program from many starting register/flag sets, and
compares r0-r14, N Z C V, T, the control byte, halts and a CRC of all of EWRAM and IWRAM with gba_ref_interp.
Exit 0 when every run matches bit for bit and the build had no warning; 1 otherwise, naming the first runs that
differ. Work goes to <repo>/.work/tmp/gba_equiv-<pid> and is deleted afterwards unless --keep.

    py -3.12 targets/gba_arm7/translator/gba_equiv.py [--seeds 1 2 3] [--cases 8] [--keep]

Nearest existing: targets/gamecube_ppc/translator/tools/dp_judge.py - judges translated PowerPoint functions against
recorded Dolphin packets per function; no ARM, and the GBA oracle needs no recorded state, only the interpreter.
"""
import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import zlib

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

import gba_equiv_progs as progs  # noqa: E402
from gba_ref_interp import Interp, SENTINEL  # noqa: E402
from gba_translate import translate  # noqa: E402

SP0 = 0x03007F00
HARNESS = r"""#define _CRT_SECURE_NO_WARNINGS
#include "gba_cpu.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint8_t *rom;
static uint32_t rom_len;
static uint8_t ewram[0x40000], iwram[0x8000];

static uint8_t *at(uint32_t a, uint32_t n, int write)
{
    if (a - 0x02000000u <= sizeof ewram - n) return ewram + (a - 0x02000000u);
    if (a - 0x03000000u <= sizeof iwram - n) return iwram + (a - 0x03000000u);
    if (!write && rom_len >= n && a - 0x08000000u <= rom_len - n) return rom + (a - 0x08000000u);
    return NULL;
}

static uint32_t rd(uint32_t a, uint32_t n)
{
    uint8_t *p = at(a, n, 0);
    uint32_t v = 0u, k;
    if (!p) return 0u;
    for (k = 0u; k < n; k++) v |= (uint32_t)p[k] << (8u * k);
    return v;
}

static void wr(uint32_t a, uint32_t n, uint32_t v)
{
    uint8_t *p = at(a, n, 1);
    uint32_t k;
    if (!p) return;
    for (k = 0u; k < n; k++) p[k] = (uint8_t)(v >> (8u * k));
}

uint32_t gba_r8(gba_cpu_t *cpu, uint32_t a) { (void)cpu; return rd(a, 1u); }
uint32_t gba_r16(gba_cpu_t *cpu, uint32_t a) { (void)cpu; return rd(a, 2u); }
uint32_t gba_r32(gba_cpu_t *cpu, uint32_t a) { (void)cpu; return rd(a, 4u); }
void gba_w8(gba_cpu_t *cpu, uint32_t a, uint32_t v) { (void)cpu; wr(a, 1u, v); }
void gba_w16(gba_cpu_t *cpu, uint32_t a, uint32_t v) { (void)cpu; wr(a, 2u, v); }
void gba_w32(gba_cpu_t *cpu, uint32_t a, uint32_t v) { (void)cpu; wr(a, 4u, v); }
void gba_swi(gba_cpu_t *cpu, uint32_t n) { cpu->r[0] = cpu->r[0] * 3u + n; cpu->r[1] ^= cpu->r[0]; }
void gba_unhandled(gba_cpu_t *cpu, uint32_t addr) { cpu->halted = 1u; cpu->fault_pc = addr; }

static uint32_t crc(uint32_t c, const uint8_t *p, size_t n)
{
    size_t i;
    int k;
    c = ~c;
    for (i = 0; i < n; i++) {
        c ^= p[i];
        for (k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
    }
    return ~c;
}

int main(int argc, char **argv)
{
    FILE *f, *cs;
    unsigned entry, flags, v, k;
    if (argc < 3 || !(f = fopen(argv[1], "rb")) || !(cs = fopen(argv[2], "r"))) return 2;
    fseek(f, 0, SEEK_END);
    rom_len = (uint32_t)ftell(f);
    fseek(f, 0, SEEK_SET);
    rom = malloc(rom_len);
    if (!rom || fread(rom, 1, rom_len, f) != rom_len) return 2;
    while (fscanf(cs, "%x", &entry) == 1) {
        gba_cpu_t cpu;
        memset(&cpu, 0, sizeof cpu);
        memset(ewram, 0, sizeof ewram);
        memset(iwram, 0, sizeof iwram);
        for (k = 0; k < 13; k++) { if (fscanf(cs, "%x", &v) != 1) return 2; cpu.r[k] = v; }
        if (fscanf(cs, "%x", &flags) != 1) return 2;
        cpu.n = flags >> 3 & 1u; cpu.z = flags >> 2 & 1u; cpu.c = flags >> 1 & 1u; cpu.v = flags & 1u;
        cpu.ctl = 0x1Fu;
        cpu.r[13] = 0x%SP%u;
        cpu.r[14] = 0x%SENT%u;
        gba_jump(&cpu, entry, entry & 1u);
        gba_run_until(&cpu, 0x%SENT%u);
        for (k = 0; k < 15; k++) printf("%08x ", cpu.r[k]);
        printf("%u%u%u%u t%u ctl%02x h%u f%08x crc%08x\n", cpu.n, cpu.z, cpu.c, cpu.v, cpu.t, cpu.ctl, cpu.halted,
               cpu.fault_pc, crc(crc(0u, ewram, sizeof ewram), iwram, sizeof iwram));
    }
    return 0;
}
""".replace("%SP%", "%08X" % SP0).replace("%SENT%", "%08X" % SENTINEL)


def ref_line(rom, entry, regs, flags):
    it = Interp(rom)
    s = it.cpu
    s.r[:13] = regs
    s.r[13] = SP0
    s.n, s.z, s.c, s.v = flags >> 3 & 1, flags >> 2 & 1, flags >> 1 & 1, flags & 1
    it.run(entry, s.r[:13])
    ram = zlib.crc32(bytes(it.mem.iwram), zlib.crc32(bytes(it.mem.ewram)))
    return ("".join("%08x " % x for x in s.r[:15]) + "%d%d%d%d t%d ctl%02x h%d f%08x crc%08x"
            % (s.n, s.z, s.c, s.v, s.t, s.ctl, s.halted, s.fault, ram))


def build(work, src):
    sys.path.insert(0, str(ROOT))
    from core import toolcfg
    cfg = toolcfg.load(ROOT)
    bat = cfg.get("vcvars")
    if not bat or not pathlib.Path(bat).is_file():
        sys.exit("no Visual Studio vcvars64.bat in config.local.json")
    (work / "gen.c").write_text(src, encoding="utf-8")
    (work / "harness.c").write_text(HARNESS, encoding="utf-8")
    pin = "".join(" " + a for a in toolcfg.vcvars_args(cfg))
    cmd = (f'cmd /d /s /c ""{bat}"{pin} >nul 2>&1 && cl /nologo /std:c11 /W4 /WX /O2 /I"{HERE / "rt"}" '
           f'harness.c gen.c /Fe:eq.exe"')
    env = dict(os.environ, TEMP=str(work), TMP=str(work))
    r = subprocess.run(cmd, cwd=work, capture_output=True, text=True, errors="replace", timeout=600, env=env)
    return r.returncode == 0 and (work / "eq.exe").is_file(), r.stdout[-3000:]


def check_seed(work, seed, ncases):
    rom, entries = progs.build(seed)
    (src,), summary = translate(rom, [(e & ~1, bool(e & 1)) for _, e in entries])
    ok, log = build(work, src)
    if not ok:
        return False, ["seed %d: MSVC /W4 /WX build failed:" % seed, log], summary, 0
    (work / "rom.bin").write_bytes(rom)
    runs = [(name, e, regs, fl) for name, e in entries for regs, fl in progs.cases(seed, ncases)]
    (work / "cases.txt").write_text("".join("%x %s %x\n" % (e, " ".join("%x" % r for r in regs), fl)
                                            for _, e, regs, fl in runs), encoding="ascii")
    r = subprocess.run([str(work / "eq.exe"), str(work / "rom.bin"), str(work / "cases.txt")], capture_output=True,
                       text=True, timeout=300)
    got = r.stdout.splitlines()
    bad = []
    for k, (name, e, regs, fl) in enumerate(runs):
        want = ref_line(rom, e, regs, fl)
        have = got[k] if k < len(got) else "<missing>"
        if want != have or " h0 " not in want:
            bad.append("seed %d %s case %d\n  ref %s\n  c   %s" % (seed, name, k % ncases, want, have))
    return not bad, bad[:4], summary, len(runs)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", type=int, nargs="*", default=[1, 2, 3])
    ap.add_argument("--cases", type=int, default=8)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args(argv)
    work = ROOT / ".work" / "tmp" / ("gba_equiv-%d" % os.getpid())
    work.mkdir(parents=True, exist_ok=True)
    total, fails = 0, 0
    try:
        for seed in a.seeds:
            ok, notes, summary, n = check_seed(work, seed, a.cases)
            total += n
            fails += not ok
            print("seed %d: %s, %d runs; %d functions (%d Thumb), %d instructions, %d jump tables"
                  % (seed, "MATCH" if ok else "DIFFER", n, summary["functions"], summary["thumb"],
                     summary["instructions"], summary["jump_tables"]))
            for line in notes:
                print(line)
    finally:
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    print("verdict: %s (%d runs, MSVC /W4 /WX clean build per seed)" % ("PASS" if not fails else "FAIL", total))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
