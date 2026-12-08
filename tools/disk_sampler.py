r"""Disk activity of the drive that holds a workspace, one cheap sample at a time (used by tools/run_timing.py).

Why: a 16-core server running several games at once may be limited by its disk, not its cores, and nothing showed it.
Method: the Windows PDH API through ctypes (English counter names, so any language of Windows works), no install:
  \LogicalDisk(D:)\Disk Read Bytes/sec, Disk Write Bytes/sec, Disk Reads/sec, Disk Writes/sec, Avg. Disk Queue Length, % Disk Time
PDH computes each rate between two collections, so a sample is the average since the previous sample (cost: well under
1 ms). If PDH is unavailable, psutil.disk_io_counters(perdisk) gives MB/s and operations/s from its byte and count deltas
(queue length and % disk time are then None). On Linux /proc/diskstats gives all five (busy % from io_ticks, queue from time_in_queue) for the
block device that holds the path. If neither works, available is False and why says so: not measured.

usage: py -3.12 tools/disk_sampler.py [PATH] [SECONDS]    (samples every 2 s and prints the numbers; default: system drive, 30 s)

Nearest existing: tools/run_timing.py's own Sampler - CPU and process counts only; core/ghidra_broker.py - psutil use for slots.
"""
import ctypes
import os
import shutil
import sys
import time

COUNTERS = {"read_mbs": ("Disk Read Bytes/sec", 1 / 1048576), "write_mbs": ("Disk Write Bytes/sec", 1 / 1048576),
            "reads": ("Disk Reads/sec", 1), "writes": ("Disk Writes/sec", 1), "queue": ("Avg. Disk Queue Length", 1),
            "busy_pct": ("% Disk Time", 1)}
KEYS = ("read_mbs", "write_mbs", "ops", "queue", "busy_pct")


class _Val(ctypes.Structure):
    _fields_ = [("status", ctypes.c_ulong), ("pad", ctypes.c_ulong), ("value", ctypes.c_double)]


def diskstats_row(text, name):
    """(read bytes, write bytes, ops, io_ticks ms, time_in_queue ms) of device `name` in /proc/diskstats text, or None (sectors are 512 bytes)."""
    for ln in text.splitlines():
        f = ln.split()
        if len(f) >= 14 and f[2] == name:
            return int(f[5]) * 512, int(f[9]) * 512, int(f[3]) + int(f[7]), int(f[12]), int(f[13])
    return None


def linux_device(path):
    """Name of the block device (partition or whole disk, as the kernel lists it) holding path, from st_dev; raises OSError when there is
    none (overlay, tmpfs and btrfs report major 0)."""
    st = os.stat(str(path))
    mj, mn = os.major(st.st_dev), os.minor(st.st_dev)
    if mj == 0:
        raise OSError("no block device (st_dev major 0)")
    return os.path.basename(os.path.realpath("/sys/dev/block/%d:%d" % (mj, mn)))


def drive_of(path):
    d = os.path.splitdrive(os.path.abspath(str(path)))[0]
    return d.upper() if d else None


def tree_gb(path, budget_s=4.0):
    """Size of a folder in GB, or None if the walk would take longer than budget_s (the sampler never stalls)."""
    end, tot, stack = time.time() + budget_s, 0, [str(path)]
    while stack:
        if time.time() > end:
            return None
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            tot += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return round(tot / 2 ** 30, 2)


def free_gb(path):
    try:
        return round(shutil.disk_usage(str(path)).free / 2 ** 30, 2)
    except OSError:
        return None


