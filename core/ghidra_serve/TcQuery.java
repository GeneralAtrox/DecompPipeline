// Compact, paged JSON read-only queries on TcServe's open Program (zword-mcp style, for all consoles).
//
// Invoked by TcServe on stdin lines: "QUERY <id>\t<op>\t<arg1>..."
// Supported ops:
//   info                                       program name, language, image base, function count
//   funcs [offset] [limit] [filter]            paged function list (hex addr, name, byte size)
//   callers <addr> [offset] [limit]            paged callers of function at addr
//   callees <addr> [offset] [limit]            paged callees of function at addr
//   xrefs <addr> [offset] [limit]              paged incoming references to addr
//   strings [offset] [limit] [filter]          paged defined strings in program
//   decompile <addr> [offset_line] [limit]     paged C pseudocode (reuses a kept DecompInterface)
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Data;
import ghidra.program.model.listing.DataIterator;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionIterator;
import ghidra.program.model.listing.FunctionManager;
import ghidra.program.model.listing.Program;
import ghidra.program.model.symbol.Reference;
import ghidra.program.model.symbol.ReferenceIterator;
import ghidra.util.task.TaskMonitor;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Properties;

final class TcQuery {
    private static final String DI_KEY = "dp.tc.query.decompiler";

    static String handle(Program p, TaskMonitor monitor, String[] args) {
        if (args.length == 0 || args[0].isEmpty()) return err("missing query op");
        String op = args[0].toLowerCase();
        switch (op) {
            case "info": return info(p);
            case "funcs": return funcs(p, intArg(args, 1, 0), clamp(intArg(args, 2, 50)), strArg(args, 3));
            case "callers": return relFuncs(p, monitor, strArg(args, 1), true, intArg(args, 2, 0), clamp(intArg(args, 3, 50)));
            case "callees": return relFuncs(p, monitor, strArg(args, 1), false, intArg(args, 2, 0), clamp(intArg(args, 3, 50)));
            case "xrefs": return xrefs(p, strArg(args, 1), intArg(args, 2, 0), clamp(intArg(args, 3, 50)));
            case "strings": return strings(p, intArg(args, 1, 0), clamp(intArg(args, 2, 50)), strArg(args, 3));
            case "decompile": return decompile(p, monitor, strArg(args, 1), intArg(args, 2, 0), clamp(intArg(args, 3, 120)));
            default: return err("unknown op: " + op);
        }
    }

    static String drop() {
        Properties props = System.getProperties();
        synchronized (props) {
            Object o = props.remove(DI_KEY);
            if (o instanceof DecompInterface di) {
                di.dispose();
                return ", query decompiler closed";
            }
        }
        return "";
    }

    private static DecompInterface decompiler(Program p) {
        Properties props = System.getProperties();
        synchronized (props) {
            Object o = props.get(DI_KEY);
            if (o instanceof DecompInterface di && di.getProgram() == p) return di;
            if (o instanceof DecompInterface old) old.dispose();
            DecompInterface di = new DecompInterface();
            di.openProgram(p);
            props.put(DI_KEY, di);
            return di;
        }
    }

    private static String info(Program p) {
        FunctionManager fm = p.getFunctionManager();
        return "{\"program\":" + q(p.getName())
            + ",\"language\":" + q(p.getLanguageID().getIdAsString())
            + ",\"image_base\":" + q(p.getImageBase().toString())
            + ",\"functions\":" + fm.getFunctionCount() + "}";
    }

    private static String funcs(Program p, int off, int lim, String filter) {
        String flt = filter.toLowerCase();
        List<Function> all = new ArrayList<>();
        FunctionIterator it = p.getFunctionManager().getFunctions(true);
        while (it.hasNext()) {
            Function f = it.next();
            if (!flt.isEmpty() && !f.getName().toLowerCase().contains(flt)
                && !f.getEntryPoint().toString().toLowerCase().contains(flt)) continue;
            all.add(f);
        }
        int end = Math.min(all.size(), off + lim);
        StringBuilder items = new StringBuilder("[");
        for (int i = off; i < end; i++) {
            if (i > off) items.append(',');
            Function f = all.get(i);
            items.append("{\"addr\":").append(q(f.getEntryPoint().toString()))
                .append(",\"name\":").append(q(f.getName()))
                .append(",\"bytes\":").append(f.getBody().getNumAddresses()).append('}');
        }
        items.append(']');
        return "{\"total\":" + all.size() + ",\"offset\":" + off + ",\"limit\":" + lim + ",\"items\":" + items + "}";
    }

    private static String relFuncs(Program p, TaskMonitor mon, String hex, boolean callers, int off, int lim) {
        Address a = parseAddr(p, hex);
        if (a == null) return err("bad address: " + hex);
        Function fn = p.getFunctionManager().getFunctionContaining(a);
        if (fn == null) return err("no function at " + hex);
        List<Function> list = new ArrayList<>(callers ? fn.getCallingFunctions(mon) : fn.getCalledFunctions(mon));
        list.sort(Comparator.comparing(f -> f.getEntryPoint().getOffset()));
        int end = Math.min(list.size(), off + lim);
        StringBuilder items = new StringBuilder("[");
        for (int i = off; i < end; i++) {
            if (i > off) items.append(',');
            Function f = list.get(i);
            items.append("{\"addr\":").append(q(f.getEntryPoint().toString()))
                .append(",\"name\":").append(q(f.getName())).append('}');
        }
        items.append(']');
        return "{\"addr\":" + q(fn.getEntryPoint().toString()) + ",\"name\":" + q(fn.getName())
            + ",\"total\":" + list.size() + ",\"offset\":" + off + ",\"limit\":" + lim + ",\"items\":" + items + "}";
    }

