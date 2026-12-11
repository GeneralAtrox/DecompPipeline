// Input repairs beyond TcInputs.repairVec, used by TcVectors.runRepaired (moved out of TcVectors unchanged when the
// reach pass was added, to keep files short). LOCKED: the watcher agent may not change this file. Not a script itself.
import java.util.*;

final class TcRepair {
    private TcRepair() {
    }

    // Pointer repair for the entry registers TcInputs does not see (entryLow, entryGi), as repairVec does for r4..r7:
    // a value just below the fault address that is not already a generator pointer becomes a fresh chunk.
    static boolean entry(TcVectors g, TcInputs.Vec v, long faultAddr) {
        long[][] regs = {g.entryLow, g.entryGi};
        boolean[][] which = {g.lowWhich, g.giWhich};
        for (int k = 0; k < 2; k++) {
            for (int i = 0; regs[k] != null && i < regs[k].length; i++) {
                long d = (int) (faultAddr - regs[k][i]);  // signed 32-bit, as repairVec
                if (!which[k][i] || d < -0x100 || d >= TcInputs.GEN_MAX_OFFSET || g.genOwned(regs[k][i])) continue;
                regs[k][i] = g.genChunk(v, d);
                return true;
            }
        }
        return false;
    }

    // Rescue only: a scripted call result (v.rets) just below the fault address that is not already a generator pointer
    // becomes a fresh chunk, as entry() does for entry registers, the latest result the run used first. Half the
    // time the faulting offset then holds a harvested compare constant (a fetched record's tag or opcode).
    static boolean ret(TcVectors g, TcInputs.Vec v, long faultAddr, int used, List<Long> consts, Random h) {
        for (int k = Math.min(used, v.rets.length) - 1; k >= 0; k--) {
            long d = (int) (faultAddr - v.rets[k]);
            if (d < -0x100 || d >= TcInputs.GEN_MAX_OFFSET || g.genOwned(v.rets[k])) continue;
            int n = v.patchAddr.size();
            v.rets[k] = g.genChunk(v, d);
            if (consts.isEmpty() || v.patchAddr.size() == n || !h.nextBoolean()) return true;
            long c = TcGuide.pick(consts, h), off = v.rets[k] + d - v.patchAddr.get(n);
            byte[] data = v.patchData.get(n);
            for (int j = 0; j < TcGuide.size(c) && off >= 0 && off + j < data.length; j++) {
                data[(int) off + j] = (byte) (c >> (8 * j));
            }
            return true;
        }
        return false;
    }

    // The last fallback: a scaled index or a self-relative offset. No input is near the fault, but a loaded word n,
    // shifted left 0..5, plus another recent load's value (a table base) or plus n's own address (p + *p) lands within
    // GEN_MAX_OFFSET below it. Spawn 8c055180 and 8c056970 read a table pointer at 8c3227b4 plus (the base index at
    // 8c36200c + i) * 8, both inputs: 706 of 750 invalid runs there. n gets a small value (its low 4 bits, so the
    // random stream is untouched); a base that is still no pointer is then near the next fault and repaired as usual.
    static boolean index(TcVectors g, TcInputs.Vec v, long faultAddr, List<long[]> loads) {
        int from = Math.max(0, loads.size() - 16);
        for (int i = loads.size() - 1; i >= from; i--) {
            long[] ix = loads.get(i);
            long n = ix[3] & 0xffffffffL;
            if (ix[2] != 4 || !g.genInRam(ix[1]) || v.genPoked.containsKey(ix[1])) continue;
            for (int sh = 0; sh <= 5; sh++) {
                long off = (n << sh) & 0xffffffffL;
                if (off < TcInputs.GEN_MAX_OFFSET || off > 0xffffff00L) continue; // already a small offset
                boolean hit = ((faultAddr - ix[1] - off) & 0xffffffffL) < TcInputs.GEN_MAX_OFFSET;
                for (int j = from; j < loads.size() && !hit; j++) {
                    hit = j != i && ((faultAddr - loads.get(j)[3] - off) & 0xffffffffL) < TcInputs.GEN_MAX_OFFSET;
                }
                if (!hit) continue;
                g.genPoke(v, ix[1], n & 0xf);
                return true;
            }
        }
        // An entry register as the index into a table the body names: Spawn 8c011f98 reads @(r5 * 4 + 0x0c08f068).
        for (int i = 0; i < 4; i++) {
            long n = v.r[i] & 0xffffffffL;
            for (int sh = 0; sh <= 5; sh++) {
                long off = (n << sh) & 0xffffffffL;
                if (off < TcInputs.GEN_MAX_OFFSET || off > 0xffffff00L) continue;
                for (long c : g.bodyConsts()) {
                    if (((faultAddr - c - off) & 0xffffffffL) >= TcInputs.GEN_MAX_OFFSET) continue;
                    v.r[i] = n & 0xf;
                    return true;
                }
            }
        }
        return false;
    }

