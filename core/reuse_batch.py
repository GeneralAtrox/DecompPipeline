"""The shared inputs of one list check of harnesses (core/job.reusable_harness with batch=).

Nearest existing: core/oracle_fresh.scan (one Stamper and one Signatures for a scan, but it lists stale harnesses by
kind and takes no part in job.reusable_harness's other checks); this holds the same two for the prepare list check.
"""
import os

from . import callee_drift, oracle_fresh, paths


class StatSigs(callee_drift.Signatures):
    """callee_drift.Signatures that reads a callee's harness again when its meta.json changes (size or mtime): a list
    check that prepares meanwhile (tools/prepare_list.py's callers-after-callees pass) judges a record against the new one."""

    def __call__(self, addr):
        try:
            st = (self.root / addr / "meta.json").stat()
            key = (st.st_mtime_ns, st.st_size)
        except OSError:
            key = None
        if self.cache.get(addr, (0, 0))[0] != key:
            self.cache[addr] = (key, callee_drift.own_signature(callee_drift._read(self.root / addr / "meta.json")))
        return self.cache[addr][1]


class ReuseBatch:
    """One list check's shared inputs: the Stamper (scripts, facts, catalog, hints names, vector overrides read once,
    as core/oracle_fresh.scan does) and the callees' harness signatures (each read once while its meta.json is the
    same). Without it every function of a list built both: 60 Toy Commander functions took 1.65 s, 6,607 about 2
    minutes (2026-12-01). Off with env DP_REUSE_BATCH=0 (make() then gives None and every call builds its own, as
    before). The stamper is a snapshot of the scripts: made for a list check, never kept across edits of them."""

    def __init__(self, cfg):
        self.stamper = oracle_fresh.Stamper(cfg, scan=True)
        self.sigs = StatSigs(paths.HARNESS)

    @classmethod
    def make(cls, cfg):
        return None if os.environ.get("DP_REUSE_BATCH") == "0" else cls(cfg)

    def today(self, addr):
        return self.stamper.today(addr)

    def verify(self):
        """The built-in check: a sample of the hashed scripts re-hashed from disk (raises if one changed mid-check)."""
        self.stamper.hashes.verify()
