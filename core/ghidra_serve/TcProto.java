// TcServe's JVM-wide store of Ghidra's own prototypes (config "serve_hold_proto", or DP_SERVE_PROTO=1 as the trial
// hook; set by core/ghidra_server.jvm_env). Nearest existing: TcHold.java - it holds TcPrepare's class, not the
// script instance's memo; TcServe.java is at the 400-line limit, so this lives apart.
//
// Why: TcBase.ghidraProto keeps each function's Ghidra prototype in the script instance's ghidraMemo (a decompile
// and TcStack.paramReads each), and TcServe makes a new TcPrepare per request, so every request decompiles its
// callees again. ghidraProto reads only the read-only program (no facts, no script argument), and the server's key
// (core/ghidra_server.key_of) restarts it when the scripts or the catalog change.
//
// Off: nothing here runs. On: before a request, the instance's ghidraMemo is filled with deep copies of the entries
// earlier requests of this JVM computed; after a request that ended ok, its new entries are kept (deep copies). Never
// kept: a prototype whose `unsupported` starts with "decompile failed" (the decompiler's 60 s limit depends on load).
// The store is dropped when TcPrepare's class loader changes (a reloaded bundle) and after a failed request.
// Built-in check: until VERIFY kept entries have been met again, a request is not filled; the script computes them
// itself and every field (deep, by reflection) is compared with the kept copy. A difference prints
// "TcServe: proto hold disabled <addr> <field>" and turns the store off for this JVM. A target whose scripts have no
// ghidraMemo (PowerPC) leaves the store off. Outputs: the same prototypes as a fresh request computes, in no stamp.
// Trial 2026-11-29, laptop2, PenPen, 155 functions, 8 slots, off then on: packets 468 of 468 and harness files 620 of
// 620 byte-equal (ghidra.c 156 of 156), steps and runs equal, no "disabled" line; script seconds 600.2 off, 606.6 on
// (no gain at about 19 requests per JVM), so config.json leaves it off.
import java.lang.reflect.Field;
import java.lang.reflect.Modifier;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

final class TcProto {
    static final boolean ON = "1".equals(System.getenv("DP_SERVE_PROTO"));
    static final int VERIFY = 8;  // kept entries compared with a fresh compute before the store fills a request
    private final Map<Object, Object> kept = new HashMap<>();
    private final Set<Object> given = new HashSet<>(), hit = new HashSet<>();
    private ClassLoader loader;
    private Map<Object, Object> live;
    private boolean pending, off;
    private int compared;
    private long filled, reused, made;

    /** Before TcPrepare runs: the instance's ghidraMemo, wrapped to count hits, filled from the store once verified. */
    @SuppressWarnings("unchecked")
    void fill(Object script) {
        live = null;
        if (!ON || off) return;
        ClassLoader cl = script.getClass().getClassLoader();
        if (cl != loader || pending) {  // a reloaded bundle, or the last request failed: start again
            kept.clear();
            compared = 0;
            loader = cl;
        }
        Field f = field(script.getClass(), "ghidraMemo");
        if (f == null) {
            off = true;
            return;
        }
        given.clear();
        hit.clear();
        try {
            Map<Object, Object> m = new HashMap<>() {
                @Override
                public Object get(Object k) {
                    if (given.contains(k)) hit.add(k);
                    return super.get(k);
                }
            };
            m.putAll((Map<Object, Object>) f.get(script));
            if (compared >= VERIFY) {
                for (Map.Entry<Object, Object> e : kept.entrySet()) m.put(e.getKey(), copy(e.getValue()));
                given.addAll(kept.keySet());
                filled += kept.size();
            }
            f.set(script, m);
            live = m;
            pending = true;
        } catch (ReflectiveOperationException | RuntimeException e) {
            disable("-", "fill " + e);
        }
    }

