// TcServe's hold on TcPrepare's class (config "serve_hold_prepare", or DP_SERVE_HOLD=1 as the trial hook; set by
// core/ghidra_server.jvm_env). Nearest existing: TcServe.java - it is at the 400-line limit, so this lives apart.
//
// Why: TcServe asked Ghidra for TcPrepare twice per request (resetStatics: JavaScriptProvider.loadClass; runPrepare:
// runScript, which calls getScriptInstance, which calls loadClass again). Ghidra's loadClass looks the script up
// and has its OSGi source bundle check every script file's date, rebuilding the bundle on a change: 0.37 s a
// function on laptop2 (docs/PERFORMANCE_CHECKLIST_RAWC_LOG.md, "Ghidra-side battery, 2026-11-29"). That is Ghidra's
// own behaviour, not patched; this class avoids the call instead.
//
// Off: every call asks Ghidra, as before. On: Ghidra is asked once, when the server starts, and the class is held;
// each request's instance is what getScriptInstance makes (a new instance of the class, its source file set). A
// daemon thread looks at the scripts folder's *.java files (name, size, date) every WATCH_MS; on a change the next
// request prints "TcServe: scripts changed (<file>): reloading" and asks Ghidra again (which rebuilds the bundle),
// so no request starts on stale code more than WATCH_MS after an edit. The Python side also restarts a server whose
// scripts changed before every request (core/ghidra_server.key_of); this is the server's own guard.
// Outputs: the same class from the same bundle as Ghidra would return, so no harness byte changes and no stamp moves.
import generic.jar.ResourceFile;
import ghidra.app.script.GhidraScript;
import ghidra.app.script.GhidraScriptUtil;
import ghidra.app.script.JavaScriptProvider;
import java.io.File;
import java.io.PrintWriter;
import java.io.Writer;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

final class TcHold {
    static final boolean ON = "1".equals(System.getenv("DP_SERVE_HOLD"));
    static final long WATCH_MS = 2000;
    private ResourceFile src;
    private Class<?> prep;
    private volatile Map<String, String> seen;  // the folder as it was when prep was loaded
    private volatile String changed;  // the first file the watcher saw differ, or null
    private Thread watcher;

    /** TcPrepare's class: off, Ghidra's lookup on every call; on, held until the watcher sees a script change. */
    synchronized Class<?> prepare(PrintWriter writer) throws Exception {
        if (ON && prep != null && changed == null) return prep;
        if (ON && changed != null) {  // System.out: the server's stdout, which core/ghidra_server reads
            System.out.println("TcServe: scripts changed (" + changed + "): reloading");
            System.out.flush();
        }
        src = GhidraScriptUtil.findScriptByName("TcPrepare.java");
        if (src == null) throw new IllegalStateException("TcServe: TcPrepare.java is not on the script path");
        Map<String, String> before = ON ? scan(src.getParentFile().getFile(false)) : null;  // an edit during the load is a change
        prep = load(src, writer);
        if (ON) {
            seen = before;
            changed = null;
            if (watcher == null) startWatcher(src.getParentFile().getFile(false));
        }
        return prep;
    }

    /** Ghidra's loadClass, with what it writes kept: javac's errors (GhidraSourceBundle writes each diagnostic to the
     * writer, and again on a later start while the bundle is unchanged). A TcPrepare that did not compile ends in
     * Ghidra's bare ClassNotFoundException ("TcPrepare not found by ..."), and a served JVM then exits with only a
     * stack trace in its last lines (core/ghidra_server keeps 25): "StartError: ... exited:" with no reason. Thrown
     * instead: one line naming the first javac errors, with no stack (Ghidra's trace says nothing more), so it stays
     * in those last lines (tools/prepare_halt.reason picks it out). The writer gets every character as before, and a
     * class that loads is returned as before: no harness byte changes, and this folder is in no stamp. */
    private static Class<?> load(ResourceFile src, PrintWriter writer) throws Exception {
        StringBuilder seen = new StringBuilder();
        // A headless script's writer can be null (Ghidra 12.1.2): whatever Ghidra then wrote about a bundle that did
        // not build or activate ended this JVM with a NullPointerException and no reason (laptop2, 2026-12-05). The
        // server's stdout takes it instead: core/ghidra_server reads that, so the reason is in the start error.
        final PrintWriter out = writer != null ? writer : new PrintWriter(System.out, true);
        PrintWriter tee = new PrintWriter(new Writer() {
            @Override
            public void write(char[] b, int off, int len) {
                out.write(b, off, len);
                if (seen.length() < 65536) seen.append(b, off, len);
            }

            @Override
            public void flush() {
                out.flush();
            }

            @Override
            public void close() {
                out.flush();
            }
        });
        try {
            return ((JavaScriptProvider) GhidraScriptUtil.getProvider(src)).loadClass(src, tee);
        } catch (ClassNotFoundException e) {
            tee.flush();
            List<String> errs = new ArrayList<>();
            for (String ln : seen.toString().split("\\R")) {
                int at = ln.indexOf(": error: ");
                if (at <= 0 || errs.size() >= 3) continue;
                String one = new File(ln.substring(0, at)).getName() + ln.substring(at);
                errs.add(one.length() > 200 ? one.substring(0, 200) : one);
            }
            IllegalStateException x = new IllegalStateException(errs.isEmpty()
                ? "TcPrepare's class did not load (" + e.getMessage() + "); if it did not compile, run analyzeHeadless "
                    + "with -postScript TcPrepare.java to see the javac errors"
                : "TcPrepare did not compile: " + String.join(" | ", errs));
            x.setStackTrace(new StackTraceElement[0]);
            throw x;
        }
    }

    ResourceFile source() {
        return src;
    }

    /** A TcPrepare instance: off, Ghidra's getScriptInstance; on, what that does, from the held class. */
    synchronized GhidraScript instance(PrintWriter writer) throws Exception {
        if (!ON) {
            ResourceFile f = GhidraScriptUtil.findScriptByName("TcPrepare.java");
            return GhidraScriptUtil.getProvider(f).getScriptInstance(f, writer);
        }
        if (prep == null || changed != null) prepare(writer);
        GhidraScript s = (GhidraScript) prep.getDeclaredConstructor().newInstance();
        s.setSourceFile(src);
        return s;
    }

    private void startWatcher(File dir) {
        watcher = new Thread(() -> {
            while (true) {
                try {
                    Thread.sleep(WATCH_MS);
                } catch (InterruptedException e) {
                    return;
                }
                Map<String, String> now = scan(dir), was = seen;
                if (changed != null || was == null || now.equals(was)) continue;
                String first = null;
                for (String k : now.keySet()) if (!now.get(k).equals(was.get(k))) { first = k; break; }
                if (first == null) for (String k : was.keySet()) if (!now.containsKey(k)) { first = k; break; }
                changed = first != null ? first : "?";
            }
        }, "TcHold-watch");
        watcher.setDaemon(true);
        watcher.start();
    }

    private static Map<String, String> scan(File dir) {
        Map<String, String> m = new TreeMap<>();
        File[] fs = dir.listFiles();
        if (fs == null) return m;
        for (File f : fs) {
            if (f.getName().endsWith(".java")) m.put(f.getName(), f.length() + ":" + f.lastModified());
        }
        return m;
    }
}
