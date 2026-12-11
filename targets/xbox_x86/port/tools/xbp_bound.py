"""The library boundary of an original Xbox title for the port kit: which functions the host answers instead of their
translated bodies. libmatch.py names the XDK functions linked into the XBE (lib/xdk_functions.tsv: address, name,
table:file, object, length, confidence); here every named function of the hardware-driving libraries becomes a role:
D3D8 (the NV2A), DSOUND (the APU) and XAPI's controller functions (the USB host controller). D3DX8, XGraphics, the
C runtime and the rest of XAPI stay translated: they are plain code. Ambiguous places are never cut. The XBE's own
library table says which libraries are there (image.json "libs"); a link-time-optimised D3D8 (D3D8LTCG) is matched
only where its plain twin's code survived, and the report says so.

Nearest existing: targets/gamecube_ppc/port/tools/gen_gc.py's MusyX cut (an address range from game.json) - an Xbox
title's libraries are named per function by libmatch, not given as a range.
"""
import csv
import pathlib
import re

from xbp_bound_ltcg import ltcg_roles

ROLE_IDS = {"d3d": 1, "d3d_create": 2, "present": 3, "dsound": 4, "dsound_create": 5, "xin_init": 6, "xin_devices": 7,
            "xin_changes": 8, "xin_open": 9, "xin_state": 10, "xin_other": 11, "refused": 12, "kernel_jmp": 13, "libc": 14,
            "xin_caps": 15}
# XBP_LIBC_* in runtime/xbp.h: C runtime and XAPI leaf functions the host answers when the translator refuses them
LIBC = {"memmove": 1, "memcpy": 1, "strcpy": 2, "strstr": 3, "_alldiv": 4, "_allrem": 5, "_aulldiv": 6, "_aullrem": 7,
        "_aulldvrm": 8, "_aullshr": 9, "_allshr": 10, "QueryPerformanceCounter": 11, "OutputDebugStringA": 12,
        "_output": 13, "_woutput": 14, "_setjmp3": 15, "_setjmp": 15, "setjmp": 15, "longjmp": 16}
SETJMP, LONGJMP = 15, 16  # longjmp is always the host's (runtime/xbp_sj.c); a setjmp call site is translated to return twice
XINPUT = {"XInitDevices": "xin_init", "XGetDevices": "xin_devices", "XGetDeviceChanges": "xin_changes",
          "XInputOpen": "xin_open", "XInputGetState": "xin_state", "XInputClose": "xin_other",
          "XInputSetState": "xin_other", "XInputGetCapabilities": "xin_caps", "XInputPoll": "xin_other"}

D3D_HELPERS = {"D3D_MakeRequestedSpace", "CDevice_KickOff", "D3D_DestroyResource"}


def plain(name):
    """_D3DDevice_Swap@4 -> D3DDevice_Swap; ?Init@CDevice@D3D@@QAE... -> D3D::CDevice::Init"""
    m = re.fullmatch(r"[_@]?([A-Za-z0-9_]+?)(?:@\d+)?", name)
    if m:
        return m.group(1)
    m = re.match(r"\?([A-Za-z0-9_]+)@([A-Za-z0-9_@]+?)@@", name)
    if m:
        return "::".join(reversed(m.group(2).split("@"))) + "::" + m.group(1)
    return name


def classify(name, lib):
    p, table = plain(name), lib.split(":")[0].upper()
    if table.startswith("D3D8") and not table.startswith("D3DX"):
        if p == "Direct3D_CreateDevice":
            return "d3d_create"
        return "present" if p in ("D3DDevice_Swap", "D3DDevice_Present") else "d3d"
    if table.startswith("DSOUND"):
        return "dsound_create" if p == "DirectSoundCreate" else "dsound"
    if table.startswith("XAPILIB"):
        return XINPUT.get(p)
    return None


