// A callee's register outputs in r4..r7 (TcLive's table entries 7..10). Not a script itself; TcPrepare calls prepare()
// and TcLive.of calls outs() per callee, TcVectors writes header() and exp().
//
// Hand-written library leaves hand a result back in an argument register: Spawn's vertex leaves 8c0602a0 and 8c060ca0
// return with r4 advanced past the vertex stream, and Lib_RenderModelAlpha (8c05fec2) reads the next mesh header
// through that r4. A mocked callee used to leave r4..r7 as they were (the ABI: they are dead after a call), so C that
// kept its own r4 matched the judge and faulted in the port. Now, per callee, the value of r4..r7 at each of its
// returns against its entry value (TcLive.Deltas, following its own calls: follow()) is
//   NONE (kept on every path), {d..} (rK + a constant), UNKNOWN (from rK, offset unknown) or OTHER (not from rK);
// a caller that reads rK after a call to it before writing it (TcStrict.walk from the return address) gets the same
// model TcLive gives r8..r14: rK += d, one of the set, or STEP * (1..3), drawn per vector and call (header lines K
// "K target 4..7 n d..", line A). The C runners hand it over through sh4_r / sh4_set_r. OTHER is never guessed: such a
// (callee, register) a caller reads is reported (meta "r_out_left") and left as before.
// The callee's own side (exported): a function whose rK is not NONE and that some caller reads after calling it has
// rK compared at exit (vectors.txt "O mask", expected.txt "RO v4 v5 v6 v7"), and counts rK as read at its returns
// (TcStrict.walk), so the strict judge's junk never lands there. Without any of this every harness byte is as before.
// A tail jump into the function (bra/braf/jmp, which Ghidra types as a call) has no return address: the walk from
// jump + 4 ran past the jumper's code (its literal pool, nops or the next function) and answered "all read" (the
// mutation audit's 9 Dreamcast false exports, docs/proofs/2026-11-07/maudit-triage.md (b)). With target.json
// "tcout_tail_exports" the function returns where its jumper returns, so the reads are the jumper's own callers',
// followed up the tail chain (readAfter). Off, every harness byte is as before (the stamp scope tcout_tail_exports).
// r1..r3 (k 4..6, after r4..r7): hand-written leaves also hand a pointer back in a scratch register (Dynamite Cop
// 8c0af200 leaves r2 at the vertex it read, 8c0af2e0 reads through it after the caller's next bsr). Only NONE or OTHER
// (a value from rK's entry is no caller's argument), so a caller's read is r_out_left (its C hands rK over through
// sh4_r), and the leaf exports it: "O mask" bits 4..6, RO's three more words (r1 r2 r3). Every other harness byte is as
// before (the stamp scope tcout_low, finder core/regout_low.scope).
// The port also tracks r0..r3 and fr0..fr11 independently of the mock's return word and RO vector fields.
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.Reference;
import java.util.*;

final class TcOut {
    static int exported;                                        // TcFlow masks of r4..r7 compared at exit
    static TcLive.Deltas follow;                                // the outs, the callee's own calls followed
    static TcBase base;                                         // the function's script (TcSum: lowParams)
    static final int MAX_CHAIN = 16;                            // tail jumps followed up one chain (past it: all read)
    static final Map<Long, String> left = new TreeMap<>(), out = new TreeMap<>();  // callee -> "r4,r6" (meta)
    static final int NK = 7;                                    // k 0..3: r4..r7, k 4..6: r1..r3
    static final int SCRATCH = TcFlow.LOW | 0xfff;
    static final Map<Long, String> scratchOut = new TreeMap<>();
    static int scratchExports;

    static int reg(int k) {
        return k < 4 ? 4 + k : k - 3;
    }

    static int bit(int k) {
        return TcFlow.maskOf("r" + reg(k));
    }

    // TcPrepare, before TcLive.of: the function's own outputs some caller reads (exported).
    static void prepare(TcBase s, boolean on, boolean tail) {
        Program prog = s.getCurrentProgram();
        base = s;
        exported = TcStrict.exitLive = 0;
        left.clear();
        out.clear();
        scratchOut.clear();
        scratchExports = 0;
        if (!on) return;
        follow = new TcLive.Deltas(prog);
        follow.follow = true;
        long[][] o = follow.outs(s.fn);
        int want = 0;
        for (int k = 0; k < NK; k++) if (o[k] != TcLive.NONE) want |= bit(k);
        int scratch = s.sig.summary(s.fn).writes & SCRATCH;
        if ((want | scratch) == 0) return;
        int ex = 0;
        FunctionManager fm = prog.getFunctionManager();
        for (Reference r : prog.getReferenceManager().getReferencesTo(s.fn.getEntryPoint())) {
            Function c = r.getReferenceType().isCall() ? fm.getFunctionContaining(r.getFromAddress()) : null;
            if (c == null) continue;
            if (want != 0) ex |= tail ? readAfter(prog, r, c, want, new HashSet<>(), 0, false)
                : want & lowWalk(prog, TcTail.extent(prog, c), r.getFromAddress().add(4));
            if (scratch != 0)
                scratchExports |= readAfter(prog, r, c, scratch, new HashSet<>(), 0, true);
        }
        exported = TcStrict.exitLive = ex;
    }