    // The wide rescue's call-cap cut (TcRescue.wide, TcVectors.runRepaired): a loop that calls a function per
    // iteration and runs to TcOracle.CALL_LIMIT because its count is an input (a random count word or register).
    // TcOracle watches the loop's compares over the last CAP_WINDOW calls (TcOracle.capCount) and TcCount cuts the
    // input words and entry registers that are its count, as the overtime rescue does at the step limit; a scripted
    // call result that is the count (a bound a callee returned) is cut too. Kept through the vector's later repairs
    // (cuts). A loop no input ends (a task's endless main loop, Dynamite Cop 8c026d82 and 8c09f174; a poll of what a
    // callee writes, 8c0bd1c0) shows no count and is refused as before.
    static final int CAP_WINDOW = 64;

    static boolean capCut(TcVectors g, TcInputs.Vec v, TcOracle.Result r, Random h, TcCount.Cuts cuts) {
        if (r.count == null) return false;
        if (r.count.repair(v, r, TcBase.STEP_LIMIT, h, cuts)) return true;
        boolean any = false;
        for (int k = 0; k < Math.min(r.calls.size(), v.rets.length); k++) {
            if (!r.count.isCount(v.rets[k], 32, TcBase.STEP_LIMIT)) continue;
            v.rets[k] = 1 + h.nextInt(TcCount.SMALL);
            any = true;
        }
        return any;
    }

    // The wide rescue's last fallback (TcRescue.wide), after repairVec, entry, ret and index found nothing: the fault
    // address is no input pointer plus an offset, but input words combined (Dynamite Cop 8c03b6e0: the table at 8c1d2c5c + 12 *
    // @8c369c88 + 4 * @8c369c84, then + 0x2c * @8c369c8c, each a random global; the multiplies are no shift, so index
    // misses them). One input over 0xff that no repair has set yet gets its low 4 bits, and the run goes again; the
    // next fault takes the next one. In order: the newest of the last 16 loaded input words (inside one of the
    // vector's patches, so an input and not the image's own data); every call result the run used over 0xff (an index a
    // mocked callee returned, 8c048b6c: @(0x0c1d43b0 + 2 * fn())); the run's first loads, oldest first (a count read
    // at the start, the Kamui vertex loops 8c0bb880: `r9 = *r4++`, then r9 records 0x20 apart, each with a relative
    // pointer). Such a vector was lost anyway; the expected results still come from the original's run.
    static boolean shrink(TcVectors g, TcInputs.Vec v, TcOracle.Result r, List<long[]> loads) {
        for (int i = loads.size() - 1; i >= Math.max(0, loads.size() - 16); i--) {
            if (shrinkLoad(g, v, loads.get(i))) return true;
        }
        boolean any = false;  // every call result the run used: a loop indexes with each call's result
        for (int k = 0; k < r.calls.size(); k++) {
            long[] at = k < v.rets.length ? v.rets : g.entryLate;
            int i = k < v.rets.length ? k : k - v.rets.length;
            if (at == null || i >= at.length || (at[i] & 0xffffffffL) <= 0xff) continue;
            at[i] &= 0xf;
            any = true;
        }
        if (any) return true;
        for (long[] ld : r.firstLoads) {
            if (shrinkLoad(g, v, ld)) return true;
        }
        return false;
    }

