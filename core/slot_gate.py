"""Which Ghidra slot a prepare takes (core/ghidra.slot), and how many of a process's slots wait for a token at once.

Why: a pool is as wide as the cores (prepare_list --slots, tools/machine_size), but memory and the other games decide
how many tokens a game gets (core/ghidra_broker). Each slot thread took a free slot, made its read-only project copy
(ghidra._refresh_copy) and then waited for a token: on MAGNUS (3 games, 12-wide pools) 36 slot threads for about 4
tokens; at 64 cores 64 copies and 64 waiters per game, for the 2-3 tokens its share is (.work/linuxproof/TIME_ACCOUNT.md,
sections 3-4).

The rule, with slot servers on (config "ghidra_serve"): a slot whose server runs (warm) is taken as before. A slot
without one (cold: its prepare starts a server, so it waits for a token first) is taken only while fewer than
ghidra_serve "cold_waiters" (4) of this process's cold slots wait for their token; the rest wait here, without a copy,
a ticket or a poll, until a warm slot frees or a cold one is granted (ghidra_server.on_lease). 0: no limit. Without
slot servers, or for the master (slot 0), nothing changes. Slots are taken lowest first, so copies already made are
reused. Scheduling only: nothing a prepare, the oracle or the judge computes reads it.

Nearest existing: core/ghidra.slot - the slot reservation itself; core/ghidra.py is over its size cap, so the gate
lives here.
"""
from . import ghidra_server

cold = set()  # this process's cold slots whose server has no token yet
_cond = []    # core/ghidra's _SLOT_COND, set by take()


def _granted(slot):
    if _cond:
        with _cond[0]:
            cold.discard(slot)
            _cond[0].notify_all()


def take(cfg, n, first, stop_flag, cond, busy, draining, order):
    """Reserve a free slot in first..n-1 (ghidra._order) and return it; see the module's docstring for the gate."""
    if not _cond:
        _cond.append(cond)
        ghidra_server.on_lease = _granted
    s = ghidra_server.settings(cfg)
    gate = int(s.get("cold_waiters") or 0) if s["enabled"] else 0
    while True:
        # taken before cond: up() waits on ghidra_server's lock, which a server's start or close holds
        warm = {i for i in range(1, n) if ghidra_server.up(i)} if s["enabled"] else set()
        with cond:
            free = [i for i in range(first, n) if i not in busy]
            if free and not draining[0]:
                i = order(cfg, free, warm)[0]
                if not gate or i == 0 or i in warm or len(cold) < gate:
                    busy.add(i)
                    if gate and i and i not in warm:
                        cold.add(i)
                    return i
            if stop_flag is not None and stop_flag.is_set():
                raise RuntimeError("stopped while waiting for a Ghidra slot")
            cond.wait(5.0)  # a slot given back or a cold one granted notifies at once


def release(slot):
    """Under ghidra's _SLOT_COND, as the slot is given back."""
    cold.discard(slot)