    // The registers of want read after the reference r (in c) to a function: a call's, walked from its return address
    // (TcStrict.walk); a tail jump's (bra, braf, jmp) are those c's own callers read, up the chain. A cycle adds
    // nothing; a chain past MAX_CHAIN reads all of want (as the walk past the code did).
    static int readAfter(Program prog, Reference r, Function c, int want, Set<Long> seen, int depth, boolean scratch) {
        Instruction ins = prog.getListing().getInstructionAt(r.getFromAddress());
        String mn = ins == null ? "" : ins.getMnemonicString().toLowerCase().replace("_", "");
        if (!mn.equals("bra") && !mn.equals("braf") && !mn.equals("jmp")) {
            AddressSetView ext = TcTail.extent(prog, c);
            Address start = r.getFromAddress().add(4);
            return want & (scratch ? scratchWalk(prog, ext, start, 0) : lowWalk(prog, ext, start));
        }
        if (depth >= MAX_CHAIN) return want;
        if (!seen.add(c.getEntryPoint().getOffset())) return 0;
        int ex = 0;
        FunctionManager fm = prog.getFunctionManager();
        for (Reference q : prog.getReferenceManager().getReferencesTo(c.getEntryPoint())) {
            Function d = q.getReferenceType().isCall() ? fm.getFunctionContaining(q.getFromAddress()) : null;
            if (d != null) ex |= readAfter(prog, q, d, want, seen, depth + 1, scratch);
            if (ex == want) break;
        }
        return ex;
    }

    // TcStrict.walk, and a call on the way reads the r1..r3 its callee reads (TcSum: 8c0aef80 never reads the r2
    // 8c0af200 leaves; its next callee 8c0af2e0 does, param_r2). Only r1..r3 bits are added; the junk's own walks
    // (TcStrict.readsAfter) are as before.
    static int lowWalk(Program prog, AddressSetView ext, Address start) {
        return TcStrict.walk(prog, ext, start, TcStrict.R1_7, TcStrict.exitLive,
            in -> in.getFlowType().isCall() ? params(prog, in) & (bit(4) | bit(5) | bit(6)) : 0);
    }

    static int scratchWalk(Program prog, AddressSetView ext, Address start, int exit) {
        return TcStrict.walk(prog, ext, start, SCRATCH, exit, in -> params(prog, in));
    }

    static int params(Program prog, Instruction in) {
        int m = 0;
        for (Reference r : in.getReferencesFrom()) {
            Function g = r.getReferenceType().isCall() ? prog.getFunctionManager().getFunctionAt(r.getToAddress()) : null;
            if (g != null) m |= base.sig.summary(g).reads;
        }
        return m;
    }

    // TcLive.of, per callee g of the function: e[7 + k] for each rK g leaves changed that the function reads after a
    // call to g. Whether any was set.
    static boolean outs(TcBase s, Function g, long[][] e) {
        Program prog = s.getCurrentProgram();
        long[][] o = follow.outs(g);
        int read = 0, scratchRead = 0, low = bit(4) | bit(5) | bit(6);
        AddressSetView ext = TcTail.extent(prog, s.fn);
        for (Instruction in : prog.getListing().getInstructions(ext, true)) {
            for (Reference r : in.getReferencesFrom()) {
                if (r.getReferenceType().isCall() && r.getToAddress().equals(g.getEntryPoint())) {
                    String mn = in.getMnemonicString().toLowerCase().replace("_", "");
                    boolean jump = mn.equals("bra") || mn.equals("braf") || mn.equals("jmp");  // r1..r3: its callers'
                    read |= lowWalk(prog, ext, in.getAddress().add(4)) & (jump ? ~low : -1);  // reads (exported)
                    scratchRead |= jump ? scratchExports
                        : scratchWalk(prog, ext, in.getAddress().add(4), scratchExports);
                }
            }
        }
        boolean any = false;
        long at = g.getEntryPoint().getOffset();
        int scratch = scratchRead & s.sig.summary(g).writes;
        if (scratch != 0) scratchOut.put(at, names(scratch));
        for (int k = 0; k < NK; k++) {
            if ((read & bit(k)) == 0 || o[k] == TcLive.NONE) continue;
            Map<Long, String> m = o[k] == TcLive.OTHER || k >= 4 ? left : out;
            m.merge(at, "r" + reg(k), (x, y) -> x + "," + y);
            if (o[k] == TcLive.OTHER || k >= 4) continue;
            e[7 + k] = o[k];
            any = true;
        }
        return any;
    }

