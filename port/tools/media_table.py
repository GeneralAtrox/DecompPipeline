"""game.json "media": the clips a game declares (MEDIA.md's schema), checked, and written as the C table the Core media
library reads (base/media/media.h PgMediaClip, base/media/media_clip.c): gen_port.py writes it into the build's
port_media.c, which CMakeLists.txt compiles with the other generated files. No "media" key, or no clips, is an empty
table: every file plays as before the table.

A field left out is its default, which plays the clip exactly as before the table (loop: as the SDK always looped it).
Played so far (the Dreamcast kit's ADXT and Sofdec calls, sdk/adx_mw.c): play_rate, volume_db, loop, skip. Checked and
kept as the clip's description only: container, video, audio, screen. decoder "game" (the game plays the file with
its own player and the kit shows its pictures: port_movie_open) goes in the table; "core" is the default. Refused unless at their defaults, because
nothing plays them yet: pitch apart from 1 (pitch on its own needs a time stretch), fps other than "stream", sync other
than "audio", blanks other than 0 and 0, fit other than "aspect".

Nearest existing: game_config.port_config_h - it writes #defines for single values; a list of records with strings
is a table of its own, and game_config.py is at the 400-line cap.
"""
import math
import re

CONTAINERS = ("sfd", "film", "avi", "adx", "cdda", "pcm", "xma")
VIDEO = ("mpeg1", "cinepak", "tm2x", "none")
AUDIO = ("adx", "pcm", "dk4", "xma", "cdda", "none")
DECODERS = ("core", "game")  # "game": the game's own player decodes it and hands the kit its pictures
FIELDS = {"id", "file", "container", "video", "audio", "fps", "play_rate", "pitch", "loop", "volume_db", "sync", "skip",
          "blanks", "screen", "fit", "decoder"}
# base/base.h HOST_PAD_*: player 1's buttons a skip may take
BUTTONS = {"c": 0x1, "b": 0x2, "a": 0x4, "start": 0x8, "up": 0x10, "down": 0x20, "left": 0x40, "right": 0x80, "z": 0x100,
           "y": 0x200, "x": 0x400, "lb": 0x10000, "rb": 0x20000, "l3": 0x40000, "r3": 0x80000, "back": 0x100000}
LOOP = {None: "PG_LOOP_ASIS", False: "PG_LOOP_OFF", "header": "PG_LOOP_HEADER"}
ID = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]{0,31}")
NO_BLANKS = {"open": 0, "close": 0}
KEY_DOC = ("Optional: the game's movies and streams, `{\"clips\": [{\"id\", \"file\", ...}]}`, read by the Core media "
           "library (`base/media`, `tools/media_table.py`, generated into `port_media.c`): `file` the disc path the "
           "game asks for (`*` any run), `play_rate` (picture and sound together), `volume_db` (on top of the game's "
           'own volume), `loop` (`false`, `"header"`, `[start, end]` in samples), `skip` (`{"after_pictures", '
           '"buttons", "returns"}`, player 1); `container`, `video`, `audio`, `screen` describe it. A field left out '
           "plays the file as before; `pitch` apart from 1, `fps`, `sync`, `blanks` and `fit` other than their "
           "defaults are refused (not played yet). `--media-table off` plays every file as before the table")  # contract_doc.py GAME_KEYS["media"]


def _num(v, what, error, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise error(f"game.json media {what}: {v!r} (a number from {lo} to {hi})")
    return float(v)


def _loop(raw, where, error):
    """(PG_LOOP_*, start, end) from the clip's loop field."""
    loop = raw.get("loop")
    if isinstance(loop, list):
        if (len(loop) != 2 or not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in loop)
                or loop[0] >= loop[1]):
            raise error(f"game.json media {where} loop: [start, end] in samples, start before end")
        return "PG_LOOP_RANGE", loop[0], loop[1]
    if loop is True or loop not in LOOP:
        raise error(f'game.json media {where} loop: false, "header" or [start, end]')
    return LOOP[loop], 0, 0


def _skip(raw, where, error):
    """(pictures before a skip or -1, HOST_PAD_* bits, PG_SKIP_*) from the clip's skip field."""
    skip = raw.get("skip", False)
    if skip is False:
        return -1, 0, "PG_SKIP_ENDED"
    if not isinstance(skip, dict) or set(skip) - {"after_pictures", "buttons", "returns"}:
        raise error(f'game.json media {where} skip: false, or {{"after_pictures", "buttons", "returns"}}')
    after = skip.get("after_pictures", 0)
    if isinstance(after, bool) or not isinstance(after, int) or after < 0:
        raise error(f"game.json media {where} skip after_pictures: a count from 0")
    names = skip.get("buttons", ["start"])
    if not isinstance(names, list) or not names or any(n not in BUTTONS for n in names):
        raise error(f"game.json media {where} skip buttons: a list of {sorted(BUTTONS)}")
    returns = skip.get("returns", "ended")
    if returns not in ("ended", "aborted"):
        raise error(f'game.json media {where} skip returns: "ended" or "aborted"')
    return after, sum({BUTTONS[n] for n in names}), "PG_SKIP_ABORTED" if returns == "aborted" else "PG_SKIP_ENDED"


