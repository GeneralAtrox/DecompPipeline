"""Profiler samples as columns (FR-D7): base/perf.c's samples file read in bulk, for the reports that walk every sample.

perf_report.read_samples makes one 8-field tuple per sample, and the 60 fps check (perf_late.py) and the nativiser report
(nativiser_report.py, nativiser_threads.py) then name, bucket and charge every sample one by one. Here the fields are numpy
columns, each distinct call stack and host-caller chain is a number, and a report groups the samples by the fields its
rules read, runs those rules once per distinct group and counts. Sums keep their old bytes: an accumulator that took the
same time step k times is set to that step added k times in order (Rep), and every dict is filled in the order of its
first sample, so the reports' output files are byte-identical. DP_PERF_FAST_REPORT=0 runs the per-sample code instead.

Nearest existing: perf_report.read_samples - the same file, but one tuple per sample (bulk decode into those tuples was
tried on 2026-11-29 and gained nothing: the per-sample consumers are the cost), so it stays the reader for perf.py.
"""
import array
import os
import struct

import numpy as np

STEP = np.uint64(0x100000001B3)
SEED = np.uint64(0x9E3779B97F4A7C15)


def fast():
    """DP_PERF_FAST_REPORT: on unless set to 0."""
    return os.environ.get("DP_PERF_FAST_REPORT", "1") != "0"


class Cols:
    """read_samples' fields as columns: t, tick, vblank, thread, section, busy, off, insys, sid (stack id: stacks[sid]),
    cid (host-caller chain id: callers[cid]), slen (stack length); top, second and bottom of each stack (-1: none)."""

    def __init__(self, path):
        data = open(path, "rb").read()
        magic, size, period, nsec, nwords = struct.unpack_from("<5I", data, 0)
        if magic != 0x31465250:
            raise ValueError(f"{path}: not a perf sample file")
        pos = 20
        self.sections = [data[pos + 32 * i:pos + 32 * i + 32].split(b"\0")[0].decode("ascii", "replace") for i in range(nsec)]
        pos += 32 * nsec
        a = array.array("I")
        a.frombytes(data[pos:pos + 4 * nwords])  # as read_samples: a cut file ends where its words end
        self.period_us, self.image_size, n = period, size, len(a)
        starts, i = array.array("q"), 0
        add = starts.append
        while i + 5 <= n:  # the records are back to back, each as long as its meta says
            add(i)
            m = a[i + 3]
            i += 5 + ((m >> 16) & 0xff) + ((m >> 24) & 0xf)
        w = np.frombuffer(a, dtype=np.uint32) if n else np.zeros(0, dtype=np.uint32)
        s = np.frombuffer(starts, dtype=np.int64) if len(starts) else np.zeros(0, dtype=np.int64)
        self.n = len(s)
        self.t, self.tick, self.vblank = (w[s + k].astype(np.int64) for k in range(3))
        meta, where = w[s + 3].astype(np.int64), w[s + 4].astype(np.int64)
        self.thread, self.section = meta & 0x7f, (meta >> 8) & 0xff
        self.busy = (meta & 0x80) != 0
        if self.n and not self.busy.any():
            self.busy[:] = True  # a file from before the bit: every sample counts as run
        self.where, self.off, self.insys = where, where & 0x7fffffff, where >> 31 != 0
        depth = (meta >> 16) & 0xff
        self.slen = np.clip(np.minimum(depth, n - (s + 5)), 0, None)  # a cut last record keeps what it has, as the slices did
        clen = np.clip(np.minimum((meta >> 24) & 0xf, n - (s + 5 + depth)), 0, None)
        self.sid, self.stacks = runs(w, s + 5, self.slen)
        self.cid, self.callers = runs(w, s + 5 + depth, clen)
        self.unrecorded = not clen.any()  # read_samples' callers all empty: nativiser_threads treats them as not recorded
        ends = [(st[-1] if st else -1, st[-2] if len(st) > 1 else -1, st[0] if st else -1) for st in self.stacks]
        e = np.array(ends, dtype=np.int64).reshape(-1, 3)
        self.top, self.second, self.bottom = (e[:, k][self.sid] if self.n else np.zeros(0, dtype=np.int64) for k in range(3))

    def row(self, i):
        """read_samples' tuple of sample i."""
        return (int(self.t[i]), int(self.tick[i]), int(self.vblank[i]), int(self.thread[i]), int(self.section[i]),
                int(self.off[i]), bool(self.insys[i]), self.stacks[self.sid[i]])


