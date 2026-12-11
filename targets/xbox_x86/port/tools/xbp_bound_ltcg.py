"""Recognize Xbox D3D8LTCG entry points from relocation-independent code.

Nearest existing: xbp_bound.py - resolves SDK symbols and sections. Entries
here supply the register ABI when an SDK signature is absent.
"""
import re


def ltcg_roles(ws, purge, have):
    """Recover the vertex shader constructor, buffer lock, and array draw."""
    out, regs = {}, {}
    shader_start = bytes.fromhex("5153558b6c241485ed5674100fb745000fb74d028944240c")
    shader_end = bytes.fromhex("c1eb028bc389460cc7848614010000000000008b44241c83ce0189305e5d33c05b59c21000")
    lock_start = re.compile(rb"\x53\x8a\x5c\x24\x08\xf6\xc3\x10\x75.\x56\x8b\x35.{4}\x8b\x06\x3b\x46\x04", re.S)
    lock_return = bytes.fromhex("8b47040d00000080c20400")
    draw_start = re.compile(rb"\x53\x55\x8b\x2d.{4}\x56\x57\x6a\x00\x55\x8b\xf8\x8b\xd9\xe8.{4}", re.S)
    draw_packet = bytes.fromhex("8b4c2414c1e612c700fc17040081c610180040")
    additional = (
        ("D3DDevice_EndVisibilityTest", 0, 0x1, "56e8", "c700cc170800c7400400000000"),
        ("D3DDevice_GetVisibilityTestResult", 4, 0x201, "8bd0568b35", "b8280876885ec20400"),
        ("D3DDevice_EndStateBlock", 4, 0, "558bec83ec1c5356", "83c33c"),
        ("D3DDevice_ApplyStateBlock", 4, 0, "5355568b7424105733ff33db", "5f5e5d5bc20400"),
        ("D3DDevice_SetShaderConstantMode", 0, 0x1, "a810538b1d", "c700a41e040057c740043c000000"),
    )
    for addr in ws.starts:
        if addr in have or not (section := ws.section(addr)) or section["name"].upper() != "D3D":
            continue
        code = ws.buf[addr - ws.base:ws.limit(addr) - ws.base]
        if code.startswith(shader_start) and shader_end in code and purge(addr) == 16:
            out[addr] = ("d3d", 16, "D3DDevice_CreateVertexShader")
        elif lock_start.match(code) and lock_return in code and purge(addr) == 4:
            out[addr] = ("d3d", 4, "D3D::LockBuffer")
        elif draw_start.match(code) and draw_packet in code and purge(addr) == 4:
            out[addr] = ("d3d", 4, "D3DDevice_DrawVertices")
            regs[addr] = 0x120  # primitive on stack, first vertex in ECX, vertex count in EAX
        else:
            for name, pop, arg_regs, start, body in additional:
                if code.startswith(bytes.fromhex(start)) and bytes.fromhex(body) in code and purge(addr) == pop:
                    out[addr] = ("d3d", pop, name)
                    if arg_regs:
                        regs[addr] = arg_regs
                    break
    return out, regs


def texture_state_slot(ws, cut):
    """Find the deferred texture-state table accessed by Xbox SDK inline setters."""
    for addr, (_, _, name) in cut.items():
        if name != "D3DDevice_SetTextureStageStateNotInline":
            continue
        code = ws.buf[addr - ws.base:ws.limit(addr) - ws.base]
        # Stage * 32 + state, followed by the indexed DWORD store. The
        # colour-op branch independently stores to the same table at index 12.
        index = re.search(rb"\xc1\xe1\x05.{0,20}\x89\x04\x8d(.{4})", code, re.S)
        color = re.search(rb"\xc1\xe2\x07\x89\x82(.{4})", code, re.S)
        if not index or not color:
            continue
        slot = int.from_bytes(index[1], "little")
        if int.from_bytes(color[1], "little") != slot + 12 * 4:
            continue
        section = ws.section(slot)
        if section and section["flags"] & 1 and slot + 4 * 32 * 4 <= section["va"] + section["vsize"]:
            return slot
    return 0