    // Deltas.solve at a return: rK against its entry value.
    static void exit(TcLive.Deltas.St s, List<Set<Long>> ox, boolean[] unk, boolean[] oth) {
        for (int k = 0; k < 4; k++) {
            if (s.base[4 + k] == 4 + k) ox.get(k).add(s.off[4 + k]);
            else if (s.base[4 + k] == TcLive.Deltas.ARG + k) unk[k] = true;
            else oth[k] = true;
        }
        for (int k = 4; k < NK; k++) {  // r1..r3: kept, or OTHER
            if (s.base[reg(k)] == reg(k)) ox.get(k).add(s.off[reg(k)]);
            else oth[k] = true;
        }
    }

    // Deltas.solve's end: per rK, NONE, {d..}, UNKNOWN or OTHER.
    static long[][] classify(List<Set<Long>> ox, boolean[] unk, boolean[] oth) {
        long[][] ou = new long[NK][];
        for (int k = 0; k < NK; k++) {
            Set<Long> e = ox.get(k);
            if (k >= 4) {
                ou[k] = oth[k] || !e.isEmpty() && !e.equals(Set.of(0L)) ? TcLive.OTHER : TcLive.NONE;
                continue;
            }
            ou[k] = oth[k] ? TcLive.OTHER : unk[k] || e.size() > TcLive.MAX_SET ? TcLive.UNKNOWN
                : e.isEmpty() || e.equals(Set.of(0L)) ? TcLive.NONE : e.stream().mapToLong(Long::longValue).toArray();
        }
        return ou;
    }

    // Deltas.call in follow mode, after r0..r7 were clobbered: the callee's r4..r7 outs, of the value at the call.
    static void follow(TcLive.Deltas.St s, long[][] o, TcLive.Deltas.St was) {
        for (int k = 0; k < 4; k++) {
            int b = was.base[4 + k], a = TcLive.Deltas.arg(b);
            long[] x = o[k];
            if (x == TcLive.OTHER || b == TcLive.Deltas.TOP || x != TcLive.NONE && x.length != 1 && a < 0) continue;
            s.base[4 + k] = x == TcLive.NONE || x.length == 1 ? b : TcLive.Deltas.ARG + a;
            s.off[4 + k] = x == TcLive.NONE ? was.off[4 + k] : x.length == 1 ? was.off[4 + k] + x[0] : 0;
        }
    }

    // vectors.txt header line "O mask" (bit k: r(4+k) compared at exit), only with exports.
    static String header() {
        int m = 0;
        for (int k = 0; k < NK; k++) if ((exported & bit(k)) != 0) m |= 1 << k;
        return m == 0 ? "" : "O " + m + "\n";
    }

    // expected.txt "RO v4 v5 v6 v7" at exit (TcExit.collect: Result.ro), only with exports; "v1 v2 v3" after them only
    // with an r1..r3 export.
    static String exp(TcOracle.Result r) {
        if (exported == 0 || r.halted) return "";
        int low = 0;
        for (int k = 4; k < NK; k++) low |= exported & bit(k);
        return String.format("\nRO %08x %08x %08x %08x", r.ro[0], r.ro[1], r.ro[2], r.ro[3])
            + (low == 0 ? "" : String.format(" %08x %08x %08x", r.ro[5], r.ro[6], r.ro[7]));
    }

    // meta.json: "r_out" {"callee": "r4,r6"} modelled, "r_out_left" the same not modelled (OTHER), "r_exports".
    static String meta() {
        StringBuilder b = new StringBuilder();
        if (!out.isEmpty()) b.append(",\n  \"r_out\": ").append(json(out));
        if (!left.isEmpty()) b.append(",\n  \"r_out_left\": ").append(json(left));
        if (!scratchOut.isEmpty()) b.append(",\n  \"scratch_out\": ").append(json(scratchOut));
        if (scratchExports != 0) b.append(",\n  \"scratch_exports\": \"").append(names(scratchExports)).append('"');
        if (exported != 0) {
            StringBuilder x = new StringBuilder();
            for (int k = 0; k < NK; k++) if ((exported & bit(k)) != 0) x.append(x.length() > 0 ? "," : "").append("\"r" + reg(k) + "\"");
            b.append(",\n  \"r_exports\": [").append(x).append(']');
        }
        return b.toString();
    }

    static String names(int mask) {
        StringJoiner names = new StringJoiner(",");
        for (int k = 0; k < 24; k++) if ((mask & (1 << k)) != 0) names.add(TcFlow.nameOf(k));
        return names.toString();
    }

    static String json(Map<Long, String> m) {
        StringBuilder b = new StringBuilder();
        for (Map.Entry<Long, String> e : m.entrySet()) {
            b.append(b.length() > 0 ? "," : "").append(String.format("\"%08x\":\"%s\"", e.getKey(), e.getValue()));
        }
        return "{" + b + "}";
    }
}
