// Sentinel repair for a run that hits the call cap, or the rescue's step limit (walksToMarker) (TcVectors.runRepaired).
// Not a script itself; used by TcVectors.
//
// A loop that walks a table until an end marker and calls a function per entry (Power Stone 2 8c17f210:
// `for (p = r4; p->f4 != -1; p += 16) r |= fn(p, ...)`) never meets the marker in random input memory, so every vector
// runs to TcOracle.CALL_LIMIT mocked calls and is invalid; the call-cap fail-fast (TcVectors.CAP_FAIL_FAST) then refuses
// the function. The walk shows in the run's load log: one load pc whose effective addresses step by a constant stride
// in both the first and the last LOAD_LOG loads. Such a walker gets its end marker planted, as TcCount cuts a loop
// count: at iteration k (0..SMALL-1, from the vector's own random) of every walker load, the value is the immediate of
// a `cmp/eq #imm,r0` within LOOKAHEAD instructions after a walker load, or the constant of a register-register `cmp/eq`
// there whose other register a literal-pool load or `mov #imm` set within LOOKAHEAD instructions before it (a halfword
// command list ended by 0xff: `mov.w @(pool),r3; mov.w @r10+,r14; cmp/eq r3,r14`), then -1, then 0 (a NULL-terminated
// list), one candidate per rerun. The plant goes into the patch holding the word, else into a new patch of its own, and is kept
// through the vector's later repairs (restore). A loop whose end is a callee result (the mocks return 0 after 16 calls)
// shows no walker and is refused as before.
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.scalar.Scalar;
import java.util.*;

final class TcSentinel {
    static final int SMALL = 8;       // the walk ends at iteration 0..SMALL-1
    static final int MIN_STEPS = 3;   // a walker pc has at least this many logged loads, all one stride apart
    static final long MAX_STRIDE = 0x1000;
    static final int LOOKAHEAD = 8;   // instructions after a walker load searched for its compare

    final List<long[]> walkers = new ArrayList<>(); // {first address, stride (0: one way, uneven), size, direction}
    final List<List<Long>> paths = new ArrayList<>(); // per walker, the addresses its first logged loads read
    final List<Long> values = new ArrayList<>();    // the end markers still to try
    final List<long[]> planted = new ArrayList<>(); // {address, size, value}: the current plant
    boolean found, compared;
    int k;

    // A step-limited run of the overtime rescue is a walk past its end when a walker load is followed by a `cmp/eq
    // #imm` (Spawn 8c021748 walks records to -99: 13 of its first 16 runs at the step limit, the rest step-limited in
    // the rescue too): its end marker is planted before any loop count is cut. Without one (a loop count) TcCount cuts
    // as before, and the vector's random stream is untouched.
    boolean walksToMarker(TcVectors g, TcOracle.Result r, Random h) {
        if (!found) {
            found = true;
            find(g, r);
            if (compared) k = h.nextInt(SMALL);
        }
        return compared;
    }

    // Plants the next end marker in v for the call-capped (or walksToMarker) run r. Returns whether anything changed.
    boolean repair(TcVectors g, TcInputs.Vec v, TcOracle.Result r, Random h) {
        if (!found) {
            found = true;
            find(g, r);
            k = h.nextInt(SMALL);
        }
        if (values.isEmpty()) return false;
        long value = values.remove(0);
        planted.clear();
        for (long[] w : walkers) {
            List<Long> path = paths.get(walkers.indexOf(w));
            long a = w[1] != 0 ? w[0] + w[1] * k : k < path.size() ? path.get(k) : -1;
            if (a >= TcBase.RAM_LO && a + w[2] <= TcBase.RAM_HI) planted.add(new long[] {a, w[2], value});
        }
        if (planted.isEmpty()) return false;
        restore(v);
        return true;
    }

    // The planted end markers are back after a later repair.
    void restore(TcInputs.Vec v) {
        for (long[] p : planted) {
            int size = (int) p[1];
            if (TcCount.patchAt(v, p[0], size) == null) {
                v.patchAddr.add(p[0]);
                v.patchData.add(new byte[size]);
            }
            TcCount.put(v, p[0], size, p[2]);
        }
    }

