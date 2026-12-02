// Ghidra's emulator decodes the current instruction again on every step (Emulate.emitPcode >
// Disassembler.pseudoDisassembleBlock > DisassemblerContextImpl.flowStart). Twice in each decode it asks over what
// stretch the context register keeps its value (setNextContextChangePoint): the emulator's disassembler has no
// Program, so the answer comes from its private temporaryContextMap, which stays empty on a language without a
// context register (SH-1/2/4). An empty map answers [space min, space max], so "max + 1" throws an
// AddressOverflowException, which Ghidra catches as "no later change point": 20 to 35% of the oracle's time went to
// building its stack trace. With DP_GHIDRA_CTX_CAP=1, on() puts one inert entry at the very top address of the code
// space into that map, once per emulator, before its first step: the range holding any code address then ends one
// below the top, "+1" no longer overflows, and the change point is that top address, which no instruction reaches.
// The map is read only for an address it holds (getRegisterValue, getNonDefaultValue, getDisassemblyContext), and it
// holds none an instruction can sit at, so every decode is as before. Off (the default): nothing here runs.
// Any reflection failure turns it off for the JVM with one line; it never fails a prepare. Counts go to the Ghidra
// log (Msg.info) only, never into a harness file. Not a script itself; TcStrict.of (SH-4) and TcEmu (SH-2) call it.
// Nearest existing: core/ghidra_server.jvm_env FAST_THROW (perf-ctx-range) - shortens each trace, still throws.
import ghidra.app.emulator.DefaultEmulator;
import ghidra.app.emulator.EmulatorHelper;
import ghidra.pcode.emulate.Emulate;
import ghidra.program.database.register.AddressRangeObjectMap;
import ghidra.program.disassemble.Disassembler;
import ghidra.program.model.address.Address;
import ghidra.program.model.lang.Register;
import ghidra.program.model.lang.RegisterValue;
import ghidra.program.model.listing.ProgramContext;
import ghidra.util.Msg;
import java.lang.reflect.Field;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

public class TcCtxCap {
    static final boolean ON = "1".equals(System.getenv("DP_GHIDRA_CTX_CAP"));
    // All final, so TcServe keeps them across requests (it resets only non-final statics): JVM-wide state.
    private static final String[] NAMES = {"DefaultEmulator.emulator", "Emulate.pseudoDisassembler",
        "Disassembler.disassemblerProgramContext", "DisassemblerProgramContext.temporaryContextMap"};
    private static final Field[] PATH = new Field[4];
    private static final AtomicBoolean DEAD = new AtomicBoolean(!ON);
    private static final AtomicLong INSTALLED = new AtomicLong(), LOST = new AtomicLong();
    private static final AtomicReference<String> FN = new AtomicReference<>("");

    static {
        int i = 0;
        try {
            if (ON) {
                PATH[0] = field(DefaultEmulator.class, "emulator");
                PATH[++i] = field(Emulate.class, "pseudoDisassembler");
                PATH[++i] = field(Disassembler.class, "disassemblerProgramContext");
                PATH[++i] = field(Class.forName(Disassembler.class.getName() + "$DisassemblerProgramContext"),
                    "temporaryContextMap");
                Runtime.getRuntime().addShutdownHook(new Thread(TcCtxCap::report));
            }
        } catch (Throwable e) {
            off(e, NAMES[i]);
        }
    }

    private static Field field(Class<?> c, String name) throws ReflectiveOperationException {
        Field f = c.getDeclaredField(name);
        f.setAccessible(true);
        return f;
    }

    // The emulator, with the entry installed when the switch is on; at: a code address of the function (its entry),
    // or null for the program's lowest address. Counts per function (by at) and per JVM.
    @SuppressWarnings("unchecked")
    static EmulatorHelper on(EmulatorHelper emu, Address at) {
        if (DEAD.get()) return emu;
        int i = 0;
        try {
            Object em = emu.getEmulator();
            if (em.getClass() != DefaultEmulator.class) throw new IllegalStateException(em.getClass().getName());
            Object e = PATH[0].get(em);
            Object d = PATH[++i].get(e);
            Object ctx = PATH[++i].get(d);
            AddressRangeObjectMap<RegisterValue> map = (AddressRangeObjectMap<RegisterValue>) PATH[++i].get(ctx);
            Address code = at != null ? at : emu.getProgram().getMinAddress();
            Address top = code.getAddressSpace().getMaxAddress();
            Register reg = emu.getProgram().getLanguage().getContextBaseRegister();  // NO_CONTEXT on the SH
            map.setObject(top, top, new RegisterValue(reg));  // as DisassemblerContextImpl makes for no context
            boolean held = ((ProgramContext) ctx).getRegisterValueRangeContaining(reg, code).getMaxAddress()
                .compareTo(top) < 0;
            count(code.toString(), held);
        } catch (Throwable x) {
            off(x, NAMES[i]);
        }
        return emu;
    }

    private static void count(String fn, boolean held) {
        String prev = FN.getAndSet(fn);
        if (!fn.equals(prev)) {
            if (!prev.isEmpty()) report(prev);
            INSTALLED.set(0);
            LOST.set(0);
        }
        INSTALLED.incrementAndGet();
        if (!held) {
            LOST.incrementAndGet();
            Msg.info(TcCtxCap.class, "TcCtxCap: lost at " + fn + " (range still reaches the top)");
        }
    }

    private static void report() {
        report(FN.get());
    }

    private static void report(String fn) {
        if (!fn.isEmpty()) Msg.info(TcCtxCap.class, "TcCtxCap: " + fn + " installed " + INSTALLED.get() + " lost " + LOST.get());
    }

    private static void off(Throwable e, String where) {
        if (!DEAD.getAndSet(true)) {
            Msg.info(TcCtxCap.class, "TcCtxCap: not installed (" + where + ") " + e);
        }
    }
}
