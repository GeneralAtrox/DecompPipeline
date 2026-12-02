// Small per-step costs of the oracle, kept (SH-4), behind TcMemo's small switch: DP_ORACLE_SMALL_MEMO=1 (config
// oracle_small_memo sets it, core/ghidra_server.jvm_env); TcMemo.smallOn(). Off (the default) every caller runs its
// old code. What is kept here:
//   read: a register name resolved once per program to its Register, read with EmulatorHelper.readRegister(Register).
//     EmulatorHelper.readRegister(String) is program.getRegister(name) and then readRegister(Register) (inferred from
//     Ghidra's source; an unknown name throws there, and still does: it is never kept). The same reads, in the same
//     order; the guard compares program.getRegister(name) again on the first hit, with no emulator access.
//   text: TcSaves' and TcTail's instruction text with the "^_" pattern compiled once (String.replaceFirst compiles
//     it on every call; the same Pattern, the same result).
//   TcFpu: at()'s list per step offset in a long-keyed table instead of a HashMap by boxed Long, and what before()
//     and after() derive from that list alone (whether a step is modal, whether it has fmac/fipr/ftrv, the result
//     registers by FPSCR.PR), each made by the caller's old expression the first time and checked on its first hit.
// The guard is TcMemo's: a difference turns the small switch off for the JVM with one "TcMemo: small disabled" line
// and the fresh answer is used. Not a script itself; TcPair, TcFpu, TcTrack, TcLoads, TcSaves and TcTail call it.
// Nearest existing: TcMemo - it holds the switches, the guard and the step memo; these tables would take it, and
// TcFpu (398 lines), past 400 lines.
import ghidra.app.emulator.EmulatorHelper;
import ghidra.program.model.address.Address;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.Program;
import java.math.BigInteger;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.BiPredicate;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;
import java.util.regex.Pattern;

public final class TcKeep {
    static final Pattern LEAD = Pattern.compile("^_");  // TcSaves.text, TcTail: replaceFirst("^_", "")

    // Non-final, null at first: TcServe puts them back to null before every request.
    private static Program regProg;
    private static Map<String, TcMemo.Entry<Register>> regs;
    private static Object fpuOwner;           // the TcFpu whose lists fpuKept holds
    private static TcMemo.Table<Fpu> fpuKept;  // by step offset

    private TcKeep() {
    }

    // emu.readRegister(name), with name resolved once per program.
    static BigInteger read(EmulatorHelper emu, String name) {
        Program p = emu.getProgram();
        if (p != regProg || regs == null) {
            regProg = p;
            regs = new HashMap<>();
        }
        TcMemo.Entry<Register> e = regs.get(name);
        if (e == null) {
            Register r = p.getRegister(name);
            if (r == null) return emu.readRegister(name);  // throws, as before; never kept
            TcMemo.miss(TcMemo.REGS);
            regs.put(name, new TcMemo.Entry<>(r));
            return emu.readRegister(r);
        }
        TcMemo.hit(TcMemo.REGS);
        if (!e.checked) {
            e.checked = true;
            if (!TcMemo.same(TcMemo.REGS, name, p.getRegister(name) == e.value)) return emu.readRegister(name);
        }
        return emu.readRegister(e.value);
    }

    // in.toString().toLowerCase().replaceFirst("^_", ""), the pattern compiled once.
    static String text(Instruction in) {
        return LEAD.matcher(in.toString().toLowerCase()).replaceFirst("");
    }

    // One step's TcFpu.at list and what is derived from it alone (null: not made yet).
    static final class Fpu {
        final List<TcFpu.Op> list;
        TcMemo.Entry<Boolean> modal, once;
        TcMemo.Entry<Set<String>> dst0, dst1;  // after()'s result registers with FPSCR.PR 0 and 1

        Fpu(List<TcFpu.Op> list) {
            this.list = list;
        }
    }

    // TcFpu.at's kept list at pca for owner, or null (TcFpu.at then makes it and calls fpuPut).
    static List<TcFpu.Op> fpuGet(Object owner, Address pca) {
        if (owner != fpuOwner || fpuKept == null) {
            fpuOwner = owner;
            fpuKept = new TcMemo.Table<>();
        }
        Fpu k = fpuKept.get(pca.getOffset());
        return k == null ? null : k.list;
    }

    static void fpuPut(Object owner, Address pca, List<TcFpu.Op> list) {
        if (owner != fpuOwner || fpuKept == null) {
            fpuOwner = owner;
            fpuKept = new TcMemo.Table<>();
        }
        if (fpuKept.get(pca.getOffset()) == null) fpuKept.put(pca.getOffset(), new Fpu(list));
    }

    // The entry of list (the very list fpuGet gave for pca), or null: then the caller's old code runs.
    private static Fpu fpu(Object owner, Address pca, List<TcFpu.Op> list) {
        if (!TcMemo.smallOn() || owner != fpuOwner || fpuKept == null) return null;
        Fpu k = fpuKept.get(pca.getOffset());
        return k != null && k.list == list ? k : null;
    }

    // TcFpu.before's flags: modal (once false) or "has fmac, fipr or ftrv" (once true); old is the old expression.
    static boolean flag(Object owner, Address pca, List<TcFpu.Op> list, boolean once, BooleanSupplier old) {
        Fpu k = fpu(owner, pca, list);
        if (k == null) return old.getAsBoolean();
        TcMemo.Entry<Boolean> e = once ? k.once : k.modal;
        if (e == null) {
            TcMemo.miss(TcMemo.FPU);
            e = new TcMemo.Entry<>(old.getAsBoolean());
            if (once) k.once = e;
            else k.modal = e;
            return e.value;
        }
        return hit(e, pca, old::getAsBoolean, Boolean::equals);
    }

    // TcFpu.after's result registers (read only there: contains and iteration); old makes them as before.
    static Set<String> dst(Object owner, Address pca, List<TcFpu.Op> list, boolean pr, Supplier<Set<String>> old) {
        Fpu k = fpu(owner, pca, list);
        if (k == null) return old.get();
        TcMemo.Entry<Set<String>> e = pr ? k.dst1 : k.dst0;
        if (e == null) {
            TcMemo.miss(TcMemo.FPU);
            e = new TcMemo.Entry<>(Collections.unmodifiableSet(old.get()));
            if (pr) k.dst1 = e;
            else k.dst0 = e;
            return e.value;
        }
        return hit(e, pca, old, (a, b) -> new ArrayList<>(a).equals(new ArrayList<>(b)));  // the same, in order
    }

    // A kept answer's hit: on the first one, the old code too, compared (TcMemo.same).
    private static <T> T hit(TcMemo.Entry<T> e, Object at, Supplier<T> old, BiPredicate<T, T> same) {
        TcMemo.hit(TcMemo.FPU);
        if (e.checked) return e.value;
        e.checked = true;
        T fresh = old.get();
        return TcMemo.same(TcMemo.FPU, at, same.test(fresh, e.value)) ? e.value : fresh;
    }
}
