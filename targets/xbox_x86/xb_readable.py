"""Judge hand-written, named Xbox C with the normal XbCpu entry ABI.

Define `void xb_readable_entry(XbCpu *cpu)` and use named types and helpers
in the body. The entry adapter lets the existing runner check all observable
guest state, including the stack and any LTCG register arguments.

Nearest existing: xb_check.py builds and judges the stateful entry; this
adapter supplies that entry for a readable source file.
"""
import pathlib
import tempfile

import xb_check


def check(cfg, addr, src_file, build_dir, sets, harness_dir):
    from core import readable

    source = pathlib.Path(src_file).read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="xb-readable-") as tmp:
        unit = pathlib.Path(tmp) / f"{addr}.c"
        unit.write_text('#include "rd_rt.h"\n'
                        "static void xb_readable_entry(XbCpu *cpu);\n"
                        f"void xb_fn_{addr}(XbCpu *cpu) {{ xb_readable_entry(cpu); }}\n"
                        + source, encoding="utf-8")
        return xb_check.run_check(cfg, addr, unit, sets=sets, build_dir=build_dir, harness_dir=harness_dir,
                                  include_dirs=(readable.INCLUDE, xb_check.HERE / "runtime_rd"))
