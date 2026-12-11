"""The store-queue helpers of a translated function, a whole block at a time (game.json sq_fast, build.py --sq-fast).

The judged C carries the helpers of targets/dreamcast_sh4/translator/sh4translate/sqmodel.py, which walk a block byte by
byte; in a game that draws through them they are a fifth of a tick (docs/RUNTIME_TARGET.md). For a play build this writes a copy of each such file
into the generated folder with sq_put and sq_pref swapped for the versions below and the wrapper including the copy. The
judged file is not touched, nothing else in the copy changes, and without the switch the build includes the judged file.

Nearest existing: tx_port.py - writes the wrappers this edits, but it is the judge's way in and sits at the 400-line cap.
"""
import os
import re

# Both helpers keep sqmodel.py's meaning for every address while QACR0/1 name area 3 (RAM), the only area the judge
# models (the oracle's TcSq and xemu's xe_sq.c send every block to RAM). Only a store wholly inside one block of the
# window takes the short way, and a send only ever touches two blocks of 0x8c000000.., which are RAM, whole and 32-byte
# aligned. A send whose queue's QACR names another area goes there, as on the console: port_sq_away
# (runtime/guest_mem.c; the TA's input when the build has sdk/kamui_ta.c) gets the 32 bytes and RAM is not written
# (Dynamite Cop: Kamui's sends to the TA, area 4, and kmSetUserClipping's through a null buffer, area 0, had landed
# on the boot ROM's system-call vectors at RAM + b0). The port starts QACR0/1 at area 3 (guest_mem.c). Under sq_queue_only
# (on with kamui_ta) such a send takes the 32 bytes of the hardware queue (port_sq_hw, filled by every translated store into
# the window, tc_rt_inline.h), not the function's own model: a block move into the window by a callee that models no queue
# (Hydro Thunder's 64-bit copy loop, fmov.d pairs: its list headers and buffers) is in it, where the model had stale bytes.
# A send to RAM under sq_queue_only takes them too: a game that builds its lists in RAM through the queues (Kamui's vertex
# buffers, sent by DMA at the scene's end) had its callee-copied headers replaced by the model's stale bytes.
FAST = {
    "sq_put": r"""static __forceinline void sq_put(SqQueues *q, u32 a, u32 n, u32 v)
{
    u32 o = a & 31u, k = (a >> 5) & 1u, i;
    if (sq_in(a) && sq_in(a + n - 1u) && o + n <= 32u) {
        q->marked[k] |= ((1u << n) - 1u) << o;
        if (n == 4u) *(u32 *)(q->bytes[k] + o) = v;
        else if (n == 2u) *(u16 *)(q->bytes[k] + o) = (u16)v;
        else q->bytes[k][o] = (u8)v;
        return;
    }
    for (i = 0; i < n; i++)
        if (sq_in(a + i)) {
            q->marked[((a + i) >> 5) & 1u] |= 1u << ((a + i) & 31u);
            q->bytes[((a + i) >> 5) & 1u][(a + i) & 31u] = (u8)(v >> (8u * i));
        }
}""",
    "sq_pref": r"""static void sq_pref(SqQueues *q, u32 a)
{
    u32 k, to, from, m, w, j, qa;
    u32 *d, *s;
    const u32 *g;
    if (!sq_in(a)) return;
    k = (a >> 5) & 1u;
    to = 0x8c000000u | (a & 0x00ffffe0u);
    from = q->from[k] ? q->from[k] : to;
    m = q->marked[k];
    qa = SQ_QACR(k);
    if (((qa >> 2) & 7u) != 3u) { /* QACR names another area (4: the TA): the block goes there and RAM is not written */
        u32 blk[8];
#ifdef PORT_SQ_QUEUE_ONLY /* every store into the window filled the hardware queue (tc_rt_inline.h), a callee's too */
        for (j = 0; j < 32u; j++) ((u8 *)blk)[j] = port_sq_hw[k * 32u + j];
#else
        for (j = 0; j < 32u; j++)
            ((u8 *)blk)[j] = ((m >> j) & 1u) ? q->bytes[k][j] : ((const u8 *)SQ_HOST(from))[j];
#endif
        port_sq_away(a, qa, blk);
        for (j = 0; j < 32u; j++) q->bytes[k][j] = ((const u8 *)blk)[j];
        q->from[k] = 0;
        q->marked[k] = 0xffffffffu; /* the queue keeps what it sent: a later send with no stores sends it again */
        return;
    }
#ifdef PORT_SQ_QUEUE_ONLY /* to RAM as well the queue sends what the hardware holds: a callee's window stores are only there */
    for (j = 0; j < 32u; j++) q->bytes[k][j] = port_sq_hw[k * 32u + j];
    m = 0xffffffffu;
#endif
    d = SQ_HOST(to);
    s = SQ_HOST(from);
    g = (const u32 *)q->bytes[k];
    for (w = 0; w < 8u; w++) {
        u32 nib = (m >> (w * 4u)) & 15u;
        if (nib == 15u) d[w] = g[w];
        else if (from != to) {
            u32 v = s[w];
            for (j = 0; j < 4u; j++)
                if ((nib >> j) & 1u) v = (v & ~(0xffu << (8u * j))) | ((u32)q->bytes[k][w * 4u + j] << (8u * j));
            d[w] = v;
        } else if (nib)
            for (j = 0; j < 4u; j++)
                if ((nib >> j) & 1u) ((u8 *)d)[w * 4u + j] = q->bytes[k][w * 4u + j];
    }
    q->from[k] = to;
    q->marked[k] = 0;
}""",
}
# A function whose mocked callees stored into the queues (sqmodel.sq_callee_helpers) carries src: for each queue byte the
# RAM byte a callee stored it from. A store clears its bytes' src; a send takes a byte with one from that RAM byte, and
# leaves it unwritten when that is the byte it sends to. A block with any src is sent byte by byte as the judged helper
# does (all bytes read before any is written); one without takes the block-at-a-time way above.
CALLEE = {
    "sq_put": FAST["sq_put"].replace(
        "        else q->bytes[k][o] = (u8)v;\n        return;",
        "        else q->bytes[k][o] = (u8)v;\n        for (i = 0; i < n; i++) q->src[k][o + i] = 0;\n        return;").replace(
        "            q->bytes[((a + i) >> 5) & 1u][(a + i) & 31u] = (u8)(v >> (8u * i));\n",
        "            q->bytes[((a + i) >> 5) & 1u][(a + i) & 31u] = (u8)(v >> (8u * i));\n"
        "            q->src[((a + i) >> 5) & 1u][(a + i) & 31u] = 0;\n"),
    "sq_pref": FAST["sq_pref"].replace(
        "    g = (const u32 *)q->bytes[k];\n",
        r"""    g = (const u32 *)q->bytes[k];
    for (j = 0; j < 32u && !q->src[k][j]; j++)
        ;
    if (j < 32u) {
        u8 b[32], *d8 = (u8 *)d;
        const u8 *s8 = (const u8 *)s;
        for (j = 0; j < 32u; j++) {
            u32 c = q->src[k][j];
            b[j] = ((m >> j) & 1u) ? q->bytes[k][j] : c ? (c != to + j ? *((const u8 *)SQ_HOST(c & ~3u) + (c & 3u)) : 0)
                 : from != to ? s8[j] : 0;
        }
        for (j = 0; j < 32u; j++)
            if (((m >> j) & 1u) || (q->src[k][j] ? q->src[k][j] != to + j : from != to)) d8[j] = b[j];
        for (j = 0; j < 32u; j++) q->src[k][j] = 0;
        q->from[k] = to;
        q->marked[k] = 0;
        return;
    }
"""),
}
# The CALLEE form's away send: a byte a callee stored comes from its RAM byte, as the send to RAM takes it.
CALLEE["sq_pref"] = CALLEE["sq_pref"].replace(
    "            ((u8 *)blk)[j] = ((m >> j) & 1u) ? q->bytes[k][j] : ((const u8 *)SQ_HOST(from))[j];\n",
    "            ((u8 *)blk)[j] = ((m >> j) & 1u) ? q->bytes[k][j]\n"
    "                           : q->src[k][j] ? *((const u8 *)SQ_HOST(q->src[k][j] & ~3u) + (q->src[k][j] & 3u))\n"
    "                           : ((const u8 *)SQ_HOST(from))[j];\n").replace(
    "        port_sq_away(a, qa, blk);\n", "        port_sq_away(a, qa, blk);\n        for (j = 0; j < 32u; j++) q->src[k][j] = 0;\n")