    private void find(TcVectors g, TcOracle.Result r) {
        Map<Long, List<Long>> fp = new HashMap<>();
        // The first loads may step any distance one way: a list whose record sizes are random input words (a halfword
        // size times 4) leaps through memory at first, and only the zero memory it reaches last steps evenly.
        Map<Long, long[]> last = strides(r.loads, new HashMap<>(), MAX_STRIDE), first = strides(r.firstLoads, fp, 0xffffffffL);
        Set<Long> marks = new LinkedHashSet<>();
        for (Map.Entry<Long, long[]> e : last.entrySet()) {
            long[] f = first.get(e.getKey()), l = e.getValue();
            if (f == null || f[2] != l[2] || f[3] != l[3] || f[1] != l[1] && f[1] != 0 && l[1] != 0) continue;
            walkers.add(f);
            paths.add(fp.get(e.getKey()));
            marks.addAll(compares(g, e.getKey(), (int) f[2]));
        }
        if (walkers.isEmpty()) return;
        compared = !marks.isEmpty();
        marks.add(mask(-1, (int) walkers.get(0)[2]));
        marks.add(0L);
        values.addAll(marks);
    }

    // load pc -> {first address, stride, size, direction} for the pcs whose logged loads step by one constant stride,
    // or (stride 0) move one way by at most MAX_STRIDE a step: a walk over records of two sizes (Spawn 8c021748: a -1
    // record carries six floats), planted at the address it read at iteration k (path). A walk counts when its first
    // and last loads agree: the same stride, or the same direction where either is uneven.
    private static Map<Long, long[]> strides(List<long[]> loads, Map<Long, List<Long>> path, long maxStride) {
        Map<Long, List<long[]>> by = new LinkedHashMap<>();
        for (long[] ld : loads) by.computeIfAbsent(ld[0], x -> new ArrayList<>()).add(ld);
        Map<Long, long[]> out = new LinkedHashMap<>();
        for (Map.Entry<Long, List<long[]>> e : by.entrySet()) {
            List<long[]> l = e.getValue();
            if (l.size() < MIN_STEPS) continue;
            long stride = l.get(1)[1] - l.get(0)[1];
            boolean even = stride != 0 && Math.abs(stride) <= maxStride, oneWay = even;
            List<Long> at = new ArrayList<>(List.of(l.get(0)[1]));
            for (int i = 1; i < l.size(); i++) {
                long d = l.get(i)[1] - l.get(i - 1)[1];
                even &= d == stride;
                oneWay &= Long.signum(d) == Long.signum(stride) && Math.abs(d) <= maxStride;
                at.add(l.get(i)[1]);
            }
            if (!oneWay) continue;
            out.put(e.getKey(), new long[] {l.get(0)[1], even ? stride : 0, l.get(0)[2], Long.signum(stride)});
            path.put(e.getKey(), at);
        }
        return out;
    }

    // The end markers of the `cmp/eq` compares just after the load at pc (as `size` bytes, unsigned): an `#imm`, or a
    // compared register that holds a constant (constant).
    private static List<Long> compares(TcVectors g, long pc, int size) {
        List<Long> out = new ArrayList<>();
        Instruction in = g.listing.getInstructionAt(g.toAddr(pc));
        for (int i = 0; in != null && i < LOOKAHEAD; i++, in = in.getNext()) {
            if (i == 0 || !in.getMnemonicString().toLowerCase().replace("_", "").equals("cmp/eq")) continue;
            for (int op = 0; op < in.getNumOperands(); op++) {
                for (Object o : in.getOpObjects(op)) {  // getScalar(0) is null for SH-4's `#imm`
                    Long c = o instanceof Scalar ? Long.valueOf(((Scalar) o).getSignedValue())
                        : o instanceof Register ? constant(g, in, (Register) o) : null;
                    if (c != null) out.add(mask(c, size));
                }
            }
        }
        return out;
    }

    // The value reg holds at the compare cmp when the nearest instruction before it (at most LOOKAHEAD back, in address
    // order) that writes reg is a literal-pool load or a `mov #imm`; null when it is anything else, or none is found.
    private static Long constant(TcVectors g, Instruction cmp, Register reg) {
        Instruction in = cmp.getPrevious();
        for (int i = 0; in != null && i < LOOKAHEAD; i++, in = in.getPrevious()) {
            boolean writes = false;
            for (Object o : in.getResultObjects()) writes |= o instanceof Register && ((Register) o).getName().equalsIgnoreCase(reg.getName());
            if (!writes) continue;
            Long pool = g.poolValue(in);
            if (pool != null) return pool;
            if (!in.getMnemonicString().toLowerCase().replace("_", "").equals("mov")) return null;
            for (Object o : in.getOpObjects(0)) if (o instanceof Scalar) return ((Scalar) o).getSignedValue();
            return null;
        }
        return null;
    }

    private static long mask(long value, int size) {
        return size >= 4 ? value & 0xffffffffL : value & ((1L << (8 * size)) - 1);
    }
}
