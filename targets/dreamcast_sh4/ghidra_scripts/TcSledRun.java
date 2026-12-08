// Unbounded branch sleds in the oracle's runs (the census finds them: TcSled). Not a script itself.
//
// `shll2 rN; braf rN` followed by 4-byte slots has no bounds check: the code relies on its index being one of the
// slots. The inputs the oracle draws do not know that. An index past the last slot lands in whatever follows, in the
// body or not, so every such run was either meaningless or "executes code outside its body", which refuses the whole
// function (Dynamite Cop's clipping routines 8c0ae760, 8c0af460, 8c0b1060, 8c0b1ca0, 8c0bbdc0, 8c0bc880).
//
// of: the body's sleds, read from the listing as TcSled left them (a braf whose computed-jump references are the
// slots braf + 4, + 8, ...). past: a run arriving at one with an index outside its slots is an invalid vector (the
// program never does it), not a refusal.
// The index is constrained where it comes from:
//   bound   a callee that leaves the index register changed by an amount TcLive cannot work out (the clip-code
//           helper 8c0ae8a0 builds r9 bit by bit) is mocked with a change drawn from 0..slots-1 instead of TcLive's
//           pointer steps: header line K carries that set, so the C runners draw the same;
//   repair  an index that is an input itself (a loaded word, an entry register, a scripted call result whose value
//           the braf used) is redrawn inside the sled (TcVectors.runRepaired).
// A function without a sled is untouched: `on` is null and nothing here runs.
import ghidra.app.emulator.EmulatorHelper;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.*;
import java.util.*;

final class TcSledRun {
    static final String WHY = "sled index past its slots (an index from the inputs)";
    static TcSledRun on;  // the function being prepared (TcPrepare), null: no sled in its body

    final Map<Long, int[]> sleds = new TreeMap<>();  // braf address -> {index register, slots}

    static TcSledRun of(Listing listing, AddressSetView body, TcLive live) throws Exception {
        TcSledRun out = new TcSledRun();
        for (Instruction in : listing.getInstructions(body, true)) {
            int w = in.getProgram().getMemory().getShort(in.getAddress()) & 0xffff;
            if ((w & 0xf0ff) != 0x0023) continue;  // braf rN
            Set<Long> to = new HashSet<>();
            for (Reference r : in.getReferencesFrom()) if (r.getReferenceType().isFlow()) to.add(r.getToAddress().getOffset());
            int slots = 0;
            while (to.contains(in.getAddress().getOffset() + 4 + 4L * slots)) slots++;
            if (slots >= 2 && slots == to.size()) out.sleds.put(in.getAddress().getOffset(), new int[] {(w >> 8) & 0xf, slots});
        }
        if (out.sleds.isEmpty()) return null;
        for (int[] s : out.sleds.values()) {
            if (live == null || s[0] < 8 || s[0] > 14) continue;
            for (long[][] e : live.table.values()) {
                long[] d = e[s[0] - 8];
                if (d == TcLive.NONE || d.length != 0 || d == TcLive.OTHER) continue;
                e[s[0] - 8] = new long[s[1]];
                for (int i = 0; i < s[1]; i++) e[s[0] - 8][i] = i;
            }
        }
        return out;
    }

    // At pc, before its step: {braf, index register, the register's value, slots} when pc is a sled's braf and the
    // value is not 4 * one of its slots; else null.
    long[] past(TcOracle o, EmulatorHelper emu, long pc) {
        int[] s = sleds.get(pc);
        if (s == null) return null;
        long x = o.reg(emu, "r" + s[0]);
        return (x & 3) == 0 && x < 4L * s[1] ? null : new long[] {pc, s[0], x, s[1]};
    }

    // The input whose value the braf used as its index (value << 2 is the register's) gets one inside the sled: the
    // newest such load of a word the vector may set, else an entry register, else a call result the run used.
    static boolean repair(TcVectors g, TcInputs.Vec v, TcOracle.Result r, Random h) {
        long x = r.sled[2], to = h.nextInt((int) r.sled[3]);
        for (int i = r.loads.size() - 1; i >= 0; i--) {
            long[] ld = r.loads.get(i);
            long val = ld[3] & (ld[2] >= 4 ? 0xffffffffL : (1L << (8 * ld[2])) - 1);
            if (((val << 2) & 0xffffffffL) != x || !g.genInRam(ld[1]) || v.genPoked.containsKey(ld[1])) continue;
            if (ld[2] == 4) g.genPoke(v, ld[1], to);
            else if (TcCount.patchAt(v, ld[1], (int) ld[2]) != null) TcCount.put(v, ld[1], (int) ld[2], to);
            else continue;
            v.genPoked.put(ld[1], to);
            return true;
        }
        long[][] regs = {v.r, g.entryLow, g.entryGi, v.rets, g.entryLate};
        for (long[] a : regs) {
            for (int i = 0; a != null && i < a.length; i++) {
                if (((a[i] << 2) & 0xffffffffL) != x) continue;
                a[i] = to;
                return true;
            }
        }
        return false;
    }
}