    static boolean shrinkLoad(TcVectors g, TcInputs.Vec v, long[] ld) {
        long addr = ld[1];
        int size = (int) ld[2];
        long val = ld[3] & (size >= 4 ? 0xffffffffL : (1L << (8 * size)) - 1);
        if (val <= 0xff || v.genPoked.containsKey(addr) || !g.genInRam(addr) || TcCount.patchAt(v, addr, size) == null) {
            return false;
        }
        TcCount.put(v, addr, size, val & 0xf);
        v.genPoked.put(addr, val & 0xf);
        return true;
    }

    // Extra passes only (TcRescue.extra; TcVectors.runRepaired, before repairVec): the chain repair. The word that faulted as a pointer
    // (the newest loaded input word just below the fault, as repairVec picks it, the distance taken modulo 2^32 so a
    // word of -1 read at +0x60 counts too) is made valid one of three ways, drawn from the rescue's own generator h: a
    // fresh chunk (repairVec's own repair); a fresh chunk whose word at the faulting offset echoes a value the run used:
    // one loaded after the pointer word (the operand the code compares the field with, loaded between the two), else
    // one of the last ECHO + 1 loads or r4..r7: a list search ends at a node whose key is the one it looks for (Dynamite
    // Cop 8c03982a walks node->0x60 until it equals *r4); or an alias: an entry register r4..r7 that points into the
    // generator's memory, so a walk reaches the node an argument names (8c0da700 unlinks node r5 from the list at *r4:
    // no random chain ever holds r5). Loaded words are no alias: the chain's own nodes would make it a cycle. null when
    // no loaded word is a candidate (repairVec then tries the entry registers as before). A function the first pass
    // serves never gets here, so its vectors are unchanged.
    static final int ECHO = 4;

    static TcInputs.Vec chain(TcVectors g, TcInputs.Vec v, long faultAddr, List<long[]> loads, Random h) {
        for (int i = loads.size() - 1; i >= 0; i--) {
            long[] ld = loads.get(i);
            long d = (int) (faultAddr - ld[3]);  // signed 32-bit distance
            if (ld[2] != 4 || !g.genInRam(ld[1]) || d < -0x100 || d >= TcInputs.GEN_MAX_OFFSET
                || v.genPoked.containsKey(ld[1])) continue;
            int k = h.nextInt(3);
            if (k == 2) {
                List<Long> own = new ArrayList<>();
                for (long x : v.r) if (g.genOwned(x) && x != ld[3]) own.add(x);
                if (!own.isEmpty()) {
                    g.genPoke(v, ld[1], own.get(h.nextInt(own.size())));
                    return v;
                }
                k = 1;
            }
            int n = v.patchAddr.size();
            long c = g.genChunk(v, d);
            g.genPoke(v, ld[1], c);
            if (k == 0 || v.patchAddr.size() < n + 2) return v;  // plain, or no chunk of its own (genChunk fell back)
            List<Long> after = new ArrayList<>(), seen = new ArrayList<>();
            for (int j = Math.max(0, loads.size() - 1 - ECHO); j < loads.size(); j++) {
                long[] o = loads.get(j);
                if (j == i || o[2] != 4 || !g.genInRam(o[1])) continue;
                (j > i ? after : seen).add(o[3]);
            }
            for (long x : v.r) seen.add(x);
            List<Long> from = after.isEmpty() ? seen : after;
            long e = from.get(h.nextInt(from.size())), off = c + d - v.patchAddr.get(n);
            byte[] data = v.patchData.get(n);
            for (int j = 0; j < 4 && off >= 0 && off + j < data.length; j++) data[(int) off + j] = (byte) (e >> (8 * j));
            return v;
        }
        return null;
    }

