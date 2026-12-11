"""The folder name a new game gets, and the check that a game's folder path is one the tools' batch files can take.

cmd.exe reads & ^ % ! ; , = ` | < > " inside the .bat files Ghidra, the compilers and Start Game.bat run through, so a game folder
named "ESPN International Track & Field" stopped the census with "& was unexpected at this time" (2026-12-03). The rule is an
allow-list: a folder name keeps only ASCII letters, digits, space and ( ) ' - . _ ; the game's display name stays as typed.
Pure functions (header() reads the first sectors of a disc image); no file is written.

usage: py -3.12 tools/AutoOnboard/onboard_safename.py --name "TYPED NAME" [--disc IMAGE] [--parent CONSOLE_FOLDER]
prints the folder name and one plain line saying which name was used and why.

Nearest existing: tools/GameMonitor/app/gm_unpackrun.py sanitize() - it only removed what Windows forbids in a name (it left & and
commas), lives in the app (the kit's stages cannot import it) and now calls safe_name() here; tools/game_setup.py title_name()
only title-cases a header title, it does not make a name safe.
"""
import argparse
import os
import pathlib
import re
import sys
import unicodedata

TOOL = pathlib.Path(__file__).resolve().parents[2]
ALLOWED = re.compile(r"[A-Za-z0-9 ()'._-]")
WORDS = {"&": " and ", "+": " plus ", "@": " at "}
LIGATURES = str.maketrans({"ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ø": "o", "Ø": "O",
                           "đ": "d", "Đ": "D", "ł": "l", "Ł": "L", "’": "'", "‘": "'"})
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def _fold(s):
    """Accented letters to plain ones (NFKD, marks dropped): e-acute -> e, u-umlaut -> u, O-macron -> O."""
    s = "".join(WORDS.get(c, c) for c in str(s)).translate(LIGATURES)
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def clean(display):
    """The allow-list applied: any other character becomes a space; spaces collapsed; leading and trailing dots and spaces cut."""
    s = "".join(c if ALLOWED.fullmatch(c) else " " for c in _fold(display))
    return re.sub(r"\s+", " ", s).strip(" .")


def reserved(name):
    return name.split(".")[0].strip().upper() in RESERVED


def safe_name(display):
    """clean(), or "" when the result is a Windows reserved name (CON, PRN, AUX, NUL, COM1-9, LPT1-9)."""
    n = clean(display)
    return "" if reserved(n) else n


def _alnum(s):
    return sum(c.isalnum() for c in s)


def _title_case(s):
    return " ".join(w if re.fullmatch("[IVX]+", w) else w[:1].upper() + w[1:].lower() for w in str(s).replace("\0", " ").split())


def choose(display, title=None, serial=None, parent=None):
    """(folder name, one plain line saying why a name other than the typed one was used, or "").
    The typed name is cleaned. If that leaves fewer than 3 letters or digits, or under half of the typed name's letters (Japanese
    or other non-Latin text), the disc's own header title in title case is used, else its product serial. ValueError with a plain
    sentence when nothing usable is left, or when parent already holds a folder of that name (never merged into another game)."""
    typed, name = str(display).strip(), safe_name(display)
    lost = _alnum(name) < _alnum(typed)
    if not name or (lost and (_alnum(name) < 3 or _alnum(name) * 2 < _alnum(typed))):
        for what, cand in (("the disc's own title", _title_case(title or "")), ("the disc's product number", str(serial or ""))):
            c = safe_name(cand)
            if c and _alnum(c) >= 3:
                name = c
                why = f"Folder name '{c}' is taken from {what}, because the name you typed has letters the tools can't use in a folder name."
                break
        else:
            raise ValueError("The name has no letters the tools can use in a folder name, and no title or product number could be read "
                             "from the disc. Give the game a name written with letters and digits (A-Z, 0-9) for its folder.")
    else:
        why = ""
    if parent and os.path.exists(os.path.join(str(parent), name)):
        raise ValueError(f"A folder named '{name}' already exists for another game, so this game can't use that name. Give it a "
                         "different name, for example with its region added.")
    return name, why


