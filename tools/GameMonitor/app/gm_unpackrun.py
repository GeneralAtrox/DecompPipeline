"""Game Monitor: unpacks one archive (.zip, .7z, .rar) into its own new folder, checks it, and only then moves the packed file to the Recycle Bin.

Nearest existing: tools/AutoOnboard/onboard_move.py packs and swaps a game's working files - it does not open a disc download, check a
disc's track files or recycle the pack. gm_runner.py (which starts this) only bounds a command. No extractor existed in the kit
(git grep for zipfile / 7z / py7zr found none that opens a user's download). Standard library only; .zip needs no tool, .7z and .rar
need a 7z.exe that is already on the machine (found, never installed or downloaded).
usage: py -3.12 -I gm_unpackrun.py JOB_JSON   (started by gm_unpack.py, detached, bounded). The job says: archive, suffixes (the
console's disc formats), delete (true/false), progress (the file this writes). Never overwrites a folder; deletes only the one archive, only
after every check passed; on any failure removes the half-made folder and keeps the archive.
"""
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from ctypes import wintypes

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from disc_sheet import read_sheet_text  # noqa: E402

GB, MB = 1 << 30, 1 << 20
CHUNK = 1 << 20


def find_7z():
    """The 7z.exe already on this machine (PATH, then the usual install folders), or None."""
    hit = shutil.which("7z") or shutil.which("7z.exe")
    if hit:
        return hit
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            for sub in ("7-Zip", "Programs\\7-Zip", "7-Zip-Zstandard"):
                p = os.path.join(base, sub, "7z.exe")
                if os.path.isfile(p):
                    return p
    return None