    private static String xrefs(Program p, String hex, int off, int lim) {
        Address a = parseAddr(p, hex);
        if (a == null) return err("bad address: " + hex);
        List<Reference> refs = new ArrayList<>();
        ReferenceIterator it = p.getReferenceManager().getReferencesTo(a);
        while (it.hasNext()) refs.add(it.next());
        int end = Math.min(refs.size(), off + lim);
        FunctionManager fm = p.getFunctionManager();
        StringBuilder items = new StringBuilder("[");
        for (int i = off; i < end; i++) {
            if (i > off) items.append(',');
            Reference r = refs.get(i);
            Function f = fm.getFunctionContaining(r.getFromAddress());
            items.append("{\"from\":").append(q(r.getFromAddress().toString()))
                .append(",\"type\":").append(q(r.getReferenceType().getName()))
                .append(",\"fn\":").append(f == null ? "null" : q(f.getEntryPoint().toString())).append('}');
        }
        items.append(']');
        return "{\"addr\":" + q(a.toString()) + ",\"total\":" + refs.size()
            + ",\"offset\":" + off + ",\"limit\":" + lim + ",\"items\":" + items + "}";
    }

    private static String strings(Program p, int off, int lim, String filter) {
        String flt = filter.toLowerCase();
        List<String[]> found = new ArrayList<>();
        DataIterator it = p.getListing().getDefinedData(true);
        while (it.hasNext()) {
            Data d = it.next();
            if (!d.hasStringValue()) continue;
            Object v = d.getValue();
            if (v == null) continue;
            String s = v.toString();
            if (!flt.isEmpty() && !s.toLowerCase().contains(flt)) continue;
            found.add(new String[] {d.getAddress().toString(), s.length() > 200 ? s.substring(0, 200) : s});
        }
        int end = Math.min(found.size(), off + lim);
        StringBuilder items = new StringBuilder("[");
        for (int i = off; i < end; i++) {
            if (i > off) items.append(',');
            items.append("{\"addr\":").append(q(found.get(i)[0]))
                .append(",\"value\":").append(q(found.get(i)[1])).append('}');
        }
        items.append(']');
        return "{\"total\":" + found.size() + ",\"offset\":" + off + ",\"limit\":" + lim + ",\"items\":" + items + "}";
    }

    private static String decompile(Program p, TaskMonitor mon, String hex, int off, int lim) {
        Address a = parseAddr(p, hex);
        if (a == null) return err("bad address: " + hex);
        Function fn = p.getFunctionManager().getFunctionContaining(a);
        if (fn == null) return err("no function at " + hex);
        DecompileResults res = decompiler(p).decompileFunction(fn, 60, mon);
        if (!res.decompileCompleted()) return err("decompile failed: " + String.valueOf(res.getErrorMessage()).trim());
        String[] lines = res.getDecompiledFunction().getC().split("\r?\n", -1);
        int end = Math.min(lines.length, off + lim);
        StringBuilder sb = new StringBuilder();
        for (int i = off; i < end; i++) {
            if (i > off) sb.append('\n');
            sb.append(lines[i]);
        }
        return "{\"addr\":" + q(fn.getEntryPoint().toString()) + ",\"name\":" + q(fn.getName())
            + ",\"total_lines\":" + lines.length + ",\"offset\":" + off + ",\"limit\":" + lim
            + ",\"c\":" + q(sb.toString()) + "}";
    }

    private static Address parseAddr(Program p, String hex) {
        if (hex == null || hex.isEmpty()) return null;
        String clean = hex.startsWith("0x") || hex.startsWith("0X") ? hex.substring(2) : hex;
        try {
            return p.getAddressFactory().getDefaultAddressSpace().getAddress(Long.parseUnsignedLong(clean, 16));
        } catch (Exception e) {
            return null;
        }
    }

    private static int intArg(String[] a, int i, int d) {
        if (i >= a.length || a[i].isEmpty()) return d;
        try { return Math.max(0, Integer.parseInt(a[i])); } catch (NumberFormatException e) { return d; }
    }

    private static int clamp(int n) { return Math.max(1, Math.min(n, 500)); }
    private static String strArg(String[] a, int i) { return i < a.length && a[i] != null ? a[i] : ""; }
    private static String err(String msg) { return "{\"error\":" + q(msg) + "}"; }

    private static String q(String s) {
        if (s == null) return "null";
        StringBuilder b = new StringBuilder(s.length() + 2).append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '"') b.append("\\\"");
            else if (c == '\\') b.append("\\\\");
            else if (c == '\n') b.append("\\n");
            else if (c == '\r') b.append("\\r");
            else if (c == '\t') b.append("\\t");
            else if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
            else b.append(c);
        }
        return b.append('"').toString();
    }
}