    // Extra passes only: a fault at a small address in a body that addresses through GBR (mov @(d,GBR)) while the
    // vector starts with GBR 0 (no range gbr hint) gives GBR a fresh chunk, as entry() does for r0..r3 and r8..r14
    // (Dynamite Cop 8c0adde0 reads its mode byte at @(1,GBR) first: every run faulted at address 1). Line b carries it.
    static boolean gbr(TcVectors g, TcInputs.Vec v, long faultAddr) {
        if (faultAddr < 0 || faultAddr >= TcInputs.GEN_MAX_OFFSET || TcLate.GBRS.containsKey(v)) return false;
        boolean uses = false;
        for (ghidra.program.model.listing.Instruction in : g.listing.getInstructions(g.body, true)) {
            uses |= in.toString().toLowerCase().matches(".*@\\(\\w+,gbr\\).*");
        }
        if (!uses) return false;
        long c = g.genChunk(v, faultAddr);
        if (!g.genOwned(c)) return false;
        TcLate.GBRS.put(v, c);
        return true;
    }

    // Extra passes only: a run already repaired CUT_AFTER times is walking input records each of which needs its own
    // repair (a vertex strip of N records with a relative pointer each, Dynamite Cop 8c0bb880: the count is r9 = *r4++,
    // the first load). The oldest first load that is an input word over 16 and not yet set by a repair becomes a small
    // count, 1..4 (never 0: `dt` counts 0 down through 2^32); a pointer into the generator's memory is no count. Once per vector; then the repairs go on as before.
    static final int CUT_AFTER = 4;

    static boolean countCut(TcVectors g, TcInputs.Vec v, TcOracle.Result r, int repairs) {
        if (repairs != CUT_AFTER) return false;
        for (long[] ld : r.firstLoads) {
            long val = ld[3] & 0xffffffffL;
            if (ld[2] != 4 || val <= 16 || g.genOwned(val) || v.genPoked.containsKey(ld[1]) || !g.genInRam(ld[1])
                || TcCount.patchAt(v, ld[1], 4) == null) continue;
            TcCount.put(v, ld[1], 4, 1 + (val & 3));
            v.genPoked.put(ld[1], 1 + (val & 3));
            return true;
        }
        return false;
    }

    // A failed try for oracle_summary.json "examples": the reason, its repairs and the last loads (from TcVectors).
    static String describe(TcOracle.Result r, int repairs) {
        StringBuilder b = new StringBuilder(r.reason).append(" after ").append(repairs).append(" repair(s); last loads:");
        for (int i = Math.max(0, r.loads.size() - 4); i < r.loads.size(); i++) {
            long[] ld = r.loads.get(i);
            b.append(String.format(" [pc %s: %d bytes @%s = %s]", TcBase.hex(ld[0]), ld[2], TcBase.hex(ld[1]), TcBase.hex(ld[3])));
        }
        return b.toString();
    }

    // The most repairs one vector gets: MAX_REPAIRS (MAX_REPAIRS_RESCUE in the wide rescue), or the "repairs" limit of a
    // function project.json "oracle_limits" lists (script arg 14's fifth field, core/oracle_limits; tools/tx_repairs.py
    // lists one whose tries ran out of repairs). A walk over a table of pointers needs one repair per entry it
    // dereferences: twenty entries never fit twelve, so every try was invalid. Read again for each script run (g).
    private static TcVectors capOf;
    private static int listedCap;

    static int cap(TcVectors g) {
        if (capOf != g) {
            String[] a = g.getScriptArgs();
            String[] p = a.length > 14 && a[14].startsWith("lim:") ? a[14].substring(4).split("_") : new String[0];
            listedCap = p.length > 4 ? Integer.parseInt(p[4]) : 0;
            capOf = g;
        }
        return Math.max(g.wide ? TcVectors.MAX_REPAIRS_RESCUE : TcVectors.MAX_REPAIRS, listedCap);
    }
}