class DiskSampler:
    """sample() -> {read_mbs, write_mbs, ops, queue, busy_pct} averaged since the last call, or None; why says what failed."""

    def __init__(self, path):
        self.drive, self.why, self.mode, self.h, self.ctr = drive_of(path), None, None, None, {}
        if os.name != "nt":
            self._open_linux(path)
            return
        if not self.drive:
            self.why = "not a Windows drive path"
            return
        try:
            self._open_pdh()
            self.mode = "pdh"
        except Exception as e:  # noqa: BLE001
            self.why = "PDH: %s" % e
            self._close()
            try:
                import psutil
                self.ps, self.last = psutil, None
                self._psutil_read()
                self.mode = "psutil"
            except Exception as e2:  # noqa: BLE001
                self.why += "; psutil: %s" % e2

    @property
    def available(self):
        return self.mode is not None

    def _open_pdh(self):
        pdh = self.pdh = ctypes.windll.pdh
        self.h = ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.h)):
            raise OSError("PdhOpenQuery failed")
        for k, (name, _) in COUNTERS.items():
            c = ctypes.c_void_p()
            r = pdh.PdhAddEnglishCounterW(self.h, r"\LogicalDisk(%s)\%s" % (self.drive, name), 0, ctypes.byref(c))
            if r:
                raise OSError("no counter %s on %s (0x%08x)" % (name, self.drive, r & 0xFFFFFFFF))
            self.ctr[k] = c
        pdh.PdhCollectQueryData(self.h)

    def _open_linux(self, path):
        try:
            self.drive = linux_device(path)
            self.last = self._linux_read()
            if self.last is None:
                raise OSError("%s not in /proc/diskstats" % self.drive)
            self.mode = "diskstats"
        except Exception as e:  # noqa: BLE001
            self.why = "diskstats: %s" % e

    def _linux_read(self):
        with open("/proc/diskstats", encoding="ascii", errors="replace") as f:
            r = diskstats_row(f.read(), self.drive)
        return None if r is None else (time.time(),) + r

    def _close(self):
        try:
            if self.h:
                self.pdh.PdhCloseQuery(self.h)
        except Exception:  # noqa: BLE001
            pass
        self.h, self.ctr = None, {}

    def _psutil_read(self):
        d = self.ps.disk_io_counters(perdisk=True)
        if not d:
            raise OSError("no disk counters")
        t = (time.time(), sum(v.read_bytes for v in d.values()), sum(v.write_bytes for v in d.values()),
             sum(v.read_count + v.write_count for v in d.values()))
        return t

    def sample(self):
        try:
            if self.mode == "pdh":
                self.pdh.PdhCollectQueryData(self.h)
                v = {}
                for k, c in self.ctr.items():
                    out = _Val()
                    if self.pdh.PdhGetFormattedCounterValue(c, 0x200, None, ctypes.byref(out)) or out.status not in (0, 1):  # PDH_FMT_DOUBLE; 0 and 1 are valid data
                        return None
                    v[k] = out.value * COUNTERS[k][1]
                return {"read_mbs": v["read_mbs"], "write_mbs": v["write_mbs"], "ops": v["reads"] + v["writes"],
                        "queue": v["queue"], "busy_pct": v["busy_pct"]}
            if self.mode == "diskstats":
                now, prev = self._linux_read(), self.last
                self.last = now
                if now is None or prev is None or now[0] <= prev[0]:
                    return None
                dt = now[0] - prev[0]
                return {"read_mbs": (now[1] - prev[1]) / 1048576 / dt, "write_mbs": (now[2] - prev[2]) / 1048576 / dt,
                        "ops": (now[3] - prev[3]) / dt, "queue": (now[5] - prev[5]) / (dt * 1000),
                        "busy_pct": min(100.0, (now[4] - prev[4]) / (dt * 10))}
            if self.mode == "psutil":  # all disks together: psutil has no drive letter on Windows
                now, prev = self._psutil_read(), self.last
                self.last = now
                if prev is None or now[0] <= prev[0]:
                    return None
                dt = now[0] - prev[0]
                return {"read_mbs": (now[1] - prev[1]) / 1048576 / dt, "write_mbs": (now[2] - prev[2]) / 1048576 / dt,
                        "ops": (now[3] - prev[3]) / dt, "queue": None, "busy_pct": None}
        except Exception as e:  # noqa: BLE001  (an observer never stops the run)
            self.why = "sample: %s" % e
        return None

    def close(self):
        self._close()


def average(rows):
    """Mean of the samples (dicts from sample()) in one minute; None per key when nothing was measured."""
    out = {}
    for k in KEYS:
        xs = [r[k] for r in rows if r.get(k) is not None]
        out[k] = round(sum(xs) / len(xs), 2) if xs else None
    return out


def main(argv):
    path = argv[0] if argv else (os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/")
    secs = float(argv[1]) if len(argv) > 1 else 30
    s = DiskSampler(path)
    print("drive %s  method %s  free %s GB  %s" % (s.drive, s.mode, free_gb(path), s.why or ""))
    rows, end = [], time.time() + secs
    while time.time() < end:
        time.sleep(2)
        r = s.sample()
        if r:
            rows.append(r)
            print("  " + "  ".join("%s=%s" % (k, "-" if r[k] is None else round(r[k], 2)) for k in KEYS))
    print("average", average(rows), "peak ops", round(max((r["ops"] for r in rows), default=0), 1))
    s.close()
    return 0


if __name__ == "__main__":
    _t = "   8       0 sda 100 0 2000 5 50 0 1000 7 0 400 900" + chr(10) + "   8       1 sda1 10 0 200 1 5 0 100 2 0 40 90"
    assert diskstats_row(_t, "sda1") == (102400, 51200, 15, 40, 90) and diskstats_row(_t, "sdb") is None
    sys.exit(main(sys.argv[1:]))