def roles(tsv, purge):
    """{addr: (role, purge bytes, plain name)} from libmatch's tsv; purge(addr) gives a function's `ret N`."""
    out, unknown = {}, []
    tsv = pathlib.Path(tsv)
    if not tsv.exists():
        return out, ["no libmatch names (" + str(tsv) + "): nothing is cut"]
    for line in tsv.read_text(encoding="utf-8").splitlines()[1:]:
        f = line.split("\t")
        if len(f) < 6 or "|" in f[1] or f[5].startswith("ambiguous"):
            continue
        role = classify(f[1], f[2])
        if role:
            a, n = int(f[0], 16), purge(int(f[0], 16))
            if n is None:
                unknown.append(f"{f[0]} {plain(f[1])}")
            out[a] = (role, n or 0, plain(f[1]))
    notes = [f"{len(unknown)} cut functions whose argument bytes are unknown (0 used): {unknown[:6]}"] if unknown else []
    return out, notes


def _method(p):
    """IDirectSoundBuffer_SetVolume -> SetVolume; DirectSound::CDirectSoundVoice::SetVolume -> SetVolume"""
    return p.rsplit("::", 1)[1] if "::" in p else p.split("_", 1)[-1]


def wrapper_roles(ws, tsv, purge, have):
    """{addr: (role, purge bytes, plain name)} for libmatch's ambiguous DSOUND functions that one name fits: the C API's
    wrappers (IDirectSoundBuffer_SetVolume and its twelve twins are the same bytes but for the method they
    call). A candidate stays when its method is one the wrapper reaches - the called function's names, or, when those
    are ambiguous too, the names of what that function calls; then a name another function already has is dropped.
    One name left: the function is cut as that name, so the host answers it by name, not as an unnamed one."""
    from xbx86 import func
    from xbx86.decode import decode
    tsv = pathlib.Path(tsv)
    if not tsv.exists():
        return {}
    named, amb = {}, {}
    for line in tsv.read_text(encoding="utf-8").splitlines()[1:]:
        f = line.split("\t")
        if len(f) >= 6:
            names = [plain(n) for n in f[1].split("|")]
            (amb if len(names) > 1 or f[5].startswith("ambiguous") else named)[int(f[0], 16)] = (names, f[2])
    taken = {n[0] for n, _ in named.values()}

    def calls(a):
        out = []
        for x in sorted(func.walk(ws, a).insns):
            i = decode(ws.buf, x - ws.base, x)
            if i.mn in ("call", "jmp") and i.ops and i.ops[0][0] == "j" and (i.ops[0][1] in named or i.ops[0][1] in amb):
                out.append(i.ops[0][1])
        return out

    out = {}
    for a, (names, lib) in sorted(amb.items()):
        if a in have or not any(classify(n, lib) == "dsound" for n in names):
            continue
        want = {_method(n): n for n in names}
        for t in calls(a):
            got = {_method(n) for n in (named.get(t) or amb[t])[0]}
            if len(got) > 1:
                got = got & {_method(named[u][0][0]) for u in calls(t) if u in named} or got
            if want.keys() & got:
                want = {m: n for m, n in want.items() if m in got}
        if len(want) > 1:
            want = {m: n for m, n in want.items() if n not in taken} or want
        if len(want) == 1:
            name = next(iter(want.values()))
            role = classify(name, lib)
            if role:
                out[a] = (role, purge(a) or 0, name)
    # The plain D3D entry loads the singleton into ECX then tail-jumps to the named method.
    kickoff = {a for a, role in have.items() if role == ("d3d", 0, "D3D::CDevice::KickOff")}
    if kickoff:
        for a in ws.starts:
            section = ws.section(a)
            if a in have or not section or section["name"].upper() != "D3D" or ws.limit(a) - a < 11:
                continue
            code = ws.buf[a - ws.base:a - ws.base + 11]
            if code[:2] == b"\x8b\x0d" and code[6] == 0xE9:
                target = a + 11 + int.from_bytes(code[7:11], "little", signed=True)
                if target in kickoff:
                    out[a] = ("d3d", 0, "D3DDevice_KickOff")
    return out