def header(image):
    """(title, product number) from the disc's boot header (Dreamcast or Saturn; ASCII there), else (None, None)."""
    for p in (TOOL / "tools", TOOL / "targets" / "dreamcast_sh4" / "tools", TOOL / "targets" / "saturn_sh2" / "tools"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    try:
        import game_setup
        target = game_setup.detect(image)
        if target == "dreamcast_sh4":
            import gdrom
            ip = gdrom.Disc(image).ip()
        elif target == "saturn_sh2":
            import satdisc
            ip = satdisc.Disc(image).ip()
        else:
            return None, None
        return ip["title"].strip("\0 ").strip(), ip["product"].strip("\0 ").strip()
    except (Exception, SystemExit):
        return None, None


def ascii_safe(path):
    """True when a path can be written into a .bat file as it is: ASCII, none of & ^ % ! ; , = ` | < > ".  Names the tool
    writes into batch files (and the paths it embeds there) go through this; the display name itself is never put in one."""
    return all(c in "\\/:" or ALLOWED.fullmatch(c) for c in str(path))


def bat_safe(path):
    """True when a path can go into a .bat that bat_bytes writes: the ascii_safe characters and any non-ASCII printable one (a Japanese
    disc path). Still none of & ^ % ! ; , = ` | < > " (cmd reads those as operators in any code page)."""
    return all(c in "\\/:" or ALLOWED.fullmatch(c) or (not c.isascii() and c.isprintable()) for c in str(path))


def bat_bytes(text):
    """A .bat's text as bytes with CRLF ends. ASCII as it is. With a non-ASCII character: UTF-8 (no BOM: cmd would run it as a command)
    and `chcp 65001` right after `@echo off`, because cmd reads a .bat in the OEM code page (437 on English Windows) and would turn
    the Japanese letters of a disc path into other characters or ?."""
    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    if text.isascii():
        return text.encode("ascii")
    return text.replace("@echo off\r\n", "@echo off\r\nchcp 65001>nul\r\n", 1).encode("utf-8")


def bat_name(display):
    """The display name as a .bat file may carry it: as typed when it is plain ASCII, else the folder-safe form, or "game"."""
    return str(display) if ascii_safe(display) else clean(display) or "game"


def problem(project):
    """None when every element of the project's path is made only of the allowed characters; else (plain sentence, technical detail)."""
    parts = [p for p in re.split(r"[\\/]+", str(project))[1:] if p]  # [0] is the drive
    for i, el in enumerate(parts):
        bad = "".join(dict.fromkeys(c for c in el if not ALLOWED.fullmatch(c)))
        if bad:
            shown = "a control character" if any(ord(c) < 32 for c in bad) else ", ".join(f"'{c}'" for c in bad)
            fix = safe_name(el)
            todo = f"Rename the folder to '{fix}'" if fix and fix != el else "Rename the folder to a name made of letters and digits"
            where = "This game's folder name" if i == len(parts) - 1 else f"A folder above this game's folder ('{el}')"
            return (f"{where} contains {shown}, which the tools can't use. {todo} and try again.",
                    f"the tools hand the project path to cmd.exe batch files (Ghidra, the compilers, Start Game.bat), which read & ^ % ! ; , = "
                    f"` | < > \" as operators and mangle non-ASCII; path element {el!r} of {project} holds {shown}; allowed: A-Z a-z 0-9 space "
                    "( ) ' - . _ . The display name is unaffected. After the rename fix the paths in LOCATIONS.md, Start Game.bat, "
                    ".work/onboard/*.json and decomp/project.json")
    return None


GHIDRA_OK = re.compile(r"[A-Za-z0-9 ._~-]+")


def ghidra_refused(path):
    """(element, reason) for the first folder of path Ghidra will not hold a project under, else None. Measured on MAGNUS with Ghidra
    12.1.2, every path quoted (2026-12-04): letters, digits, space . _ ~ - pass; ' , & ; fail in Ghidra ("Path element contains invalid
    character"), ( ) and ! in analyzeHeadless.bat (no project; ! is dropped from the path); an element starting with '.' fails."""
    for el in pathlib.PureWindowsPath(path).parts[1:]:
        if el.startswith("."):
            return el, "it starts with '.'"
        bad = "".join(dict.fromkeys(c for c in el if not GHIDRA_OK.fullmatch(c)))
        if bad:
            return el, "it holds " + ", ".join(f"'{c}'" for c in bad)
    return None


def guard(project, stage, error):
    """Raises error (onboard_stages.StageError) before a stage that hands the path to a batch file starts (everything after disc and extract)."""
    bad = None if stage in ("disc", "extract") else problem(project)
    if bad:
        raise error(bad[0], ["a game folder whose path is made only of A-Z a-z 0-9 space ( ) ' - . _"], bad[1])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("usage:")[0].strip().splitlines()[0])
    ap.add_argument("--name", required=True)
    ap.add_argument("--disc")
    ap.add_argument("--parent")
    a = ap.parse_args()
    t, s = header(a.disc) if a.disc else (None, None)
    try:
        folder, why = choose(a.name, t, s, a.parent)
    except ValueError as e:
        sys.exit(str(e))
    print(folder)
    if why:
        print(why)
