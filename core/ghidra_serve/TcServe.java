// One Ghidra per slot (core/ghidra_server.py): keeps the program open and runs TcPrepare once per request.
//
// Not in the stamped scripts folder (core/oracle_stamp hashes every *.java there): the server adds this folder to
// -scriptPath after the stamped one, so TcPrepare.java and its classes come from the stamped folder as before.
//
// Requests come on stdin, one per line: "REQ <id>\t<arg0>\t<arg1>..." (TcPrepare's script args, tab-separated), or
// "QUIT". Each request prints "TcServe: begin <id>", TcPrepare's own output, then
// "TcServe: done <id> ok <heap MB>" or "TcServe: done <id> error <message>". The Python side times each request
// out (it kills the server, or cancels the request: TcSoft.java) and restarts a server after an error, every N requests.
// Every 50 requests the heap is measured after a full collection ("TcServe: heap <n> <MB>").
//
// Each request starts as a fresh Ghidra's one TcPrepare would:
// - a wall-clock oracle deadline (GameCube's TcVectors; Dreamcast's budgets are work, not time: TcBudget) is the
//   JVM's start plus the facts' oracle_deadline_s. A
//   fresh Ghidra spends its startup and the program's open out of that budget, then runs one TcPrepare. A server's
//   JVM is as old as the server, so each request gets a copy of the facts (its last argument) with
//   oracle_deadline_s moved on by the time since this server was ready. The stamp (core/oracle_stamp) hashes the
//   original facts file, so it is unchanged;
// - the scripts' static fields (e.g. TcBase.sqWindow, set by TcFold for a TcSq function) live in the stamped
//   folder's OSGi bundle, which stays loaded between requests. Their values from class initialisation are kept
//   before the first request and put back before every request (again when the bundle is reloaded). A static
//   whose initial value is mutable (a collection that would be filled in place) cannot be put back that way: the
//   server then refuses to start ("TcServe: mutable static ...") rather than serve stale state.
//
// Stack sampling (tools/bench_rawc.py), off unless the environment sets TCSERVE_SAMPLE_MS (> 0) and TCSERVE_SAMPLE_DIR:
// a daemon thread reads the request thread's stack every that many ms and counts each sample under a key
// "outer|own|inner|top|call|@mark": outer the method TcPrepare.run was in at that moment, own the innermost script
// (default-package) frame, inner the outermost frame whose "class.method" matches TCSERVE_SAMPLE_INNER (a regex; "-"
// when none), top the innermost frame of all, call the frame own called; a sample in Throwable.fillInStackTrace or
// Throwable.<init> adds "|thrown" (after the mark): the 14 frames with line numbers ("<" between them) above the exception's own
// constructors (Throwable, Exception, UsrException, AddressOverflowException) and addNoWrap, the first one its class. The counts go to <dir>/<function>.txt,
// rewritten every 5 s and at the request's end (a request killed at its limit keeps its last counts), with lines
// "# name values" of the oracle's counters as last read (Sampler.counters). For those the sampler runs TcPrepare
// itself (runPrepare) to hold its instance; it only reads, so no harness byte depends on it, and this file is not in
// the stamped folder. mark: the first frame from the innermost outward that MARKS names, by its phase (decode,
// generation, tracker, execution, breakpoints, access: EmulatorHelper's register and memory reads and writes), "-"
// when none. The file's footer adds "# gc <ms> <collections>" (this request's, all collectors) and "# jvm <the JVM's
// input arguments>".
//@category DecompPipeline
import generic.jar.ResourceFile;
import ghidra.app.script.GhidraScript;
import ghidra.app.script.ScriptControls;
import java.lang.management.GarbageCollectorMXBean;
import java.lang.management.ManagementFactory;
import java.lang.reflect.Field;
import java.lang.reflect.Modifier;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class TcServe extends GhidraScript {
    private static final Pattern TOP = Pattern.compile(
        "(?m)^(?:public |final |abstract )*(?:class|interface|enum|record) (\\w+)");
    private ClassLoader loader;  // the stamped scripts' bundle, as TcPrepare is loaded from it
    private final TcHold hold = new TcHold();  // TcPrepare's class, held when DP_SERVE_HOLD=1 (TcHold.java)
    private final TcProto proto = new TcProto();  // Ghidra's prototypes kept JVM-wide when DP_SERVE_PROTO=1
    private final Map<Field, Object> initial = new LinkedHashMap<>();

    @Override
    public void run() throws Exception {
        TcSoft in = new TcSoft(System.in);  // stdin; with DP_SERVE_SOFT=1 also CANCEL and PING (TcSoft.java)
        Runtime rt = Runtime.getRuntime();
        resetStatics();  // refuses to start on a static it cannot put back
        if (TcSoft.ON) monitor = in.monitor;  // TcSoft's own monitor, which CANCEL cancels
        println("TcServe: ready (" + initial.size() + " static fields kept)");
        long ready = System.currentTimeMillis();
        int n = 0;
        for (String line; (line = in.readLine()) != null; ) {
            if (line.equals("QUIT")) break;
            if (line.startsWith("QUERY ")) {
                String[] p = line.substring(6).split("\t", -1);
                String id = p[0];
                String[] qargs = Arrays.copyOfRange(p, 1, p.length);
                println("TcServe: begin " + id);
                try {
                    println("TcQuery: " + id + " " + TcQuery.handle(currentProgram, monitor, qargs));
                    println("TcServe: done " + id + " ok " + ((rt.totalMemory() - rt.freeMemory()) >> 20));
                } catch (Throwable e) {
                    println("TcServe: done " + id + " error " + String.valueOf(e).replace('\n', ' ').replace('\r', ' '));
                }
                continue;
            }
            if (!line.startsWith("REQ ")) continue;
            String[] p = line.substring(4).split("\t", -1);
            String id = p[0];
            String[] args = Arrays.copyOfRange(p, 1, p.length);
            println("TcServe: begin " + id);
            Path facts = null;
            Sampler smp = Sampler.start(Thread.currentThread(), args.length > 0 ? args[0] : id);
            try {
                in.begin(id);
                resetStatics();
                facts = shiftedFacts(args, (System.currentTimeMillis() - ready) / 1000);
                runPrepare(args, smp);
                long mb = (rt.totalMemory() - rt.freeMemory()) >> 20;
                Sampler.end(smp);
                println("TcServe: done " + id + " ok " + mb);
            } catch (Throwable e) {
                Sampler.end(smp);
                String msg = String.valueOf(e).replace('\n', ' ').replace('\r', ' ');
                println("TcServe: done " + id + " error " + msg);
            } finally {
                if (facts != null) Files.deleteIfExists(facts);
                in.end();
            }
            if (++n % 50 == 0) {
                System.gc();
                println("TcServe: heap " + n + " " + ((rt.totalMemory() - rt.freeMemory()) >> 20));
            }
        }
        println("TcServe: quit after " + n + proto.report() + TcQuery.drop());
    }

    /** TcPrepare with args. Without the sampler, the hold or TcProto: runScript. Else what runScript(name, args) does in
     * Ghidra 12 (an instance, the args, the properties paths, state, writers), the instance from TcHold (Sampler.counters). */
    private void runPrepare(String[] args, Sampler smp) throws Exception {
        if (smp == null && !TcHold.ON && !TcProto.ON) {
            runScript("TcPrepare.java", args);
            return;
        }
        GhidraScript s = hold.instance(writer);
        s.setScriptArgs(args);
        if (!potentialPropertiesFileLocs.isEmpty()) s.setPotentialPropertiesFileLocations(potentialPropertiesFileLocs);
        updateStateFromVariables();
        if (smp != null) smp.script = s;
        proto.fill(s);  // TcProto.java: no-op when off
        s.execute(state, new ScriptControls(writer, errorWriter, monitor));
        proto.harvest();  // only after a request that ended ok
        loadVariablesFromState();
    }

    /** Put the scripts' static fields back to their values from class initialisation (kept on the first call and
     * whenever the bundle was reloaded, before any request ran in it). */
    private void resetStatics() throws Exception {
        Class<?> prep = hold.prepare(writer);
        ResourceFile src = hold.source();
        ClassLoader cl = prep.getClassLoader();
        if (cl == loader) {
            for (Map.Entry<Field, Object> e : initial.entrySet()) e.getKey().set(null, e.getValue());
            return;
        }
        loader = cl;
        initial.clear();
        for (ResourceFile f : src.getParentFile().listFiles()) {
            if (!f.getName().endsWith(".java")) continue;
            Matcher m = TOP.matcher(new String(Files.readAllBytes(f.getFile(false).toPath()), StandardCharsets.UTF_8));
            while (m.find()) {
                try {
                    keep(Class.forName(m.group(1), true, cl));
                } catch (ClassNotFoundException e) {
                    // a declaration the regex misread (inside a comment or a string): no class by that name
                }
            }
        }
    }

    private void keep(Class<?> c) throws Exception {
        for (Field f : c.getDeclaredFields()) {
            int mod = f.getModifiers();
            if (!Modifier.isStatic(mod) || Modifier.isFinal(mod) || f.isSynthetic()) continue;
            f.setAccessible(true);
            Object v = f.get(null);
            if (!immutable(v)) {
                throw new IllegalStateException("TcServe: mutable static " + c.getName() + "." + f.getName()
                    + " (" + v.getClass().getName() + "): a server cannot reset it; make it final or immutable");
            }
            initial.put(f, v);
        }
        for (Class<?> inner : c.getDeclaredClasses()) keep(inner);
    }

    private static boolean immutable(Object v) {
        if (v == null || v instanceof Enum || v instanceof Class) return true;
        String name = v.getClass().getName();
        if (v instanceof CharSequence && !(v instanceof String)) return false;  // StringBuilder, StringBuffer
        return name.startsWith("java.lang.") || name.startsWith("java.util.ImmutableCollections");
    }

    /** The stack sampler (see the file's head). Never throws into the request: a failure only ends the sampling. */
    static final class Sampler extends Thread {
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

        private Sampler(Thread target, long ms, Pattern inner, Path out) {
            super("TcServe-sampler");
            setDaemon(true);
            this.target = target;
            this.ms = ms;
            this.inner = inner;
            this.out = out;
        }

        static Sampler start(Thread target, String fn) {
            try {
                String ms = System.getenv("TCSERVE_SAMPLE_MS"), dir = System.getenv("TCSERVE_SAMPLE_DIR");
                if (ms == null || dir == null || Long.parseLong(ms.trim()) <= 0) return null;
                String re = System.getenv("TCSERVE_SAMPLE_INNER");
                Sampler s = new Sampler(target, Long.parseLong(ms.trim()), re == null || re.isEmpty() ? null
                    : Pattern.compile(re), Paths.get(dir, fn.replaceAll("[^0-9A-Za-z_]", "_") + ".txt"));
                s.start();
                return s;
            } catch (RuntimeException e) {
                return null;
            }
        }

        static void end(Sampler s) {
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

    /** TcPrepare's facts file argument (core/ghidra.py tc_args; tests/test_ghidra_server checks the place). Not the
     * last: spin and hw_ops follow it, so a "last" read shifted no deadline (waste audit 2, B). */
    static final int FACTS_ARG = 9;

    /** The facts file (args[FACTS_ARG]) copied with oracle_deadline_s plus waitedS; args then name the copy (null:
     * none, no facts file or no deadline in it). */
    private static Path shiftedFacts(String[] args, long waitedS) throws Exception {
        int i = FACTS_ARG;
        if (args.length <= i || args[i].equals("-")) return null;
        List<String> out = new ArrayList<>();
        boolean shifted = false;
        for (String line : Files.readAllLines(Paths.get(args[i]), StandardCharsets.UTF_8)) {
            String[] t = line.trim().split("\\s+", 2);
            if (t[0].equals("oracle_deadline_s") && t.length > 1 && Long.parseLong(t[1].trim()) > 0) {
                line = "oracle_deadline_s " + (Long.parseLong(t[1].trim()) + waitedS);
                shifted = true;
            }
            out.add(line);
        }
        if (!shifted) return null;
        Path copy = Files.createTempFile("tcserve_facts", ".txt");
        Files.write(copy, out, StandardCharsets.UTF_8);
        args[i] = copy.toString();
        return copy;
    }
}