SECTION_ROLES = {"D3D": ("d3d", "D3D8"), "DSOUND": ("dsound", "DSOUND")}


def signature_roles(ws, path, purge):
    """Read SDK entry points from a same-XBE report, checking the entry and stack cleanup."""
    cut, arg_regs = {}, {}
    registers = {r: i for i, r in enumerate(("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi"), 1)}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            namespace = row["namespace"]
            name, _, args = row["name"].partition("__LTCG_")
            is_input = namespace == "XAPILIB" and name in XINPUT and not args
            is_sound = namespace == "DSOUND" and name in ("IDirectSound_GetTime", "DirectSoundDoWork") and not args
            if namespace not in ("D3D8", "D3D8LTCG") and not (is_input or is_sound):
                continue
            reported_pop = row["purge"]
            if not reported_pop or int(reported_pop) < 0:
                continue
            addr = int(row["address"], 16)
            section = ws.section(addr)
            if addr not in ws.functions or (not is_input and
                    (not section or section["name"].upper() != ("DSOUND" if is_sound else "D3D"))):
                continue
            name = re.sub(r"_\d+$", "", name)
            if not (is_input or is_sound) and name not in D3D_HELPERS and not name.startswith((
                    "Direct3D", "D3DDevice_", "D3DResource_", "D3DSurface_", "D3DBaseTexture_",
                    "D3DTexture_", "D3DVertexBuffer_", "D3DIndexBuffer_", "D3DPalette_")):
                continue
            pop = purge(addr)
            if pop != int(reported_pop):
                continue
            regargs = {}
            for part in args.split("_") if args else ():
                m = re.fullmatch(r"([a-z]+)([1-8])", part)
                if not m or m[1] not in registers or m[1] == "esp" or int(m[2]) in regargs:
                    break
                regargs[int(m[2])] = registers[m[1]]
            else:
                if regargs and max(regargs) > pop // 4 + len(regargs):
                    continue
                cut[addr] = (classify(name, namespace), pop, name)
                arg_regs[addr] = sum(reg << (4 * (arg - 1)) for arg, reg in regargs.items())
    return cut, arg_regs


def ltcg_backbuffer_layout(ws, path, cut):
    """Recover the static CDevice and its inline back-buffer array from named SDK code."""
    creates = [a for a, (_, _, name) in cut.items() if name == "Direct3D_CreateDevice"]
    with open(path, encoding="utf-8-sig", newline="") as f:
        inits = [int(r["address"], 16) for r in csv.DictReader(f) if r["namespace"] == "D3D8LTCG"
                 and r["name"].split("__LTCG_")[0].rsplit("_", 1)[0] == "CDevice_InitializeFrameBuffers"]
    if len(creates) != 1 or len(inits) != 1 or inits[0] not in ws.functions:
        return 0, 0, 0, 0
    create = ws.buf[creates[0] - ws.base:ws.limit(creates[0]) - ws.base]
    init = ws.buf[inits[0] - ws.base:ws.limit(inits[0]) - ws.base]
    # The singleton is pushed and stored, then cleared in the error path.
    dev = re.search(rb"\x68(.{4})\xc7\x05(.{4})\1.*\xc7\x05\2\x00\x00\x00\x00", create, re.S)
    # Back-buffer pointers are filled in a loop that constructs D3DSurface headers.
    bb = re.search(rb"\x8d\xbb(.{4})\x8d\x8b(.{4})\x89\x54\x24.\x8d\x51\xf4\x89\x17\xc7\x02\x01\x00\x05\x01",
                   init, re.S)
    if dev and bb:
        device, slot, offset, format_offset = (int.from_bytes(field, "little") for field in (dev[1], dev[2], bb[1], bb[2]))
        space = format_offset - 12 - offset
        if offset < 0x10000 and space in (8, 12, 16) and all(
                (section := ws.section(a)) and section["flags"] & 1 for a in (slot, slot + 3, device, device + offset + space - 1)):
            return device, slot, offset, space // 4
    return 0, 0, 0, 0


