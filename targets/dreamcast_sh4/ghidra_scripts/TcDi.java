// Ghidra's decompiler for TcPrepare: kept open across a slot server's requests when DP_SERVE_DECOMP=1, which
// core/ghidra_server sets only for a served JVM whose config has "serve_keep_decompiler" (target.json stamp_scopes
// "serve_keep_decompiler"). Off (the variable unset, or a fresh Ghidra per prepare): a new DecompInterface per
// prepare and dispose at its end, exactly as TcPrepare did.
//
// Why: each DecompInterface.openProgram starts a decompile process and registers the program and its language in it
// (MAGNUS, 2026-12-07: 419 processes for 543 functions, about 0.5 CPU-s each). Ghidra flushes the decompiler's cache
// after every decompileFunction (DecompInterface.flushCache) and restarts a dead process on the next call
// (verifyProcess), so a kept one decompiles each function from the same state a new one does.
//
// The kept one lives in the JVM's system properties, not a static field: TcServe puts the scripts' statics back
// before every request. A request that did not reach close() (it failed) leaves it marked busy; the next open()
// disposes it and opens a new one. TcServe's TcProto.dropDecompiler disposes it when the server quits.
import ghidra.app.decompiler.DecompInterface;
import ghidra.program.model.listing.Program;
import java.util.Properties;

final class TcDi {
    static final boolean ON = "1".equals(System.getenv("DP_SERVE_DECOMP"));
    static final String KEY = "dp.tc.decompiler", BUSY = "dp.tc.decompiler.busy";

    static DecompInterface open(Program p) {
        if (!ON) return fresh(p);
        Properties props = System.getProperties();
        synchronized (props) {
            Object o = props.get(KEY);
            if (o instanceof DecompInterface di && props.get(BUSY) == null && di.getProgram() == p) {
                props.put(BUSY, Boolean.TRUE);
                return di;
            }
            props.remove(KEY);
            if (o instanceof DecompInterface old) old.dispose();
            DecompInterface di = fresh(p);
            props.put(KEY, di);
            props.put(BUSY, Boolean.TRUE);
            return di;
        }
    }

    static void close(DecompInterface di) {
        Properties props = System.getProperties();
        synchronized (props) {
            if (ON && props.get(KEY) == di) {
                props.remove(BUSY);
                return;
            }
        }
        di.dispose();
    }

    private static DecompInterface fresh(Program p) {
        DecompInterface di = new DecompInterface();
        di.openProgram(p);
        return di;
    }
}
