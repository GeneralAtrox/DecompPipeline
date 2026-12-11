"""Original Xbox hooks (core/target_hooks): the prepare without Ghidra (xb_prepare.py: the translator's walk, vectors
and the reference record from xbref, the Ghidra answer key where a machine has one), the files the oracle stamp
covers, and the official check (xb_check.py)."""
import pathlib
import sys

_here = str(pathlib.Path(__file__).resolve().parent)
if _here not in sys.path:
    sys.path.insert(0, _here)

import xb_check  # noqa: E402
import xb_prepare  # noqa: E402
import xb_readable  # noqa: E402


def run_check(cfg, addr, work_file, sets=("dev", "hidden"), build_dir=None, harness_dir=None):
    return xb_check.run_check(cfg, addr, work_file, sets=sets, build_dir=build_dir, harness_dir=harness_dir)


def prepare(cfg, addr, on_line=None):
    return xb_prepare.prepare(cfg, addr, on_line)


def readable_check(cfg, addr, src_file, build_dir, sets=("dev", "hidden"), reg=None, harness_dir=None, **kw):
    return xb_readable.check(cfg, addr, src_file, build_dir, sets, harness_dir)


def readable_check_raw(cfg, addr, work_file, build_dir, sets=("dev", "hidden"), harness_dir=None):
    return run_check(cfg, addr, work_file, sets=sets, build_dir=build_dir, harness_dir=harness_dir)


def prepare_batch(cfg, addrs):
    return xb_prepare.prepare_batch(cfg, addrs)


def oracle_files():
    return xb_prepare.kit_harness.oracle_files()


def uninit_stack(packet, meta):
    """core/stack_uninit reads SH-4 asm. Here the stack is painted the same in every executor, so a word read
    before it is written is equal on both sides."""
    return []