    /** After a request that ended ok: its new entries kept; before verification, each kept one compared. */
    void harvest() {
        if (live == null || off) return;
        pending = false;
        reused += hit.size();
        try {
            for (Map.Entry<Object, Object> e : live.entrySet()) {
                Object k = e.getKey(), v = e.getValue();
                if (given.contains(k)) continue;
                Object old = kept.get(k);
                if (old != null) {
                    String d = diff(old, v, "proto");
                    if (d != null) {
                        disable(String.valueOf(k), d);
                        return;
                    }
                    compared++;
                } else if (!(field(v, "unsupported") instanceof String u && u.startsWith("decompile failed"))) {
                    kept.put(k, copy(v));
                    made++;
                }
            }
        } catch (ReflectiveOperationException | RuntimeException e) {
            disable("-", "harvest " + e);
        }
        live = null;
    }

    String report() {
        return ON ? " (proto hold: " + (off ? "off, " : "") + "kept " + kept.size() + ", made " + made + ", filled "
            + filled + ", reused " + reused + ", compared " + compared + ")" : "";
    }

    private void disable(String addr, String why) {
        off = true;
        kept.clear();
        live = null;
        System.out.println("TcServe: proto hold disabled " + addr + " " + why.replace('\n', ' '));
        System.out.flush();
    }

    private static boolean script(Object o) {
        return o.getClass().getName().indexOf('.') < 0;  // the scripts are in the default package
    }

    /** A deep copy: lists and script objects copied, field by field; everything else (strings, boxes) shared. */
    static Object copy(Object o) throws ReflectiveOperationException {
        if (o == null) return null;
        if (o instanceof List<?> l) {
            List<Object> c = new ArrayList<>(l.size());
            for (Object x : l) c.add(copy(x));
            return c;
        }
        if (o instanceof Map || o instanceof Set) throw new IllegalStateException("unexpected " + o.getClass());
        if (!script(o)) return o;
        var ctor = o.getClass().getDeclaredConstructor();
        ctor.setAccessible(true);
        Object c = ctor.newInstance();
        for (Field f : fields(o.getClass())) f.set(c, copy(f.get(o)));
        return c;
    }

    /** null when a and b are equal field by field, else the path of the first difference. */
    static String diff(Object a, Object b, String at) throws ReflectiveOperationException {
        if (a == b) return null;
        if (a == null || b == null || a.getClass() != b.getClass()) return at;
        if (a instanceof List<?> x) {
            List<?> y = (List<?>) b;
            if (x.size() != y.size()) return at + ".size";
            for (int i = 0; i < x.size(); i++) {
                String d = diff(x.get(i), y.get(i), at + "[" + i + "]");
                if (d != null) return d;
            }
            return null;
        }
        if (!script(a)) return a.equals(b) ? null : at;
        for (Field f : fields(a.getClass())) {
            String d = diff(f.get(a), f.get(b), at + "." + f.getName());
            if (d != null) return d;
        }
        return null;
    }

    private static List<Field> fields(Class<?> c) {
        List<Field> out = new ArrayList<>();
        for (; c != null && c != Object.class; c = c.getSuperclass()) {
            for (Field f : c.getDeclaredFields()) {
                if (Modifier.isStatic(f.getModifiers()) || f.isSynthetic()) continue;
                f.setAccessible(true);
                out.add(f);
            }
        }
        return out;
    }

    private static Field field(Class<?> c, String n) {
        for (; c != null; c = c.getSuperclass()) {
            try {
                Field f = c.getDeclaredField(n);
                f.setAccessible(true);
                return f;
            } catch (NoSuchFieldException e) {
                // declared in a superclass
            }
        }
        return null;
    }

    private static Object field(Object o, String n) throws IllegalAccessException {
        Field f = o == null ? null : field(o.getClass(), n);
        return f == null ? null : f.get(o);
    }

    /** At the server's quit: dispose the decompiler TcDi kept open (DP_SERVE_DECOMP=1; a system property, as the
     * scripts' statics are reset per request). Returns "" or a note for the quit line. */
    static String dropDecompiler() {
        Object o = System.getProperties().remove("dp.tc.decompiler");
        if (!(o instanceof ghidra.app.decompiler.DecompInterface di)) return "";
        di.dispose();
        return ", decompiler kept open";
    }
}
