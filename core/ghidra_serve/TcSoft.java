// TcServe's request lines, and the soft time-out (core/ghidra_soft.py), on when the environment sets DP_SERVE_SOFT=1.
//
// Off: readLine() reads stdin on the caller's thread, as TcServe always did; begin() and end() do nothing; TcServe's
// monitor is Ghidra's own.
// On: a daemon thread reads stdin. "REQ ..." and "QUIT" lines go to TcServe's loop (readLine()); two are answered at
// once, while a request runs:
// - "CANCEL <id>": when request <id> is running, its TaskMonitor (this class's own, cancellable, which TcServe gives the
//   request) is cancelled and its thread interrupted ("TcSoft: cancelled <id>"); else "TcSoft: cancel <id> not running".
// - "PING": "TcSoft: pong <state>", after waiting up to 2 s for a running request to end. "idle clean" when no request
//   runs, the monitor is not cancelled, the request thread's interrupt is cleared and the JVM has no more child
//   processes (decompilers) than when the last request began; else the reasons. The Python side keeps the JVM only on
//   "idle clean".
// begin() and end() clear the cancel and the interrupt, so every request starts uncancelled.
//
// Not in the stamped scripts folder (core/oracle_stamp): no harness byte depends on it.
import ghidra.util.task.TaskMonitor;
import ghidra.util.task.TaskMonitorAdapter;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.LinkedBlockingQueue;

final class TcSoft {
    static final boolean ON = "1".equals(System.getenv("DP_SERVE_SOFT"));
    private static final String EOF = new String("EOF");  // its own instance: compared by identity
    private final BufferedReader in;
    private final LinkedBlockingQueue<String> lines = new LinkedBlockingQueue<>();
    final TaskMonitor monitor = new TaskMonitorAdapter(true);
    private Thread request;
    private String id;  // the running request's id, null between requests
    private long children;  // the JVM's child processes when the last request began

    TcSoft(InputStream stdin) {
        in = new BufferedReader(new InputStreamReader(stdin, StandardCharsets.UTF_8));
        if (!ON) return;
        Thread t = new Thread(this::pump, "TcSoft-stdin");
        t.setDaemon(true);
        t.start();
    }

    /** The next REQ or QUIT line (other lines too, as TcServe skips them); null at the end of stdin. */
    String readLine() throws IOException, InterruptedException {
        if (!ON) return in.readLine();
        String line = lines.take();
        return line == EOF ? null : line;
    }

    synchronized void begin(String rid) {
        if (!ON) return;
        Thread.interrupted();
        monitor.clearCanceled();
        request = Thread.currentThread();
        id = rid;
        children = childCount();
    }

    synchronized void end() {
        if (!ON) return;
        id = null;
        monitor.clearCanceled();
        Thread.interrupted();  // the request thread's own flag: end() runs on it
        notifyAll();
    }

    private void pump() {
        try {
            for (String line; (line = in.readLine()) != null; ) {
                if (line.startsWith("CANCEL ")) {
                    cancel(line.substring(7).trim());
                } else if (line.equals("PING")) {
                    System.out.println("TcSoft: pong " + state());
                    System.out.flush();
                } else {
                    lines.put(line);
                }
            }
        } catch (IOException | InterruptedException e) {
            // stdin closed: the server ends as at EOF
        }
        lines.offer(EOF);
    }

    private synchronized void cancel(String rid) {
        if (id == null || !id.equals(rid)) {
            System.out.println("TcSoft: cancel " + rid + " not running");
        } else {
            monitor.cancel();
            request.interrupt();
            System.out.println("TcSoft: cancelled " + rid);
        }
        System.out.flush();
    }

    private synchronized String state() {
        long until = System.currentTimeMillis() + 2000;
        while (id != null && System.currentTimeMillis() < until) {
            try {
                wait(100);
            } catch (InterruptedException e) {
                break;
            }
        }
        StringBuilder why = new StringBuilder();
        if (id != null) why.append(" running ").append(id);
        if (monitor.isCancelled()) why.append(" cancel set");
        if (request != null && request.isInterrupted()) why.append(" interrupt set");
        long now = childCount();
        if (now > children) why.append(" children ").append(children).append("->").append(now);
        return why.length() == 0 ? "idle clean" : "not clean:" + why;
    }

    private static long childCount() {
        return ProcessHandle.current().children().filter(ProcessHandle::isAlive).count();
    }
}