def runs(w, base, ln):
    """(id per sample, [tuple per id]) of the word runs w[base:base+ln]: equal runs share an id (a hash, checked word by word)."""
    if not len(base):
        return np.zeros(0, dtype=np.int64), [()]
    h = ln.astype(np.uint64) * SEED
    cols = [np.flatnonzero(ln > c) for c in range(int(ln.max()))]
    for c, s in enumerate(cols):
        h[s] = (h[s] ^ w[base[s] + c].astype(np.uint64)) * STEP
    _u, first, ids = np.unique(h, return_index=True, return_inverse=True)
    ids = ids.reshape(-1)
    rep = first[ids]
    assert (ln[rep] == ln).all() and all((w[base[s] + c] == w[base[rep[s]] + c]).all() for c, s in enumerate(cols)), \
        "two different stacks share a hash"
    return ids, [tuple(w[b:b + k].tolist()) for b, k in zip(base[first].tolist(), ln[first].tolist())]


def key(*cols):
    """(id per sample, first sample per id, samples per id) of the distinct combinations of the columns; ids are numbered
    in the order of their first sample, so a loop over the ids meets them as the per-sample loop did."""
    ids = None
    for c in cols:
        u, inv = np.unique(c, return_inverse=True)
        inv = inv.reshape(-1)
        ids = inv if ids is None else ids * len(u) + inv
        if ids.max(initial=0) > 1 << 40:  # keep the combined number small
            ids = np.unique(ids, return_inverse=True)[1].reshape(-1)
    _u, first, inv, cnt = np.unique(ids, return_index=True, return_inverse=True, return_counts=True)
    order = np.argsort(first, kind="stable")
    rank = np.empty(len(order), dtype=np.int64)
    rank[order] = np.arange(len(order))
    return rank[inv.reshape(-1)], first[order], cnt[order]


class Rep:
    """The value of `x += step` done k times from 0, exactly as the per-sample loop summed it (numpy's cumsum adds in order)."""

    def __init__(self):
        self.tabs = {}

    def __call__(self, step, k):
        if isinstance(step, int) or not k:
            return step * k
        tab = self.tabs.get(step)
        if tab is None or len(tab) < k:
            tab = self.tabs[step] = np.cumsum(np.full(max(k, 1 << 16), step, dtype=np.float64)).tolist()
            assert tab[2] == (step + step) + step
        return tab[k - 1]


def fold(roots, labels, counts, steps, rep):
    """Fills each root as `root[path...] += step` per sample would: labels[k] is key k's list of (root name, path) (keys in
    first-sample order), counts[k] its samples, steps(root name, path) the step. Values are set in first-sample order."""
    tot = {}
    for labs, c in zip(labels, counts):
        for lab in labs:
            tot[lab] = tot.get(lab, 0) + c
    for (name, path), c in tot.items():
        d = roots[name]
        for p in path[:-1]:
            d = d[p]
        d[path[-1]] = rep(steps(name, path), c)


def group(mask, *cols):
    """[(values tuple, count)] of the distinct column values over the masked samples, in first-sample order."""
    sel = np.flatnonzero(mask)
    if not len(sel):
        return []
    ids, first, cnt = key(*(c[sel] for c in cols))
    vals = [c[sel][first].tolist() for c in cols]
    return list(zip(zip(*vals), cnt.tolist()))


def stack_counts(c, mask, by=None):
    """{(by value, guest address): samples whose stack holds it} over the masked samples (each address once a sample)."""
    out = {}
    for (g, sid), k in group(mask, c.thread if by is None else by, c.sid):
        for a in set(c.stacks[sid]):
            out[(g, a)] = out.get((g, a), 0) + k
    return out


class LateCats:
    """perf_late.analyse's samples: category() once per distinct (thread, section, offset, system, busy, tick != 0, top of
    stack), then each window and the game thread's share from the per-sample category numbers."""

    def __init__(self, c, nm, category):
        self.times = c.t.tolist()
        ids, first, cnt = key(c.thread | c.section << 7 | c.insys.astype(np.int64) << 15 | c.busy.astype(np.int64) << 16
                              | (c.tick != 0).astype(np.int64) << 17 | c.off << 18, c.top)
        self.cats = []
        for i in first.tolist():  # the key holds every field category() reads (of the stack, its top only)
            self.cats.append(category(c.row(i), bool(c.busy[i]), c.sections, nm))
        self.pos, self.ids = {}, {}
        for th in (0, 1):
            p = np.flatnonzero(c.thread == th)
            self.pos[th], self.ids[th] = p.tolist(), ids[p].tolist()
        g0 = group(c.thread == 0, ids)
        self.share_counts = [(self.cats[k][0], n) for (k,), n in g0]

    def window(self, t0, t1, thread):
        """The categories of `thread`'s samples in the old window (bisect on the times of all samples), in order."""
        import bisect
        i, j = bisect.bisect_right(self.times, t0), bisect.bisect_right(self.times, t1)
        p = self.pos.get(thread, [])
        lo, hi = bisect.bisect_left(p, i), bisect.bisect_left(p, j)
        cats, ids = self.cats, self.ids[thread]
        return [cats[k] for k in ids[lo:hi]]

    def share(self, counter):
        """The game thread's waiting / system / work counts, keys in first-sample order."""
        for c, k in self.share_counts:
            counter["waiting" if c.startswith("wait") else "the system (OS)" if c.startswith("OS") else "work"] += k
        return counter
