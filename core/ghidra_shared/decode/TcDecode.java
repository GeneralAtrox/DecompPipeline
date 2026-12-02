// Ghidra's emulator decodes the instruction at the pc again on every step (Emulate.emitPcode: a new pseudo
// disassembly of the bytes, then its p-code generated again), in every run, though the bytes at a code address
// rarely change: on the oracle's heavy functions decode and p-code generation were about 70% of the emulation samples
// (Toy Commander 8c09d738: 3,601 runs of about 12,700 steps each, the same few hundred instructions decoded 45.6
// million times; its align pass alone 64 s). With DP_ORACLE_DECODE_MEMO=1 (config oracle_decode_memo sets it,
// core/ghidra_server.jvm_env) on() swaps each emulator's own pseudo disassembler (Emulate.pseudoDisassembler, a plain
// Disassembler made per emulator) for this subclass before its first step: a block decoded once is kept per language
// and start address with the bytes it was decoded from (the instruction and its delay slot), and its p-code once
// generated is kept with it. A later decode at that address reads those bytes from the emulator's memory (getBytes:
// a fetch, which TcFold leaves out of its address-error check, as the decoder's own reads) and, when they are equal,
// gives back the kept block, whose instructions answer getPcode(false) with the kept ops; other bytes (code a run
// wrote over) decode afresh and replace the entry. Decoding needs nothing else on SH-1/2/4: no context register, and
// the emulator's disassembler has no Program. A block with a conflict, a context value handed in, a limit other than
// 1 or an instruction reading past its delay slot (inst_next2) is never kept. Every emulator read and write of the
// run is the old one, so runs, steps and every harness byte are the same.
// The guard: on the first hit of each kept block the old decode runs too, and its instructions and p-code (as text)
// are compared with the kept ones; a difference turns the memo off for the JVM with one "TcDecode: disabled" line and
// the fresh block is used. Any reflection failure turns it off the same way; it never fails a prepare. Off (the
// default): on() returns at once and the emulator keeps Ghidra's own disassembler. Counts go to the Ghidra log
// (Msg.info) only, never into a harness file. Not a script itself; TcStrict.of (SH-4) calls it.
// Nearest existing: TcMemo - keeps our scripts' own per-step lookups, not Ghidra's decode inside the emulator;
// TcCtxCap - patches the same disassembler's context map (one throw per decode) but keeps nothing.
import ghidra.app.emulator.DefaultEmulator;
import ghidra.app.emulator.EmulatorHelper;
import ghidra.pcode.emulate.Emulate;
import ghidra.program.disassemble.Disassembler;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressFactory;
import ghidra.program.model.lang.InstructionBlock;
import ghidra.program.model.lang.InstructionPrototype;
import ghidra.program.model.lang.Language;
import ghidra.program.model.lang.RegisterValue;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.mem.MemBuffer;
import ghidra.program.model.pcode.PcodeOp;
import ghidra.util.Msg;
import ghidra.util.task.TaskMonitor;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

public class TcDecode extends Disassembler {
    static final boolean ON = "1".equals(System.getenv("DP_ORACLE_DECODE_MEMO"));
    // All final, so TcServe keeps them across requests (it resets only non-final statics): JVM-wide state.
    private static final AtomicBoolean DEAD = new AtomicBoolean(!ON);
    private static final AtomicLong HIT = new AtomicLong(), MISS = new AtomicLong(), CHECKED = new AtomicLong();
    private static final int MAX_KEPT = 1 << 17;  // blocks per language before the table starts again
    private static final Map<Language, Map<Long, Kept>> KEPT = new HashMap<>();
    private static final Field[] PATH = new Field[2];  // DefaultEmulator.emulator, Emulate.pseudoDisassembler

    static {
        try {
            if (ON) {
                PATH[0] = field(DefaultEmulator.class, "emulator");
                PATH[1] = field(Emulate.class, "pseudoDisassembler");
                Runtime.getRuntime().addShutdownHook(new Thread(TcDecode::report));
            }
        } catch (Throwable e) {
            off("reflection: " + e);
        }
    }

    private final Map<Long, Kept> kept;
    private byte[] scratch = new byte[0];

    private TcDecode(Language lang, AddressFactory af, Map<Long, Kept> kept) {
        super(lang, af, TaskMonitor.DUMMY, null);  // as Disassembler.getDisassembler makes it for Emulate
        this.kept = kept;
    }

    private static Field field(Class<?> c, String name) throws ReflectiveOperationException {
        Field f = c.getDeclaredField(name);
        f.setAccessible(true);
        return f;
    }

    static boolean on() {
        return !DEAD.get();
    }

    // Before the emulator's first step: its disassembler swapped for a TcDecode sharing the language's kept blocks.
    static EmulatorHelper on(EmulatorHelper emu) {
        if (DEAD.get()) return emu;
        try {
            Object em = emu.getEmulator();
            if (em.getClass() != DefaultEmulator.class) throw new IllegalStateException(em.getClass().getName());
            Object e = PATH[0].get(em);
            Object d = PATH[1].get(e);
            if (d.getClass() != Disassembler.class) throw new IllegalStateException(d.getClass().getName());
            Language lang = emu.getProgram().getLanguage();
            Map<Long, Kept> k;
            synchronized (KEPT) {
                k = KEPT.computeIfAbsent(lang, x -> new HashMap<>());
                if (k.size() > MAX_KEPT) k.clear();
            }
            PATH[1].set(e, new TcDecode(lang, lang.getAddressFactory(), k));
        } catch (Throwable t) {
            off("install: " + t);
        }
        return emu;
    }