def sanitize(name):
    """The new folder's name: what the kit's safe_name makes of it (it becomes a game's folder; cmd cannot take & , ; and the like)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "AutoOnboard"))
    import onboard_safename
    return onboard_safename.safe_name(name) or "disc"


def free_name(parent, base):
    """A folder name that does not exist yet beside the archive: base, then base (2), base (3) ..."""
    n, cand = 1, base
    while os.path.exists(os.path.join(parent, cand)):
        n += 1
        cand = "%s (%d)" % (base, n)
    return cand


def unsafe(name):
    n = name.replace("\\", "/")
    return n.startswith("/") or re.match(r"^[A-Za-z]:", n) is not None or ".." in n.split("/") or "\x00" in n


def human(b):
    return "%.1f GB" % (b / GB) if b >= GB else "%d MB" % max(1, round(b / MB)) if b else "0 MB"


class Fail(Exception):
    """A plain sentence for the person; nothing is deleted."""


class Out:
    def __init__(self, path, total):
        self.path, self.total, self.t, self.d = path, total, 0.0, {"phase": "starting", "done": 0, "total": total, "result": None}

    def put(self, phase=None, done=None, force=False):
        if phase:
            self.d["phase"] = phase
        if done is not None:
            self.d["done"] = done
        if force or time.time() - self.t > 0.4:
            self.t = time.time()
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.d, f)
            os.replace(tmp, self.path)


# ---------------------------------------------------------------- reading the pack
def entries(archive, sevenz):
    """[(name, size, is_dir)] of everything inside. A .zip is read with zipfile; the rest with 7z.exe (its list, one block per item)."""
    if archive.lower().endswith(".zip"):
        try:
            with zipfile.ZipFile(archive) as z:
                for i in z.infolist():
                    if i.flag_bits & 0x1:
                        raise Fail("This packed file needs a password, which the wizard cannot ask for.")
                return [(i.filename, i.file_size, i.is_dir()) for i in z.infolist()]
        except zipfile.BadZipFile:
            raise Fail("This .zip file is damaged or not finished downloading.")
    if not sevenz:
        raise Fail("This laptop has no tool that opens %s files." % os.path.splitext(archive)[1])
    r = subprocess.run([sevenz, "l", "-slt", "-ba", "-sccUTF-8", "-p-", "--", archive], capture_output=True, timeout=300, creationflags=0x08000000)
    if r.returncode != 0:
        raise Fail("The packed file could not be read (it may be damaged, unfinished or need a password).")
    out = []
    for blk in r.stdout.decode("utf-8", "replace").replace("\r", "").split("\n\n"):
        kv = dict(l.split(" = ", 1) for l in blk.split("\n") if " = " in l)
        if "Path" in kv:
            out.append((kv["Path"], int(kv.get("Size") or 0), kv.get("Folder") == "+" or "D" in kv.get("Attributes", "").split(" ")[0]))
    return out


def extract_zip(archive, dest, ents, out):
    done = 0
    with zipfile.ZipFile(archive) as z:
        for i in z.infolist():
            target = os.path.join(dest, *i.filename.replace("\\", "/").split("/"))
            if i.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            n = 0
            with z.open(i) as src, open(target, "wb") as dst:  # reading to the end checks the entry's CRC (BadZipFile if it is wrong)
                while True:
                    b = src.read(CHUNK)
                    if not b:
                        break
                    dst.write(b)
                    n += len(b)
                    done += len(b)
                    out.put(done=done)
            if n != i.file_size:
                raise Fail("A file inside came out the wrong size (%s)." % i.filename)


def extract_7z(sevenz, archive, dest, out):
    p = subprocess.Popen([sevenz, "x", "-y", "-bsp1", "-bso0", "-bse0", "-p-", "-o" + dest, "--", archive], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=0x08000000)
    buf = b""
    while True:
        b = p.stdout.read(64)
        if not b:
            break
        buf = (buf + b)[-40:]
        m = re.findall(rb"(\d{1,3})%", buf)
        if m:
            out.put(done=int(out.total * min(100, int(m[-1])) / 100))
    if p.wait() != 0:
        raise Fail("The packed file did not unpack cleanly (7-Zip's own check failed).")


def check_files(dest, ents):
    """Every file the pack lists is there with the size it lists."""
    for name, size, is_dir in ents:
        if not is_dir:
            p = os.path.join(dest, *name.replace("\\", "/").split("/"))
            if not os.path.isfile(p) or os.path.getsize(p) != size:
                raise Fail("A file inside came out missing or the wrong size (%s)." % name)


# ---------------------------------------------------------------- the disc inside
def tracks_of(disc):
    """The track file names a .gdi or .cue names ([] for other formats)."""
    ext = os.path.splitext(disc)[1].lower()
    if ext not in (".gdi", ".cue"):
        return []
    text = read_sheet_text(disc)
    names = []
    for line in text.splitlines():
        if ext == ".cue":
            m = re.match(r'\s*FILE\s+(?:"([^"]+)"|(\S+))', line, re.I)
        else:
            m = re.match(r'\s*\d+\s+\d+\s+\d+\s+\d+\s+(?:"([^"]+)"|(\S+))', line)
        if m:
            names.append(m.group(1) or m.group(2))
    return names


def find_discs(dest, suffixes):
    """([disc files this console accepts with all their tracks present], first sentence of what is wrong or ''), looking 4 folders deep."""
    found = []
    for root, dirs, files in os.walk(dest):
        if root[len(dest):].count(os.sep) >= 4:
            dirs[:] = []
        found += [os.path.join(root, f) for f in files if f.lower().endswith(tuple(suffixes))]
    named = set()  # files a .cue / .gdi calls a track are not discs of their own
    for d in found:
        for t in tracks_of(d):
            named.add(os.path.normcase(os.path.normpath(os.path.join(os.path.dirname(d), t))))
    found = [d for d in found if os.path.normcase(d) not in named]
    good, why = [], ""
    for d in found:
        miss = [t for t in tracks_of(d) if unsafe(t) or not os.path.isfile(os.path.join(os.path.dirname(d), t))]
        if miss:
            why = why or "The disc file %s names a track file (%s) that is not in the packed file." % (os.path.basename(d), miss[0])
        else:
            good.append(d)
    return sorted(good, key=lambda p: (suffixes.index(os.path.splitext(p)[1].lower()), p.lower())), why


# ---------------------------------------------------------------- the Recycle Bin
class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def bin_ok(path, size):
    """(True, '') when this file will really land in the Recycle Bin: a fixed drive, the bin not switched off, and the file within its size.
    Windows would delete a too-big file for good without asking, so anything unsure keeps the file instead."""
    import winreg
    drive = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    if ctypes.windll.kernel32.GetDriveTypeW(drive) != 3:
        return False, "it is not on a fixed drive, so it has no Recycle Bin"
    buf = ctypes.create_unicode_buffer(64)
    if not ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(drive, buf, 64):
        return False, "its drive could not be read"
    guid = buf.value[buf.value.index("{"):buf.value.index("}") + 1]
    cap = shutil.disk_usage(drive).total * 0.05  # Windows' usual share when the drive has no setting of its own
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume\%s" % guid) as k:
            for name in ("NukeOnDelete", "MaxCapacity"):
                try:
                    v = winreg.QueryValueEx(k, name)[0]
                except OSError:
                    continue
                if name == "NukeOnDelete" and v:
                    return False, "the Recycle Bin is switched off for that drive"
                if name == "MaxCapacity":
                    cap = v * MB
    except OSError:
        pass
    return (size <= cap, "") if size <= cap else (False, "it is bigger than the Recycle Bin's size limit")


def recycle(path):
    """Moves one file to the Recycle Bin with no dialog (SHFileOperationW, FOF_ALLOWUNDO). True only when it is gone from its place."""
    op = SHFILEOPSTRUCTW(None, 3, os.path.abspath(path) + "\0", None, 0x40 | 0x10 | 0x4 | 0x400, False, None, None)  # DELETE; undo, no confirm, silent, no error UI
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return rc == 0 and not op.fAnyOperationsAborted and not os.path.exists(path)


# ---------------------------------------------------------------- the whole job
def run(job):
    archive, suffixes, out = job["archive"], [s.lower() for s in job["suffixes"]], None
    parent = os.path.dirname(archive)
    dest = os.path.join(parent, free_name(parent, sanitize(os.path.splitext(os.path.basename(archive))[0])))
    res = {"state": "fail", "why": "", "folder": dest, "discs": [], "deleted": "", "note": ""}
    out = Out(job["progress"], 0)
    made = False
    try:
        sevenz = None if archive.lower().endswith(".zip") else find_7z()
        out.put("Reading the packed file", force=True)
        ents = entries(archive, sevenz)
        if not ents:
            raise Fail("The packed file is empty.")
        bad = [n for n, _, _ in ents if unsafe(n)]
        if bad:
            raise Fail("The packed file holds a file that would be written outside its own folder (%s), so it was not unpacked." % bad[0])
        total = sum(s for _, s, d in ents if not d)
        out.total = out.d["total"] = total
        free = shutil.disk_usage(parent).free
        if free < total + GB:
            raise Fail("There is not enough free space to unpack this: it needs about %s and %s is free." % (human(total + GB), human(free)))
        os.makedirs(dest, exist_ok=False)
        made = True
        out.d["dest"] = dest
        out.put("Unpacking", 0, force=True)
        if sevenz:
            extract_7z(sevenz, archive, dest, out)
        else:
            extract_zip(archive, dest, ents, out)
        out.put("Checking", total, force=True)
        check_files(dest, ents)
        discs, why = find_discs(dest, suffixes)
        if not discs:
            raise Fail(why or "The packed file holds no disc file this console accepts (%s), so nothing was kept." % " ".join(suffixes))
        res.update(state="ok", discs=discs)
        if job.get("delete"):
            out.put("Removing the packed file", force=True)
            ok, why = bin_ok(archive, os.path.getsize(archive))
            if ok and recycle(archive):
                res["deleted"] = "recycle"
            else:
                res["deleted"] = "kept"
                res["note"] = "The packed file was kept, because %s." % (why or "Windows would not move it to the Recycle Bin")
    except Fail as e:
        res["why"] = str(e)
    except zipfile.BadZipFile:
        res["why"] = "A file inside did not pass its check, so the packed file is damaged."
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as e:
        res["why"] = "Something stopped the unpacking (%s)." % str(e)[:120]
    if res["state"] == "fail":
        res["why"] += " Nothing was deleted."
        if made:
            shutil.rmtree(dest, ignore_errors=True)
            res["folder"] = ""
    out.d["result"] = res
    out.put("Done", force=True)
    return res


if __name__ == "__main__":
    j = json.load(open(sys.argv[1], encoding="utf-8"))
    print(json.dumps(run(j)))
