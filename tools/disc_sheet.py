"""Reads a disc sheet (.cue, .gdi, .m3u) as text whatever code page it was saved in, and keeps console output from stopping on a path.

Nearest existing: tools/common.py reads list files as utf-8-sig only - it never tries a legacy code page or checks the track files
the sheet names, so a Shift-JIS sheet comes back with wrong track names. Standard library only.
read_sheet_text(path) -> str: utf-8 (BOM allowed) when it decodes and every track file the sheet names exists beside it; else the
first of cp932 and the machine's ANSI code page under which they all exist; else the utf-8 text with bad bytes replaced, so the
caller's own missing-file message still fires. console_safe() makes stdout/stderr replace what the console cannot show.
"""
import ctypes
import locale
import os
import pathlib
import re
import sys

_CUE = re.compile(r'^[ \t]*FILE[ \t]+(?:"([^"]+)"|(\S+))', re.I | re.M)
_GDI = re.compile(r'^[ \t]*\d+[ \t]+\d+[ \t]+\d+[ \t]+\d+[ \t]+(?:"([^"]+)"|(\S+))', re.M)


def _ansi():
    try:
        return "cp%d" % ctypes.windll.kernel32.GetACP()
    except (AttributeError, OSError):
        return locale.getpreferredencoding(False)


def _names(text, suffix):
    if suffix == ".cue":
        return [a or b for a, b in _CUE.findall(text)]
    if suffix == ".gdi":
        return [a or b for a, b in _GDI.findall(text)]
    if suffix == ".m3u":
        return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    return []


def read_sheet(path):
    """(text, encoding) of the sheet; encoding is 'utf-8-sig' or the code page that made every named file exist."""
    p = pathlib.Path(path)
    raw = p.read_bytes()
    suffix = p.suffix.lower()
    tried = []
    for enc in ("utf-8-sig", "cp932", _ansi()):
        if enc in tried:
            continue
        tried.append(enc)
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if all(os.path.exists(os.path.join(str(p.parent), n)) for n in _names(text, suffix)):
            return text, enc
    return raw.decode("utf-8-sig", "replace"), "utf-8-sig"


def read_sheet_text(path):
    return read_sheet(path)[0]


def console_safe():
    for s in (sys.stdout, sys.stderr):
        try:
            if (s.encoding or "").lower().replace("-", "") != "utf8":
                s.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