    @Override
    public InstructionBlock pseudoDisassembleBlock(MemBuffer buf, RegisterValue ctx, int limit) {
        if (DEAD.get() || ctx != null || limit != 1) return super.pseudoDisassembleBlock(buf, ctx, limit);
        long at = buf.getAddress().getOffset();
        Kept k;
        synchronized (kept) {
            k = kept.get(at);
        }
        if (k != null && same(buf, k.bytes)) {
            if (k.checked) {
                HIT.incrementAndGet();
                return k.block;
            }
            k.checked = true;
            CHECKED.incrementAndGet();
            InstructionBlock fresh = super.pseudoDisassembleBlock(buf, ctx, limit);
            String why = k.differs(fresh);
            if (why == null) return k.block;
            off("at " + buf.getAddress() + ": " + why);
            return fresh;
        }
        MISS.incrementAndGet();
        InstructionBlock b = super.pseudoDisassembleBlock(buf, ctx, limit);
        Kept n = Kept.of(b, buf);
        if (n == null) return b;
        synchronized (kept) {
            kept.put(at, n);
        }
        return n.block;
    }

    // The bytes at buf's address equal those a block was decoded from (a fetch read: getChunk, stopOnUninitialized).
    private boolean same(MemBuffer buf, byte[] bytes) {
        if (scratch.length != bytes.length) scratch = new byte[bytes.length];
        return buf.getBytes(scratch, 0) == bytes.length && Arrays.equals(scratch, bytes);
    }

    // A decoded block, its bytes and its instructions with their p-code kept (Pcode).
    static final class Kept {
        final byte[] bytes;
        final InstructionBlock block;
        final List<Pcode> insts = new ArrayList<>();
        boolean checked;

        private Kept(byte[] bytes, InstructionBlock block) {
            this.bytes = bytes;
            this.block = block;
        }

        // null when the block is not one to keep (see the header).
        static Kept of(InstructionBlock b, MemBuffer buf) {
            if (b == null || b.getInstructionConflict() != null || b.isEmpty()) return null;
            Address start = buf.getAddress();
            Instruction first = b.getInstructionAt(start);
            if (first == null) return null;
            long end = start.getOffset();
            for (Instruction i : b) {
                InstructionPrototype p = i.getPrototype();
                if (p.hasNext2Dependency() || !i.getAddress().getAddressSpace().equals(start.getAddressSpace())) return null;
                int ds = p.getDelaySlotByteCount();
                end = Math.max(end, i.getAddress().getOffset() + p.getLength() + (ds == 1 ? p.getLength() : ds));
            }
            int n = (int) (end - start.getOffset());
            if (n <= 0 || n > 64) return null;
            byte[] bytes = new byte[n];
            if (buf.getBytes(bytes, 0) != n) return null;
            Kept k = new Kept(bytes, new InstructionBlock(start));
            for (Instruction i : b) {
                Pcode h = new Pcode(i);
                k.insts.add(h);
                k.block.addInstruction((Instruction) Proxy.newProxyInstance(Instruction.class.getClassLoader(),
                    new Class<?>[] {Instruction.class}, h));
            }
            return k;
        }

        // The guard: null when a fresh block has the kept instructions and p-code, else what differs.
        String differs(InstructionBlock fresh) {
            if (fresh == null || fresh.getInstructionConflict() != null) return "the fresh decode failed";
            if (fresh.getInstructionCount() != insts.size()) return "instruction count";
            int j = 0;
            for (Instruction f : fresh) {
                Pcode h = insts.get(j++);
                Instruction i = h.inst;
                if (!f.getAddress().equals(i.getAddress()) || f.getLength() != i.getLength()
                    || f.getDelaySlotDepth() != i.getDelaySlotDepth() || !f.toString().equals(i.toString())) {
                    return "instruction " + f + " against " + i;
                }
                if (!text(f.getPcode(false)).equals(text(h.pcode()))) return "p-code of " + f;
            }
            return null;
        }
    }

    private static String text(PcodeOp[] ops) {
        StringBuilder s = new StringBuilder();
        for (PcodeOp op : ops) s.append(op.getSeqnum()).append(' ').append(op).append('\n');
        return s.toString();
    }

    // One kept instruction: every call goes to the decoded one, but getPcode(false), generated once and kept.
    static final class Pcode implements InvocationHandler {
        final Instruction inst;
        private PcodeOp[] ops;

        Pcode(Instruction inst) {
            this.inst = inst;
        }

        synchronized PcodeOp[] pcode() {
            if (ops == null) ops = inst.getPcode(false);
            return ops;
        }

        @Override
        public Object invoke(Object proxy, Method m, Object[] args) throws Throwable {
            if (args != null && args.length == 1 && Boolean.FALSE.equals(args[0]) && m.getName().equals("getPcode")) {
                return pcode();
            }
            try {
                return m.invoke(inst, args);
            } catch (InvocationTargetException e) {
                throw e.getCause();
            }
        }
    }

    private static void report() {
        long h = HIT.get(), m = MISS.get();
        if (h + m > 0) {
            Msg.info(TcDecode.class, "TcDecode: " + h + "/" + m + " (hits/misses), " + CHECKED.get() + " checked"
                + (ON && DEAD.get() ? " off" : ""));
        }
    }

    static void off(String why) {
        if (!DEAD.getAndSet(true) && ON) Msg.info(TcDecode.class, "TcDecode: disabled (" + why + ")");
    }
}
