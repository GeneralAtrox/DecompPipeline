// TcServe's stack sampler (tools/bench_rawc.py), off unless the environment sets TCSERVE_SAMPLE_MS (> 0) and TCSERVE_SAMPLE_DIR:
// a daemon thread reads the request thread's stack every that many ms and counts each sample under a key
// "outer|own|inner|top|call|@mark": outer the method TcPrepare.run was in at that moment, own the innermost script
// (default-package) frame, inner the outermost frame whose "class.method" matches TCSERVE_SAMPLE_INNER (a regex; "-"
// when none), top the innermost frame of all, call the frame own called; a sample in Throwable.fillInStackTrace or
// Throwable.<init> adds "|thrown" (after the mark): the 14 frames with line numbers ("<" between them) above the exception's own
// constructors (Throwable, Exception, UsrException, AddressOverflowException) and addNoWrap, the first one its class. The counts go to <dir>/<function>.txt,
// rewritten every 5 s and at the request's end (a request killed at its limit keeps its last counts), with lines
// "# name values" of the oracle's counters as last read (counters). For those TcServe runs TcPrepare
// itself (TcServe.runPrepare) to hold its instance; it only reads, so no harness byte depends on it, and this file is not in
// the stamped folder. mark: the first frame from the innermost outward that MARKS names, by its phase (decode,
// generation, tracker, execution, breakpoints, access: EmulatorHelper's register and memory reads and writes), "-"
// when none. The file's footer adds "# gc <ms> <collections>" (this request's, all collectors) and "# jvm <the JVM's
// input arguments>".
//
// Nearest existing: TcServe.java - it held this class until it passed 400 lines (2026-12-07); moved out unchanged.
import java.lang.management.GarbageCollectorMXBean;
import java.lang.management.ManagementFactory;
import java.lang.reflect.Field;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;
import java.util.regex.Pattern;

/** The stack sampler (see the file's head). Never throws into the request: a failure only ends the sampling. */
final class TcSampler extends Thread {
    private final Thread target;
    private final long ms;
    private final Pattern inner;
    private final Path out;
    private final Map<String, Integer> counts = new HashMap<>();
    private volatile boolean stop;
    volatile Object script;  // the running TcPrepare (runPrepare), read by counters
    private int total;
    private final Object writing = new Object();  // not the Thread's own monitor (join waits on it)
    private final long[] gc0 = gc();  // GC time and collections at the request's start
    private static final Map<String, String> MARKS = Map.ofEntries(
        Map.entry("Disassembler.pseudoDisassembleBlock", "decode"), Map.entry("PseudoInstruction.getPcode", "generation"),
        Map.entry("SleighInstructionPrototype.getPcode", "generation"), Map.entry("MemoryAccessFilter.filterWrite", "tracker"),
        Map.entry("MemoryAccessFilter.filterRead", "tracker"), Map.entry("Emulate.executeCurrentOp", "execution"),
        Map.entry("BreakTableCallBack.doAddressBreak", "breakpoints"), Map.entry("EmulatorHelper.readRegister", "access"),
        Map.entry("EmulatorHelper.writeRegister", "access"), Map.entry("EmulatorHelper.readMemory", "access"),
        Map.entry("EmulatorHelper.writeMemory", "access"));

    private TcSampler(Thread target, long ms, Pattern inner, Path out) {
        super("TcServe-sampler");
        setDaemon(true);
        this.target = target;
        this.ms = ms;
        this.inner = inner;
        this.out = out;
    }

    static TcSampler start(Thread target, String fn) {
        try {
            String ms = System.getenv("TCSERVE_SAMPLE_MS"), dir = System.getenv("TCSERVE_SAMPLE_DIR");
            if (ms == null || dir == null || Long.parseLong(ms.trim()) <= 0) return null;
            String re = System.getenv("TCSERVE_SAMPLE_INNER");
            TcSampler s = new TcSampler(target, Long.parseLong(ms.trim()), re == null || re.isEmpty() ? null
                : Pattern.compile(re), Paths.get(dir, fn.replaceAll("[^0-9A-Za-z_]", "_") + ".txt"));
            s.start();
            return s;
        } catch (RuntimeException e) {
            return null;
        }
    }