def vblank_event_offset(ws, layout):
    """Recover the embedded dispatcher event used by SDK vertical-blank waits."""
    device, slot, _, _ = layout
    if not slot:
        return 0
    wait = re.compile(rb"\xa1" + re.escape(slot.to_bytes(4, "little"))
                      + rb"\x6a\x00\x6a\x00\x6a\x01\xc7\x80(.{4})\x00\x00\x00\x00"
                      + rb"\x6a\x06\x05(.{4})\x50\xff\x15(.{4})", re.S)
    offsets = set()
    for section in ws.sections:
        if section["name"].upper() != "D3D":
            continue
        start = section["va"] - ws.base
        for match in wait.finditer(ws.buf, start, start + section["vsize"]):
            signal, event, thunk = (int.from_bytes(field, "little") for field in match.groups())
            data = ws.section(device + event)
            if (signal == event + 4 and 0 < event < 0x10000 and event % 4 == 0
                    and data and data["flags"] & 1 and device + event + 16 <= data["va"] + data["vsize"]
                    and thunk % 4 == 0 and ws.is_kernel_slot(thunk) and ws.kernel_ordinal(thunk) == 159):
                offsets.add(event)
    return offsets.pop() if len(offsets) == 1 else 0


def index_data_slot(ws, cut):
    """Find the D3D8 index pointer used by the SDK's inline DrawIndexedPrimitive."""
    for addr, (_, _, name) in cut.items():
        if name != "D3DDevice_SetIndices":
            continue
        code = ws.buf[addr - ws.base:ws.limit(addr) - ws.base]
        # LTCG may keep the resource in EBX instead of EDI.
        store = re.search(rb"\x8b[\x43\x47]\x04\xa3(.{4})\xeb.\xc7\x05\1\x00\x00\x00\x00", code, re.S)
        if store:
            slot = int.from_bytes(store[1], "little")
            section = ws.section(slot)
            if section and section["flags"] & 1 and slot + 4 <= section["va"] + section["vsize"]:
                return slot
    return 0


