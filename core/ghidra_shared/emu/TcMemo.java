// The oracle's per-step lookups, remembered (SH-4). Every emulated step asks the same questions of an instruction
// that cannot change during one function's prepare: which instructions the step runs (TcLoads.stepInstructions, two
// listing lookups), which registers it wrote on the path its mode bits took (TcTrack.written: its p-code, walked with
// pattern matches), whether it is an endless `bra .` (TcExit.halts), and the hex text of words and bytes (TcBase.hex,
// bytesHex: String.format). With DP_ORACLE_STEP_MEMO=1 (config oracle_step_memo sets it, core/ghidra_server.jvm_env)
// each answer is kept the first time it is asked and given back after; every emulator read the old code made is still
// made, in the same order (TcTrack's tree of mode reads). Off (the default): on() is false and the old code runs.
// The guard: on the first hit of each kept answer, the old code runs too (from the same values, no emulator access);
// a difference disables the memo for the JVM with one "TcMemo: disabled" line and the fresh answer is used. The hex
// tables are checked against String.format at class load the same way. Counts go to the Ghidra log (Msg.info) only,
// never into a harness file. Not a script itself; TcLoads, TcTrack, TcExit and TcBase call it.
// A second switch, DP_ORACLE_TAIL_MEMO=1 (config oracle_tail_memo), keeps TcTail.extent per function entry (kind
// "extent"), with the same first-hit guard; a difference there prints one "TcMemo: tail disabled" line and turns off
// only that switch (tailOn), never the step memo. A third, DP_ORACLE_SMALL_MEMO=1 (config oracle_small_memo), keeps
// small per-step costs (TcKeep, TcTrack's written-args lists, TcCount's compare parses; kinds "register", "fpu",
// "count", "args"), guarded the same way: "TcMemo: small disabled" turns off only smallOn.
// Nearest existing: TcCtxCap - the other emulator speed switch, but it removes one throw inside Ghidra's decode and
// keeps nothing; these are our scripts' own lookups.
import ghidra.util.Msg;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Function;
import java.util.function.ToLongFunction;

public final class TcMemo {
    static final boolean ON = "1".equals(System.getenv("DP_ORACLE_STEP_MEMO"));
    // All final, so TcServe keeps them across requests (it resets only non-final statics): JVM-wide state.
    private static final AtomicBoolean DEAD = new AtomicBoolean(!ON);
    static final boolean TAIL = "1".equals(System.getenv("DP_ORACLE_TAIL_MEMO"));
    private static final AtomicBoolean TAIL_DEAD = new AtomicBoolean(!TAIL);
    static final boolean SMALL = "1".equals(System.getenv("DP_ORACLE_SMALL_MEMO"));
    private static final AtomicBoolean SMALL_DEAD = new AtomicBoolean(!SMALL);
    static final int STEPS = 0, WRITTEN = 1, HALTS = 2, EXTENT = 3, REGS = 4, FPU = 5, COUNT = 6, ARGS = 7;
    private static final String[] KINDS = {"stepInstructions", "written", "halts", "extent", "register", "fpu", "count",
        "args"};
    private static final long[] HIT = new long[KINDS.length], MISS = new long[KINDS.length];  // the prepare's thread
    private static final char[] DIGITS = "0123456789abcdef".toCharArray();
    private static final String[] HEX2 = new String[256];

    static {
        for (int i = 0; i < 256; i++) HEX2[i] = new String(new char[] {DIGITS[i >> 4], DIGITS[i & 15]});
        for (long v : new long[] {0, 1, 0x80000000L, 0xffffffffL}) {
            if (!hex8(v).equals(String.format("%08x", v & 0xffffffffL))) off("hex8 " + v);
        }
        for (int i = 0; i < 256; i++) if (!hex2((byte) i).equals(String.format("%02x", i))) off("hex2 " + i);
        if (ON || TAIL || SMALL) Runtime.getRuntime().addShutdownHook(new Thread(TcMemo::report));
    }

    private TcMemo() {
    }

    static boolean on() {
        return !DEAD.get();
    }

    // The tail switch (TcTail.extent): on with DP_ORACLE_TAIL_MEMO=1 until its guard finds a difference.
    static boolean tailOn() {
        return !TAIL_DEAD.get();
    }

    // The small switch (TcKeep and the small memos): on with DP_ORACLE_SMALL_MEMO=1 until a guard finds a difference.
    static boolean smallOn() {
        return !SMALL_DEAD.get();
    }

    // TcBase.hex: the low 32 bits as 8 lower-case hex digits.
    static String hex8(long v) {
        char[] c = new char[8];
        for (int i = 7; i >= 0; i--, v >>>= 4) c[i] = DIGITS[(int) (v & 15)];
        return new String(c);
    }

    // TcBase.bytesHex: one byte as 2 lower-case hex digits.
    static String hex2(byte b) {
        return HEX2[b & 0xff];
    }

    static void hit(int kind) {
        HIT[kind]++;
    }

    static void miss(int kind) {
        MISS[kind]++;
    }

    // The guard: true when the kept answer equals the old code's; else that kind's switch is off for the JVM.
    static boolean same(int kind, Object at, boolean equal) {
        if (!equal) off(kind, KINDS[kind] + " at " + at + " differs from the old code");
        return equal;
    }

    // Kept answers by address offset (one address space): open addressing on a long key, no boxing and no
    // Address.hashCode on every step. get: null when absent; put: only for an absent key.
    static final class Table<T> {
        private long[] keys = new long[256];
        private Object[] vals = new Object[256];
        private int n;

