"""What libmatch.py writes for a workspace: the registry rows (readable/names/library.json), the library record
(state/library_functions.json: each name with its tier, aliases, the sources and library versions it came from, and the
order pass's evidence) and the report (dclib_functions.tsv, dclib_report.json).

Nearest existing: tools/libclass.py - writes and reads the library record; the rows, prototypes and report are the
Dreamcast matcher's own (libmatch.py was over its 400-line cap with them).
"""
import json
import pathlib
import re
import sys

import libmatch

KNOWN = {"void", "char", "int", "short", "long", "float", "double", "unsigned", "signed", "const", "volatile",
         "u8", "u16", "u32", "u64", "s8", "s16", "s32", "s64", "f32", "f64", "size_t", "va_list"}


def known_types(ws):
    """The types a registry row may name: C's, the workspace's headers' and the kit's sdk_types.h (gen_port writes
    those into game.h when the game does not declare them, sdk_auto.type_lines)."""
    types = set(KNOWN)
    try:
        import sdk_auto
        types |= set(sdk_auto.kit_types())
    except ImportError:
        pass
    for h in (pathlib.Path(ws) / "readable" / "include").glob("*.h"):
        text = h.read_text(encoding="utf-8", errors="replace")
        types |= set(re.findall(r"typedef\b[^;{]*?\b(\w+)\s*;", text)) | set(re.findall(r"}\s*(\w+)\s*;", text))
    return types


def plain_proto(proto, types):
    """The prototype with every type the workspace does not declare made plain: void * behind a pointer, else u32."""
    ret, rest = proto.split("(", 1)

    def fix(part):
        def one(m):
            word, tail = m.group(1), m.group(2)
            if word in types:
                return m.group(0)
            return ("void" if tail.lstrip().startswith("*") else "u32") + tail
        return re.sub(r"\b([A-Za-z_]\w*)(\s*\**)", one, part)
    rm = re.fullmatch(r"(.*?)(\b\w+\s*)$", ret, re.S)
    head = fix(rm.group(1)) + rm.group(2) if rm else ret
    params = []
    for p in rest.rsplit(")", 1)[0].split(","):
        pm = re.fullmatch(r"(\s*)(.*?)(\b\w+\s*)$", p, re.S)
        params.append(p if not pm or p.strip() in ("void", "...") else pm.group(1) + fix(pm.group(2)) + pm.group(3))
    return f"{head}({','.join(params)})"


def origin(r, sigs):
    """Where a name came from: [source addr (library version)] of every variant of its alias group."""
    out, al = [], set(r.get("aliases") or [r["name"]])
    for v in sigs["variants"]:
        if v["name"] in al:
            ver = (sigs.get("versions") or {}).get(v["source"], {})
            lib = max((k for k in ver if v["name"].lower().startswith(k.lower())), key=len, default=None)
            out.append(f"{v['source']} {v['addr']} {v['name']}" + (f" ({lib} {ver[lib]})" if lib else ""))
    return sorted(set(out))


