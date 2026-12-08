"""Developer check of the translator's own decoder against a reference disassembler, over every instruction the
function walk reaches in a workspace: sizes must agree for all of them, mnemonics for the translated subset.

usage: python check_decoder.py WORKSPACE
The reference is the capstone Python package when this machine has it (the 2026-12-05 census used it). It is a
development aid only: nothing of it is imported by the translator, the judge or any code a game ships, and the
check says so and exits 0 without it. Exit 1 on any disagreement.
"""
import collections
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "translator"))
from xbx86 import func, workspace  # noqa: E402


def main():
    try:
        import capstone
    except ImportError:
        print("check_decoder: capstone is not installed here; nothing compared")
        return 0
    ws = workspace.Workspace(sys.argv[1])
    cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    n = named = 0
    bad = collections.Counter()
    first = []
    for addr in ws.starts:
        for a, ins in func.walk(ws, addr, ws.limit(addr)).insns.items():
            ref = next(cs.disasm_lite(bytes(ws.buf[a - ws.base:a - ws.base + 15]), a), None)
            n += 1
            if ref is None or ref[1] != ins.size:
                bad["size"] += 1
                first.append("%08x size %d, reference %s" % (a, ins.size, ref and ref[1]))
            elif ins.mn is not None:
                named += 1
                if ref[2].replace("sal", "shl") != ins.mn:
                    bad["mnemonic"] += 1
                    first.append("%08x %s, reference %s" % (a, ins.mn, ref[2]))
    print("check_decoder: %d instructions, %d with a translated mnemonic, disagreements %s" % (n, named, dict(bad)))
    for ln in first[:20]:
        print("  " + ln)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