        @SuppressWarnings("unchecked")
        T get(long k) {
            int m = keys.length - 1;
            for (int i = slot(k, m); vals[i] != null; i = (i + 1) & m) {
                if (keys[i] == k) return (T) vals[i];
            }
            return null;
        }

        void put(long k, T v) {
            if (2 * (n + 1) > keys.length) {
                long[] ok = keys;
                Object[] ov = vals;
                keys = new long[ok.length * 2];
                vals = new Object[ok.length * 2];
                for (int i = 0; i < ok.length; i++) if (ov[i] != null) insert(ok[i], ov[i]);
            }
            insert(k, v);
            n++;
        }

        private void insert(long k, Object v) {
            int m = keys.length - 1, i = slot(k, m);
            while (vals[i] != null) i = (i + 1) & m;
            keys[i] = k;
            vals[i] = v;
        }

        private static int slot(long k, int m) {
            return (int) ((k * 0x9e3779b97f4a7c15L) >>> 40) & m;
        }
    }

    // A kept answer and whether its first hit was checked against the old code.
    static final class Entry<T> {
        final T value;
        boolean checked;

        Entry(T value) {
            this.value = value;
        }
    }

    // An answer that depends on emulator reads made while computing it (TcTrack.path's mode bits): a tree of the reads
    // in the order made, each node the register read and, by the value read, the next node; a leaf holds the answer
    // (null kept too). get() makes the same reads in the same order as computing would: a hit reads down the tree;
    // a miss computes again with the values already read handed back, not read again, and reads the rest.
    static final class Tree<T> {
        private static final class Node<T> {
            String reg;                        // null at a leaf
            final Map<Long, Node<T>> next = new HashMap<>();
            T value;
            boolean checked;
        }

        private Node<T> root;

        // read: one emulator read; compute: the answer from a read function (old: the old code, for the guard).
        T get(ToLongFunction<String> read, Function<ToLongFunction<String>, T> compute,
              Function<ToLongFunction<String>, T> old, Object at) {
            List<String> regs = new ArrayList<>();
            List<Long> vals = new ArrayList<>();
            Node<T> n = root;
            while (n != null && n.reg != null) {
                long v = read.applyAsLong(n.reg);
                regs.add(n.reg);
                vals.add(v);
                n = n.next.get(v);
            }
            if (n != null) {
                hit(WRITTEN);
                if (n.checked) return n.value;
                n.checked = true;
                int[] k = {0};
                T fresh;
                try {
                    fresh = old.apply(r -> {
                        int i = k[0]++;
                        if (i >= vals.size() || !regs.get(i).equals(r)) throw new IllegalStateException("read " + r);
                        return vals.get(i);
                    });
                } catch (IllegalStateException e) {
                    same(WRITTEN, at, false);  // the old code reads otherwise: off; no read the old code made is added
                    return n.value;
                }
                return same(WRITTEN, at, Objects.equals(fresh, n.value)) ? n.value : fresh;
            }
            miss(WRITTEN);
            int known = vals.size();
            int[] k = {0};
            T value = compute.apply(r -> {
                int i = k[0]++;
                if (i < known) {
                    if (!regs.get(i).equals(r)) off("written at " + at + ": read " + r + " where " + regs.get(i));
                    return vals.get(i);
                }
                long v = read.applyAsLong(r);
                regs.add(r);
                vals.add(v);
                return v;
            });
            put(regs, vals, value);
            return value;
        }

        private void put(List<String> regs, List<Long> vals, T value) {
            Node<T> n = root, parent = null;
            int i = 0;
            for (; n != null && n.reg != null && i < regs.size(); i++) {
                parent = n;
                n = n.next.get(vals.get(i));
            }
            if (n != null) return;  // a leaf already (cannot be: get() walked the same reads)
            Node<T> head = new Node<>(), at = head;
            for (int j = i; j < regs.size(); j++) {
                at.reg = regs.get(j);
                Node<T> c = new Node<>();
                at.next.put(vals.get(j), c);
                at = c;
            }
            at.value = value;
            if (parent == null) root = head;
            else parent.next.put(vals.get(i - 1), head);
        }
    }

    // TcLoads' constructor (once per prepare): the last prepare's counts to the log, then zeroed.
    static void begin() {
        if (ON || TAIL || SMALL) report();
        for (int i = 0; i < KINDS.length; i++) {
            HIT[i] = 0;
            MISS[i] = 0;
        }
    }

    private static void report() {
        StringBuilder b = new StringBuilder("TcMemo:");
        long any = 0;
        for (int i = 0; i < KINDS.length; i++) {
            b.append(' ').append(KINDS[i]).append(' ').append(HIT[i]).append('/').append(MISS[i]);
            any += HIT[i] + MISS[i];
        }
        b.append(" (hits/misses)").append(ON && DEAD.get() ? " off" : "");
        b.append(TAIL && TAIL_DEAD.get() ? " tail off" : "").append(SMALL && SMALL_DEAD.get() ? " small off" : "");
        if (any > 0) Msg.info(TcMemo.class, b.toString());
    }

    static void off(String why) {
        if (!DEAD.getAndSet(true) && ON) Msg.info(TcMemo.class, "TcMemo: disabled (" + why + ")");
    }

    // off by kind: "extent" turns off the tail switch only, the small memos' kinds the small switch only, the
    // others the step memo.
    static void off(int kind, String why) {
        if (kind == EXTENT) {
            if (!TAIL_DEAD.getAndSet(true) && TAIL) Msg.info(TcMemo.class, "TcMemo: tail disabled (" + why + ")");
        } else if (kind >= REGS) {
            if (!SMALL_DEAD.getAndSet(true) && SMALL) Msg.info(TcMemo.class, "TcMemo: small disabled (" + why + ")");
        } else {
            off(why);
        }
    }
}