    static void end(TcSampler s) {
        if (s == null) return;
        s.stop = true;
        s.interrupt();
        try {
            s.join(5000);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        s.write();
    }

    @Override
    public void run() {
        long flush = System.currentTimeMillis() + 5000;
        while (!stop) {
            try {
                Thread.sleep(ms);
            } catch (InterruptedException e) {
                break;
            }
            String k = key(target.getStackTrace());
            synchronized (counts) {
                counts.merge(k, 1, Integer::sum);
                total++;
            }
            if (System.currentTimeMillis() > flush) {
                write();
                flush = System.currentTimeMillis() + 5000;
            }
        }
    }

    private String key(StackTraceElement[] st) {
        String outer = "-", own = "-", in = "-", call = "-";
        for (int i = st.length - 1; i > 0; i--) {  // from the bottom: TcPrepare.run, then the frame it called
            if (st[i].getClassName().equals("TcPrepare") && st[i].getMethodName().equals("run")) {
                outer = name(st[i - 1]);
                break;
            }
        }
        for (int i = 0; i < st.length; i++) {
            if (st[i].getClassName().indexOf('.') < 0) {  // the scripts are in the default package
                own = name(st[i]);
                if (i > 0) call = name(st[i - 1]);
                break;
            }
        }
        for (int i = st.length - 1; inner != null && i >= 0; i--) {
            if (inner.matcher(st[i].getClassName() + "." + st[i].getMethodName()).find()) {
                in = name(st[i]);
                break;
            }
        }
        String mark = "-";  // the innermost frame MARKS names
        for (int i = 0; i < st.length && mark.equals("-"); i++) mark = MARKS.getOrDefault(name(st[i]), "-");
        String key = outer + "|" + own + "|" + in + "|" + (st.length > 0 ? name(st[0]) : "-") + "|" + call + "|@" + mark;
        if (st.length == 0 || !st[0].getClassName().equals("java.lang.Throwable")) return key;
        StringBuilder t = new StringBuilder();
        int i = 1;
        String exc = "?";
        for (; i < st.length && (st[i].getMethodName().equals("<init>") || st[i].getMethodName().equals("fillInStackTrace")
            || st[i].getMethodName().equals("addNoWrap")); i++) {
            if (st[i].getMethodName().equals("<init>")) exc = st[i].getClassName();
        }
        t.append(exc.substring(exc.lastIndexOf('.') + 1));
        for (int n = 0; i < st.length && n < 14; i++, n++) t.append('<').append(name(st[i])).append(':').append(st[i].getLineNumber());
        return key + "|" + t;
    }

    /** "# name values" lines of the running TcPrepare's counters, read without locks (a report only; "" when none):
     * work (TcOracle workSteps, workRuns), tried and valid (TcVectors, dev and hidden), ended (tries whose reason
     * was the step limit, the call cap: TcVectors.invalid of the pass now running, the overtime rescue's own once
     * it starts), overtime (1 in the overtime rescue: TcOracle.countRepair). */
    private String counters() {
        Object s = script;
        if (s == null) return "";
        StringBuilder b = new StringBuilder();
        try {
            b.append("# work ").append(field(s, "workSteps")).append(' ').append(field(s, "workRuns")).append('\n');
            for (String n : new String[] {"tried", "valid"}) {
                if (field(s, n) instanceof int[] v) b.append("# ").append(n).append(' ').append(v[0]).append(' ').append(v[1]).append('\n');
            }
            long lim = 0, cap = 0;
            if (field(s, "invalid") instanceof Map<?, ?> m) {
                for (Map.Entry<?, ?> e : new ArrayList<>(m.entrySet())) {
                    String k = String.valueOf(e.getKey());
                    int c = e.getValue() instanceof Integer i ? i : 0;
                    if (k.startsWith("step limit")) lim += c;
                    if (k.startsWith("more than ") && k.contains(" calls")) cap += c;
                }
            }
            b.append("# ended ").append(lim).append(' ').append(cap).append('\n');
            b.append("# overtime ").append(Boolean.TRUE.equals(field(s, "countRepair")) ? 1 : 0).append('\n');
        } catch (RuntimeException e) {
            return b.toString();  // a map changed while read: the lines so far
        }
        return b.toString();
    }

    private static Object field(Object o, String n) {
        for (Class<?> c = o.getClass(); c != null; c = c.getSuperclass()) {
            try {
                Field f = c.getDeclaredField(n);
                f.setAccessible(true);
                return f.get(o);
            } catch (NoSuchFieldException e) {
                // declared in a superclass
            } catch (IllegalAccessException e) {
                return null;
            }
        }
        return null;
    }

    private static long[] gc() {
        long ms = 0, n = 0;
        for (GarbageCollectorMXBean b : ManagementFactory.getGarbageCollectorMXBeans()) {
            ms += Math.max(0, b.getCollectionTime());
            n += Math.max(0, b.getCollectionCount());
        }
        return new long[] {ms, n};
    }

    private static String name(StackTraceElement e) {
        String c = e.getClassName();
        return c.substring(c.lastIndexOf('.') + 1) + "." + e.getMethodName();
    }

    private void write() {
        synchronized (writing) {
            write0();
        }
    }

    private void write0() {
        StringBuilder b = new StringBuilder();
        synchronized (counts) {
            b.append("ms ").append(ms).append("\ntotal ").append(total).append('\n').append(counters());
            for (Map.Entry<String, Integer> e : counts.entrySet()) {
                b.append(e.getKey()).append('\t').append(e.getValue()).append('\n');
            }
        }
        long[] g = gc();
        b.append("# gc ").append(g[0] - gc0[0]).append(' ').append(g[1] - gc0[1]).append('\n');
        b.append("# jvm ").append(String.join(" ", ManagementFactory.getRuntimeMXBean().getInputArguments())).append('\n');
        try {
            Path tmp = out.resolveSibling(out.getFileName() + ".tmp");
            Files.write(tmp, b.toString().getBytes(StandardCharsets.UTF_8));
            Files.move(tmp, out, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
        } catch (Exception e) {
            // a report only: the request goes on
        }
    }
}