def resource_passthroughs(ws, purge, have):
    """LTCG surface allocation and pixel-layout routines that operate on RAM and kernel memory exports."""
    out = set()
    patterns = (
        # The SDK can fold GetLevelCount and PixelJar::GetMipmapLevelCount into one RAM-only body.
        (rb"\x8b\x44\x24\x04\x0f\xb6\x40\x0e\x83\xe0\x0f\xc2\x04\x00", "c20400", 4),
        # Decode the resource's Data, Size and Format, then fill the layout outputs.
        (rb"\x83\xec\x1c\x53\x56\x8b\x74\x24\x28\x8b\x5e\x04\x8b\x4e\x10\x57\x0f\xb6\x7e\x0d\x33\xc0\x8a\x87.{4}",
         "8b742448890e8b4c243889198b4c243c5f89018b44243c5e89105b83c41cc22000", 32),
        # Compute the pixel-container layout, with the format-info table address relocated.
        (rb"\x83\xec\x20\x53\x55\x56\x57\x8b\x7c\x24\x3c\x8b\xf1\x8a\xd8\x8a\x87.{4}\x33\xc9\x8a\xc8",
         "8b54244c8b4424105f5e5dc702000000005b83c420c21c00", 28),
        # Allocate a standalone surface and write its owning D3DSurface header.
        (rb"\x8b\x54\x24\x10\x56\x57\x8d\x44\x24\x10\x50\x8d\x4c\x24\x1c\x51"
         rb"\x8b\x4c\x24\x14\x6a\x00\x6a\x00\x52\x8b\x54\x24\x24\x6a\x01\x6a\x01",
         "c70601000581894e10c7461400000000c74608000000008bc65ec21000", 16),
        # A surface view holds the parent's reference and shares its existing pixels.
        (rb"\x56\x57\x6a\x18\x6a\x40\x8b\xf8\xe8.{4}\x8b\xf0\x85\xf6",
         "c70601000501897e0489460c894e10895e14c7460800000000", 8),
        # Allocate a vertex-buffer header and its contiguous backing.
        (rb"\x56\x6a\x0c\x6a\x40\xe8.{4}\x8b\xf0\x85\xf6",
         "25ffffff0f894604c706010000018bc65ec20400", 4),
    )
    patterns = [(re.compile(start, re.S), bytes.fromhex(end), pop) for start, end, pop in patterns]
    for addr in ws.starts:
        section = ws.section(addr)
        if not section:
            continue
        role = have.get(addr)
        if section["name"].upper() != "D3D":
            # A neighbouring SDK's CPatch member accessors also match ordinary title classes byte-for-byte.
            if role and role[0] == "d3d" and role[2].startswith(("D3D::CPatch::get", "D3D::CPatch::set")):
                out.add(addr)
            continue
        code = ws.buf[addr - ws.base:ws.limit(addr) - ws.base]
        if have.get(addr) == ("d3d", 0, "D3D::Log2") and code.startswith(bytes.fromhex("51894c24008b4c24000fbcc159c3")):
            out.add(addr)
        elif addr not in have or have[addr] == ("d3d", 4, "D3DDevice_CreateVertexBuffer2"):
            # Some SDK entry points, including Direct3DCreate8, return a constant after a compatibility check was folded away.
            if addr not in have and len(code) >= 6 and code[0] == 0xB8 and (
                    code[5] == 0xC3 or (code[5] == 0xC2 and len(code) >= 8)):
                out.add(addr)
                continue
            for start, end, pop in patterns:
                if start.match(code) and end in code and purge(addr) == pop:
                    out.add(addr)
                    break
    return out


def section_roles(sections, starts, purge, have, referenced=None, passthrough=()):
    """{addr: (role, purge bytes, "D3D8@addr")} for the function starts in the XBE's D3D and DSOUND sections that
    libmatch left unnamed or ambiguous: they drive the NV2A or the APU through the library's own objects, so they are
    cut and the host answers them (logged as not modelled) rather than running against objects the host never built.
    Recover SetPixelShader when the reference signatures name its D3D entry point but the full library match missed it."""
    shader_binds = set()
    if referenced and referenced.is_file():
        for line in referenced.read_text(encoding="utf-8").splitlines()[1:]:
            fields = line.split("\t")
            if len(fields) == 4 and fields[1] == "_D3DDevice_SetPixelShader@4" and fields[3] == "code":
                shader_binds.add(int(fields[0], 16))
    out = {}
    for s in sections:
        role = SECTION_ROLES.get(s["name"].upper())
        for a in starts if role else ():
            if s["va"] <= a < s["va"] + s["vsize"] and a not in have and a not in passthrough:
                pop = purge(a) or 0
                name = f"{role[1]}@{a:08x}"
                if role[0] == "d3d" and pop == 4 and a in shader_binds:
                    name = "D3DDevice_SetPixelShader"
                out[a] = (role[0], pop, name)
    return out