assert CALLEE["sq_pref"].count("q->src[k][j] = 0;") == 2, "the CALLEE form's away send"
SRC = re.compile(r"\bsrc\s*\[\s*2\s*\]\s*\[\s*32\s*\]")
INLINE = ("sq_wr32", "sq_wrf32")  # the stores a vertex is made of: a call each would cost what the loop did
HEAD = """/* Generated by port/tools/tx_sqfast.py: the judged C with sq_put and sq_pref a block at a time. */
#ifndef SQ_HOST
#define SQ_HOST(a) ((u32 *)(uintptr_t)(a))
#endif
#define SQ_QACR(k) (*(volatile u32 *)(uintptr_t)(0xff000038u + (k) * 4u)) /* QACR0/1: P4 memory in the port */
void port_sq_away(u32 a, u32 qacr, const u32 *block); /* runtime/guest_mem.c: a send to an area other than RAM */
"""
INCLUDE = re.compile(r'#include "([^"]+\.c)"')
# sent: a build carrying sdk/kamui_ta.c (tx_edits.passes) gets this pass without sq_fast, so its sends to the TA reach
# kamui_ta (it takes area 4 from port_sq_away); the copies go to a folder of their own, the C is the same.


def helper_span(text, name):
    """(start, end) of `static void name(...) {...}` in the C text, spaces or none (the judged files are minified)."""
    m = re.search(r"static\s+void\s+" + name + r"\s*\(\s*SqQueues\s*\*", text)
    if not m:
        return None
    depth, at = 0, text.index("{", m.end())
    for i in range(at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if not depth:
            return m.start(), i + 1
    return None


def rewrite(text):
    """The C with the helpers swapped, or None if it does not carry them all."""
    for name, fast in (CALLEE if SRC.search(text) else FAST).items():
        span = helper_span(text, name)
        if not span:
            return None
        text = text[:span[0]] + fast + text[span[1]:]
    for name in INLINE:
        text, n = re.subn(r"static\s+void\s+" + name + r"\s*\(", f"static __forceinline void {name}(", text)
        if n != 1:
            return None
    return HEAD + text


def made(src, addr, sent=False):
    """(the rewritten copy's text, or None when the file has no store queues; None)."""
    with open(src, encoding="utf-8") as f:
        text = f.read()
    if "SqQueues" not in text:
        return None, None
    fast = rewrite(text)
    if fast is None:
        raise SystemExit(f"sq_fast: {addr} carries store queues this tool does not recognise ({src})")
    return fast, None


# DP_TX_HUGE_FN (on by default; "0" turns it off): a copy whose estimated size is HUGE_AT or more compiles with HUGE_FLAG, alone. MSVC's
# global optimiser (/Og, in /O1) takes most of a clean build on such a function: one with ~200 forced-inline stores in
# 5,600 statements took 588 s of a 1,030 s build, 39 s with the flag, with zero differing frames over a replay and no
# slower a tick; not forcing the stores in instead took 83 s and cost 0.09 ms a tick (docs/proofs/runtime/RUNS.md,
# "Huge translated functions"). The flag changes the code of every function it is given (a 3,700-statement one grew from
# 22k to 34k instructions and built slower), so it goes only to a copy over the bar. Estimate: statements, each
# forced-inline store counted as HUGE_STORE of them (the measured function 9,740; the next largest seen 5,728).
# On by default from 2026-12-02 (laptop2, Power Stone 2): replay 37,532 frames 0 differing, sound identical; six
# alternating real-clock runs p99 off 16.48 against on 16.66 ms, inside the 0.43 to 0.54 ms spread of each side.
HUGE_ENV, HUGE_AT, HUGE_STORE = "DP_TX_HUGE_FN", 8000, 20
HUGE_FLAG = "/d2ReducedOptimizeHugeFunctions"
STORES = re.compile(r"\bsq_(?:put|wr32|wrf32)\s*\(")


def huge_on():
    return os.environ.get(HUGE_ENV) != "0"


def estimate(text):
    """The rewritten copy's size in statements, a forced-inline store counted as HUGE_STORE."""
    return text.count(";") + HUGE_STORE * len(STORES.findall(text))


def huge_cmake(wrappers):
    """port_files.cmake's lines giving each wrapper (tx_ADDR.c) HUGE_FLAG: empty for none, so the file is as before."""
    return "".join(f'set_source_files_properties("{p.as_posix()}" PROPERTIES COMPILE_OPTIONS "{HUGE_FLAG}")\n'
                   for p in wrappers)


def apply(tx_texts, out, write_if_changed, keep=None, huge=None, sent=False):
    """Points each wrapper in {addr: text} whose judged file has store queues at a rewritten copy; returns how many.
    keep: gen_gate.PassKeep (a function whose judged file is unchanged since the last run is not read again).
    huge: a list, given when DP_TX_HUGE_FN is on, that gets each address whose copy is over the HUGE_AT bar."""
    done = 0
    for addr, wrapper in tx_texts.items():
        m = INCLUDE.search(wrapper)
        if not m:
            continue
        copy = out / ("tx_sqta" if sent else "tx_sq") / f"{addr}.c"
        if keep:
            wrote = keep.run(addr, m.group(1), copy, lambda: made(m.group(1), addr, sent), write_if_changed)[0]
        else:
            fast = made(m.group(1), addr, sent)[0]
            if wrote := fast is not None:
                copy.parent.mkdir(parents=True, exist_ok=True)
                write_if_changed(copy, fast)
        if not wrote:
            continue
        tx_texts[addr] = wrapper[:m.start(1)] + copy.as_posix() + wrapper[m.end(1):]
        done += 1
        if huge is not None and estimate(copy.read_text(encoding="utf-8")) >= HUGE_AT:
            huge.append(addr)
    return done