def clip(raw, error):
    """One clip, checked, with every default filled in."""
    if not isinstance(raw, dict):
        raise error('game.json media clips: each clip is an object {"id", "file", ...}')
    where = f"clip {raw.get('id', '?')!r}"
    unknown = sorted(set(raw) - FIELDS)
    if unknown:
        raise error(f"game.json media {where}: unknown field(s) {unknown}; the fields are {sorted(FIELDS)}")
    if not isinstance(raw.get("id"), str) or not ID.fullmatch(raw["id"]):
        raise error(f"game.json media {where}: id is required, a short name (letters, digits, _ and -)")
    if not isinstance(raw.get("file"), str) or not raw["file"].strip("/") or any(ch in raw["file"] for ch in '"\\'):
        raise error(f"game.json media {where}: file is required, the disc path the game asks for ('*' any run)")
    for key, allowed in (("container", CONTAINERS), ("video", VIDEO), ("audio", AUDIO), ("decoder", DECODERS)):
        if key in raw and raw[key] not in allowed:
            raise error(f"game.json media {where} {key}: {raw[key]!r}, one of {list(allowed)}")
    for key, default in (("fps", "stream"), ("sync", "audio"), ("fit", "aspect")):
        if key in raw and raw[key] != default:
            raise error(f"game.json media {where} {key}: {raw[key]!r} is not played yet (only {default!r})")
    if raw.get("blanks", NO_BLANKS) != NO_BLANKS:
        raise error(f'game.json media {where} blanks: not played yet (only {{"open": 0, "close": 0}})')
    if "screen" in raw and not (isinstance(raw["screen"], list) and len(raw["screen"]) == 2 and
                                all(isinstance(x, int) and 0 < x <= 4096 for x in raw["screen"])):
        raise error(f"game.json media {where} screen: [width, height]")
    rate = _num(raw.get("play_rate", 1.0), f"{where} play_rate", error, 0.25, 4.0)
    pitch = _num(raw.get("pitch", 1.0), f"{where} pitch", error, 0.25, 4.0)
    if pitch != 1.0:
        raise error(f"game.json media {where} pitch: {pitch} is not played yet (pitch apart from play_rate needs a "
                    "time stretch); play_rate changes pitch and speed together")
    volume = _num(raw.get("volume_db", 0.0), f"{where} volume_db", error, -96.0, 24.0)
    loop, start, end = _loop(raw, where, error)
    after, buttons, returns = _skip(raw, where, error)
    return {"id": raw["id"], "file": raw["file"].lstrip("/"), "play_rate": rate, "pitch": pitch,
            "volume_cb": int(round(volume * 10)), "loop": loop, "loop_start": start, "loop_end": end,
            "skip_after": after, "skip_buttons": buttons, "skip_returns": returns,
            "decoder": "PG_DECODER_GAME" if raw.get("decoder") == "game" else "PG_DECODER_CORE"}


def parse(raw, error):
    """game.json "media" (or None): the clips, checked; error is the caller's exception class."""
    if raw is None:
        return []
    if not isinstance(raw, dict) or set(raw) - {"clips"} or not isinstance(raw.get("clips", []), list):
        raise error('game.json media: {"clips": [ {"id", "file", ...}, ... ]}')
    clips = [clip(c, error) for c in raw.get("clips", [])]
    ids = [c["id"] for c in clips]
    if len(set(ids)) != len(ids):
        raise error(f"game.json media: clip ids repeat: {sorted({i for i in ids if ids.count(i) > 1})}")
    return clips


def port_media_c(clips):
    """The generated port_media.c: the table and its count (a zero entry when there are none: C has no empty array)."""
    def f(x):
        return repr(float(x)) + "f"
    rows = [f'    {{"{c["id"]}", "{c["file"]}", {f(c["play_rate"])}, {f(c["pitch"])}, {c["volume_cb"]}, {c["loop"]}, '
            f'{c["loop_start"]}u, {c["loop_end"]}u, {c["skip_after"]}, 0x{c["skip_buttons"]:x}u, {c["skip_returns"]}, {c["decoder"]}}},'
            for c in clips] or ["    {0},"]
    return "\n".join(['/* Generated by port/tools/gen_port.py from game.json "media" (tools/media_table.py): do not edit. */',
                      '#include "media/media.h"', "", "const PgMediaClip pg_media_clips[] = {", *rows, "};",
                      f"const u32 pg_media_clip_count = {len(clips)}u;", ""])