def kit_protos():
    """{name: prototype} of every function a kit SDK module defines (port/sdk/*.c): a matched name takes the kit's
    prototype, so the module that defines it compiles against the game's registry (a map gives no prototype at all)."""
    try:
        import kit_features
    except ImportError:
        return {}
    out = {}
    for c in sorted((pathlib.Path(kit_features.KIT) / "sdk").glob("*.c")):
        text = re.sub(r"/\*.*?\*/", "", c.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        for m in kit_features.DEF.finditer(text):
            out.setdefault(m.group(1), " ".join(m.group(0).rsplit("{", 1)[0].split()))
    return out


# The standard C library's function names (string, stdlib, stdio, math, ctype, setjmp, time). The host compiler declares
# them, many as intrinsics, with C's prototypes; the guest's copies take guest addresses, not host pointers.
HOST_C = set("""memchr memcmp memcpy memmove memset strcat strchr strcmp strcoll strcpy strcspn strerror strlen strncat strncmp
strncpy strpbrk strrchr strspn strstr strtok strxfrm abs labs div ldiv atof atoi atol strtod strtol strtoul rand srand calloc
free malloc realloc abort atexit exit getenv system bsearch qsort mblen mbtowc wctomb mbstowcs wcstombs printf sprintf
vsprintf fprintf vfprintf vprintf scanf sscanf fscanf puts gets putchar getchar fopen fclose fread fwrite fseek ftell fgets
fputs fgetc fputc rewind remove rename tmpfile tmpnam setbuf setvbuf fflush ungetc perror clearerr feof ferror acos asin atan
atan2 ceil cos cosh exp fabs floor fmod frexp ldexp log log10 modf pow sin sinh sqrt tan tanh acosf asinf atanf atan2f ceilf
cosf coshf expf fabsf floorf fmodf frexpf ldexpf logf log10f modff powf sinf sinhf sqrtf tanf tanhf isalnum isalpha iscntrl
isdigit isgraph islower isprint ispunct isspace isupper isxdigit tolower toupper setjmp longjmp clock time difftime mktime
asctime ctime gmtime localtime strftime""".split())


def host_name(name):
    """A matched name the registry does not take: a standard C library function (HOST_C), or a compiler helper (SHC's
    _div64; a leading underscore is reserved in C and MSVC has some as intrinsics, C2169). Its calls stay fn_ADDR and
    the translated code runs; state/library_functions.json still records the name. Dynamite Cop, 2026-12-06: _div64
    and strcmp(void) stopped the build."""
    return name.startswith("_") or name in HOST_C


def shape_rows(ws, rows, others, used):
    """Adds libshape.py's names where no other registry file names the place. Returns how many."""
    import libshape
    from core import xmatch
    n = 0
    kit_names = {libmatch.name_of({"proto": p}) for p in libshape.NAMES.values()}
    for a in [a for a, e in rows.items() if libmatch.name_of(e) in kit_names]:
        del rows[a]  # a source game's shape row names the kit's answer, not the code: only libshape gives these (Hydro Thunder's guest_setjmp on Dynamite Cop's other copy)
    used = used | {libmatch.name_of(e) for e in rows.values()}
    for a, (proto, kind) in libshape.find(xmatch.Image(ws)).items():
        if a in others or libmatch.name_of({"proto": proto}) in used:
            continue
        row = {"proto": proto, "machine": "dclib", "tier": "shape", "source": f"shape {kind} (libshape.py)"}
        if kind in libshape.STORAGE:
            row["storage"] = list(libshape.STORAGE[kind])
        rows[a] = row
        n += 1
    return n


def write(ws, got, sigs_path, sigs):
    """state/library_functions.json and readable/names/library.json; returns (rows written, kept as they were)."""
    sys.path.insert(0, str(libmatch.ROOT / "tools"))
    import libclass
    ws, types = pathlib.Path(ws), known_types(ws)
    own_f = ws / "readable" / "names" / "library.json"
    own = {a: e for a, e in libmatch.registry(ws).items()}
    mine = json.loads(own_f.read_text(encoding="utf-8")).get("functions", {}) if own_f.is_file() else {}
    others = {a: e for a, e in own.items() if a not in mine or mine[a].get("machine") != "dclib"}
    used = {libmatch.name_of(e) for e in others.values()} - {None}
    rows, kept, kit, reserved = {}, 0, kit_protos(), []
    for a, r in sorted(got["named"].items()):
        if a in others or r["name"] in used:
            kept += 1
            continue
        if host_name(r["name"]):
            reserved.append(r["name"])
            continue
        e = dict(r["variant"]["entry"])
        e["proto"] = plain_proto(kit.get(r["name"]) or e.get("proto") or f"u32 {r['name']}(void)", types)
        if not re.search(rf"\b{re.escape(r['name'])}\s*\(", e["proto"]):
            e["proto"] = re.sub(r"\b\w+\s*\(", f"{r['name']}(", e["proto"], count=1)
        rows[a] = dict(e, machine="dclib", tier=r["tier"], source=f"{r['variant']['source']} {r['variant']['addr']}")
    got["numbers"]["not written (C library or reserved name)"] = len(reserved)
    got["numbers"]["named by shape"] = shape_rows(ws, rows, others, used)
    own_f.parent.mkdir(parents=True, exist_ok=True)
    own_f.write_text(json.dumps({"functions": rows}, indent=1) + "\n", encoding="utf-8", newline="\n")
    funcs = {a: {"name": r["name"], "library": "sega", "confidence": r["tier"], "length": len(r["variant"]["words"]) // 2,
                 "source": f"{r['variant']['source']} {r['variant']['addr']}", "aliases": r.get("aliases", []),
                 "from": origin(r, sigs), **({"evidence": r["evidence"]} if r.get("evidence") else {})}
             for a, r in got["named"].items()}
    libclass.write(ws, {"source": f"Dreamcast library signatures ({pathlib.Path(sigs_path).name}, "
                                  "targets/dreamcast_sh4/tools/libmatch.py)", "functions": funcs,
                        "ambiguous": {a: {"candidates": ns} for a, ns in got["ambiguous"].items()}})
    return len(rows), kept


def report(out, got):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "dclib_functions.tsv", "w", encoding="utf-8", newline="\n") as f:
        f.write("addr\tname\ttier\tagree\tsource\tevidence\n")
        for a, r in sorted(got["named"].items()):
            f.write(f"{a}\t{r['name']}\t{r['tier']}\t{r['agree']}\t{r['variant']['source']} {r['variant']['addr']}\t"
                    f"{json.dumps(r.get('evidence') or {})}\n")
        for a, ns in sorted(got["ambiguous"].items()):
            f.write(f"{a}\t{'|'.join(ns)}\tambiguous\t\t\t\n")
        for a, why in sorted(got["refused"].items()):
            f.write(f"{a}\t\trefused\t\t{why}\t\n")
    (out / "dclib_report.json").write_text(json.dumps(got["numbers"], indent=1) + "\n", encoding="utf-8")