def ctor_vtables(ws, tsv, mangled):
    """[(offset, vtable)] a C++ constructor (libmatch name starting `mangled`, `this` in ecx) writes into its object:
    the host builds that class's objects itself and gives them the same vtables. Registers are followed through
    mov and lea from ecx; a call ends what eax, ecx and edx hold."""
    from xbx86 import func
    from xbx86.decode import decode
    tsv, at = pathlib.Path(tsv), 0
    if tsv.exists():
        for line in tsv.read_text(encoding="utf-8").splitlines()[1:]:
            f = line.split("\t")
            if len(f) >= 6 and "|" not in f[1] and f[1].startswith(mangled):
                at = int(f[0], 16)
    if not at:
        return []
    off, out = {1: 0}, []
    for a in sorted(func.walk(ws, at).insns):
        ins = decode(ws.buf, a - ws.base, a)
        mn, ops = ins.mn, ins.ops
        if mn == "call":
            for r in (0, 1, 2):
                off.pop(r, None)
        elif mn == "mov" and len(ops) == 2 and ops[0][0] == "r" and ops[1][0] == "r" and ops[1][1] in off:
            off[ops[0][1]] = off[ops[1][1]]
        elif mn == "lea" and ops[0][0] == "r" and ops[1][1] in off and ops[1][2] is None:
            off[ops[0][1]] = (off[ops[1][1]] + ops[1][4]) & 0xFFFFFFFF
        elif (mn == "mov" and len(ops) == 2 and ops[0][0] == "m" and ops[1][0] == "i" and ops[0][1] in off
              and ops[0][2] is None and ws.section(ops[1][1]) and ws.section(ops[1][1])["name"] != ".text"):
            out.append(((off[ops[0][1]] + ops[0][4]) & 0xFFFFFFFF, ops[1][1]))
        elif ops and ops[0][0] == "r":
            off.pop(ops[0][1], None)
    return sorted(set(out))


def kernel_stubs(ws):
    """{addr: ordinal} of the functions that are one `jmp [slot]` into the kernel thunk (an import stub; the translator
    takes `call [slot]` only): the kit tail-calls the kernel export by ordinal (XBP_ROLE_KERNEL_JMP)."""
    out = {}
    for a in ws.starts:
        o = a - ws.base
        if ws.buf[o:o + 2] == b"\xff\x25":
            slot = int.from_bytes(ws.buf[o + 2:o + 6], "little")
            if ws.is_kernel_slot(slot):
                out[a] = ws.kernel_ordinal(slot) & 0x7FFFFFFF
    return out


def libc_ops(tsv):
    """{addr: (XBP_LIBC_* op, plain name)} for libmatch's C runtime and XAPI names in LIBC (a `a|b` name counts when both mean one op)."""
    out, tsv = {}, pathlib.Path(tsv)
    if not tsv.exists():
        return out
    for line in tsv.read_text(encoding="utf-8").splitlines()[1:]:
        f = line.split("\t")
        if len(f) < 6 or f[2].split(":")[0].upper() not in ("LIBCMT", "XAPILIB"):  # ambiguous counts when every name is one op
            continue
        ops = {LIBC.get(plain(n)) for n in f[1].split("|")}
        if len(ops) == 1 and None not in ops:
            out[int(f[0], 16)] = (ops.pop(), plain(f[1].split('|')[0]))
    return out


def named(tsv, want):
    """The address libmatch gives the plain name `want` (0 when it is not named, or named more than once)."""
    tsv, hits = pathlib.Path(tsv), []
    if tsv.exists():
        hits = [int(f[0], 16) for f in (ln.split("\t") for ln in tsv.read_text(encoding="utf-8").splitlines()[1:])
                if len(f) >= 6 and not f[5].startswith("ambiguous") and plain(f[1]) == want]
    return hits[0] if len(hits) == 1 else 0


def library_notes(libs):
    """What the XBE's library table means for the cut: LTCG Direct3D, and which hardware libraries are linked."""
    names = {lib["name"] for lib in libs}
    notes = [f"libraries: {', '.join(sorted(lib['name'] + ' ' + lib['ver'] for lib in libs))}"]
    if "D3D8LTCG" in names:
        notes.append("D3D8LTCG: plain-library fingerprints cover only some entries; a same-XBE SDK signatures report "
                     "can identify additional entry points and their register arguments")
    return notes
