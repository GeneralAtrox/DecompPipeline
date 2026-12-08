// The slice judge's answer key: runs the ORIGINAL x86 code of each function in Ghidra's p-code emulator
// (x86:LE:32:default) on the job's vectors and writes what the judge compares. Ghidra is the answer key of every
// DecompPipeline target; this script is the stand-alone first step towards the kit's own oracle scripts (TcOracle).
// args: <job.txt> <mem.bin> <expected.txt>
// Job lines (targets/xbox_x86/tools/slice_translate.py): F addr; I addr kind defined undefined read (the body's
// instructions and their flag effects; kind 1: a shift by CL, 2: a direct call, 3: an indirect call or jump, 5: a
// repeated compare or scan, 6: sahf); T target purge (direct callees: the argument bytes each removes); S site purge (the same
// per indirect call site); per vector optional P addr bytes (memory pokes) and X (32 xmm lane words), then V index,
// 7 registers (eax ecx edx ebx ebp esi edi), flags, 16 stack words above the return address, 8 scripted results.
// Entry: esp = ENTRY_ESP, [esp] = SENTINEL; the run ends when the PC reaches SENTINEL. Memory: the image, the
// scratch region and the stack (mem.bin); any other access is a fault and the vector is invalid (BAD). A mocked
// callee (the target of a call, or a PC outside the body that the job lists): its record is logged (target, 8
// registers, 9 stack words from esp), eax edx ecx get scripted values, the status flags are cleared and become
// undefined, and it returns to [esp] with its arguments removed. Undefined flags: tracked per instruction from the
// job's masks; a vector that reads one is invalid, and the exit line carries the mask so the judge does not compare
// them. This model does not maintain AF: the judge compares AF against its second reference (xbref) only.
import ghidra.app.emulator.EmulatorHelper;
import ghidra.app.script.GhidraScript;
import ghidra.pcode.memstate.MemoryFaultHandler;
import ghidra.program.model.address.*;
import java.io.*;
import java.math.BigInteger;
import java.nio.file.*;
import java.util.*;

public class XbOracle extends GhidraScript {
    static final long SCR_BASE = 0x02000000L, SCR_SIZE = 0x10000L, STK_BASE = 0x02F00000L, STK_SIZE = 0x4000L;
    static final long ENTRY_ESP = STK_BASE + 0x3000L, SENTINEL = 0x7FFE0000L;
    static final int STEP_LIMIT = 20000, CALL_LIMIT = 256, STATUS = 0x8D5;
    static final String[] REGS = {"EAX", "ECX", "EDX", "EBX", "ESP", "EBP", "ESI", "EDI"};
    static final String[] IN_REGS = {"EAX", "ECX", "EDX", "EBX", "EBP", "ESI", "EDI"};
    static final String[] FLAGS = {"CF", "PF", "AF", "ZF", "SF", "OF", "DF"};
    static final int[] FBIT = {0, 2, 4, 6, 7, 11, 10};

    static class Vec {
        long[] v;
        long[] xmm;
        List<Object[]> pokes = new ArrayList<>();
    }

    static class Fn {
        long addr;
        Map<Long, int[]> insns = new HashMap<>();
        Map<Long, Integer> purge = new HashMap<>(), sites = new HashMap<>();
        List<Vec> vecs = new ArrayList<>();
        boolean xmm;
    }

    long imgLo, imgHi;
    byte[] scr, stk;
    int nFn, nVec, nOk;

    static long hex(String s) {
        return Long.parseLong(s, 16);
    }

    static String h8(long v) {
        return String.format("%08x", v & 0xffffffffL);
    }

    static BigInteger big(long v) {
        return BigInteger.valueOf(v & 0xffffffffL);
    }

    static long le32(byte[] b, int o) {
        return (b[o] & 0xffL) | (b[o + 1] & 0xffL) << 8 | (b[o + 2] & 0xffL) << 16 | (b[o + 3] & 0xffL) << 24;
    }

    boolean mapped(long a, long n) {
        return a >= imgLo && a + n <= imgHi || a >= SCR_BASE && a + n <= SCR_BASE + SCR_SIZE
            || a >= STK_BASE && a + n <= STK_BASE + STK_SIZE;
    }

    long reg(EmulatorHelper emu, String name) {
        return emu.readRegister(name).longValue() & 0xffffffffL;
    }

    void setFlags(EmulatorHelper emu, int f) {
        for (int i = 0; i < 6; i++) emu.writeRegister(FLAGS[i], BigInteger.valueOf(f >> FBIT[i] & 1));
    }

    @Override
    public void run() throws Exception {
        String[] a = getScriptArgs();
        byte[] mem = Files.readAllBytes(Paths.get(a[1]));
        scr = Arrays.copyOfRange(mem, 0, (int) SCR_SIZE);
        stk = Arrays.copyOfRange(mem, (int) SCR_SIZE, (int) (SCR_SIZE + STK_SIZE));
        imgLo = currentProgram.getMinAddress().getOffset();
        imgHi = currentProgram.getMaxAddress().getOffset() + 1;
        long t0 = System.currentTimeMillis();
        try (BufferedReader in = Files.newBufferedReader(Paths.get(a[0]));
             PrintWriter out = new PrintWriter(new BufferedWriter(new FileWriter(a[2])))) {
            Fn fn = null;
            Vec next = new Vec();
            String ln;
            while ((ln = in.readLine()) != null) {
                if (ln.isEmpty()) continue;
                String[] t = ln.split(" ");
                if (t[0].equals("F")) {
                    if (fn != null) runFn(fn, out);
                    fn = new Fn();
                    fn.addr = hex(t[1]);
                } else if (t[0].equals("I")) {
                    fn.insns.put(hex(t[1]), new int[] {(int) hex(t[2]), (int) hex(t[3]), (int) hex(t[4]), (int) hex(t[5])});
                } else if (t[0].equals("T")) {
                    fn.purge.put(hex(t[1]), (int) hex(t[2]));
                } else if (t[0].equals("S")) {
                    fn.sites.put(hex(t[1]), (int) hex(t[2]));
                } else if (t[0].equals("P")) {
                    byte[] b = new byte[t[2].length() / 2];
                    for (int i = 0; i < b.length; i++) b[i] = (byte) Integer.parseInt(t[2].substring(2 * i, 2 * i + 2), 16);
                    next.pokes.add(new Object[] {hex(t[1]), b});
                } else if (t[0].equals("X")) {
                    next.xmm = new long[t.length - 1];
                    for (int i = 0; i < next.xmm.length; i++) next.xmm[i] = hex(t[i + 1]);
                    fn.xmm = true;
                } else if (t[0].equals("V")) {
                    next.v = new long[t.length - 1];
                    for (int i = 0; i < next.v.length; i++) next.v[i] = hex(t[i + 1]);
                    fn.vecs.add(next);
                    next = new Vec();
                }
            }
            if (fn != null) runFn(fn, out);
        }
        println("XbOracle: " + nFn + " functions, " + nVec + " vectors, " + nOk + " valid, "
            + (System.currentTimeMillis() - t0) + " ms, image " + h8(imgLo) + ".." + h8(imgHi));
    }

    void runFn(Fn fn, PrintWriter out) throws Exception {
        monitor.checkCancelled();
        out.println("F " + h8(fn.addr));
        Set<Long> cov = new HashSet<>();
        for (Vec vec : fn.vecs) {
            Set<Long> hit = new HashSet<>();
            String r = runVec(fn, vec, hit);
            out.println(r);
            nVec++;
            if (r.startsWith("V " + vec.v[0] + " OK")) {
                cov.addAll(hit);
                nOk++;
            }
        }
        out.println("N " + cov.size() + " " + fn.insns.size());
        nFn++;
    }

    String runVec(Fn fn, Vec vec, Set<Long> hit) throws Exception {
        long[] v = vec.v;
        String bad = "V " + v[0] + " BAD ";
        EmulatorHelper emu = new EmulatorHelper(currentProgram);
        final String[] fault = {null};
        try {
            emu.setMemoryFaultHandler(new MemoryFaultHandler() {
                @Override
                public boolean uninitializedRead(Address address, int size, byte[] buf, int bufOffset) {
                    if (address.isMemoryAddress() && !mapped(address.getOffset(), size) && fault[0] == null) {
                        fault[0] = "read outside the regions at " + address;
                    }
                    for (int i = 0; i < size; i++) buf[bufOffset + i] = 0;
                    return true;
                }

                @Override
                public boolean unknownAddress(Address address, boolean write) {
                    if (fault[0] == null) fault[0] = (write ? "write" : "read") + " at unknown address " + address;
                    return false;
                }
            });
            // copies: the emulator keeps the array it is given as the first page, so a write there (the fs: block)
            // would change scr itself and reach every later vector (found by xbref disagreeing on fs: reads)
            emu.writeMemory(toAddr(SCR_BASE), scr.clone());
            emu.writeMemory(toAddr(STK_BASE), stk.clone());
            byte[] w = new byte[4 * 17];
            for (int i = 0; i < 17; i++) {
                long x = i == 0 ? SENTINEL : v[8 + i];
                for (int k = 0; k < 4; k++) w[4 * i + k] = (byte) (x >> (8 * k));
            }
            emu.writeMemory(toAddr(ENTRY_ESP), w);
            for (Object[] p : vec.pokes) emu.writeMemory(toAddr((Long) p[0]), (byte[]) p[1]);
            for (int i = 0; i < 7; i++) emu.writeRegister(IN_REGS[i], big(v[1 + i]));
            emu.writeRegister("ESP", big(ENTRY_ESP));
            setFlags(emu, (int) v[8]);
            emu.writeRegister("DF", BigInteger.ZERO);
            emu.writeRegister("FS_OFFSET", big(SCR_BASE + 0x800L));
            if (fn.xmm) XbFloat.enter(emu, vec.xmm);
            emu.writeRegister(emu.getPCRegister(), big(fn.addr));
            emu.enableMemoryWriteTracking(true);
            int undef = 0, steps = 0, calls = 0;
            boolean afStale = false; // AF was last set by an instruction whose AF this model does not compute
            long site = -1;         // the last step was an indirect call or jump at this address: mock its target
            boolean direct = false; // the last step was a direct call: its target is a mocked callee
            List<String> lines = new ArrayList<>();
            while (true) {
                long pc = emu.getExecutionAddress().getOffset() & 0xffffffffL;
                int[] info = null;
                Integer pg;
                if (site >= 0) {
                    pg = fn.sites.get(site);
                    if (pg == null) return bad + "indirect call site not in the job at " + h8(site);
                } else if (direct) {
                    pg = fn.purge.get(pc);
                    if (pg == null) return bad + "leaves the body at " + h8(pc);
                } else {
                    if (pc == SENTINEL) break;
                    info = fn.insns.get(pc);
                    pg = info == null ? fn.purge.get(pc) : null;
                    if (info == null && pg == null) return bad + "leaves the body at " + h8(pc);
                }
                site = -1;
                direct = false;
                if (pg != null) {
                    if (calls >= CALL_LIMIT) return bad + "call limit";
                    long esp = reg(emu, "ESP");
                    if (!mapped(esp, 36)) return bad + "stack pointer outside the stack at a call";
                    StringBuilder c = new StringBuilder("C " + h8(pc));
                    for (String r : REGS) c.append(' ').append(h8(reg(emu, r)));
                    byte[] sw = emu.readMemory(toAddr(esp), 36);
                    for (int i = 0; i < 9; i++) c.append(' ').append(h8(le32(sw, 4 * i)));
                    lines.add(c.toString());
                    int k = calls % 8;
                    emu.writeRegister("EAX", big(v[25 + k]));
                    emu.writeRegister("EDX", big(v[25 + (k + 1) % 8] ^ 0x13579BDFL));
                    emu.writeRegister("ECX", big(v[25 + (k + 2) % 8] ^ 0x2468ACE0L));
                    setFlags(emu, 0);
                    undef = STATUS;
                    afStale = false;
                    emu.writeRegister("ESP", big(esp + 4 + pg));
                    emu.writeRegister(emu.getPCRegister(), big(le32(sw, 0)));
                    calls++;
                    continue;
                }
                if (++steps > STEP_LIMIT) return bad + "step limit";
                hit.add(pc);
                if ((info[3] & undef) != 0) return bad + "reads an undefined flag at " + h8(pc);
                if ((info[3] & 0x10) != 0 && afStale) return bad + "not modelled: reads AF, which this p-code model does not maintain, at " + h8(pc);
                long ecx = reg(emu, "ECX");
                if (!(info[0] == 1 && (ecx & 31) == 0) && !(info[0] == 5 && ecx == 0)) {
                    undef = (undef & ~info[1]) | info[2];
                    if ((info[1] & 0x10) != 0) afStale = info[0] != 6;
                }
                direct = info[0] == 2;
                if (info[0] == 3) site = pc;
                boolean ok = emu.step(monitor);
                if (fault[0] != null) return bad + "fault: " + fault[0];
                if (!ok) return bad + "emulation error: " + emu.getLastError();
            }
            for (AddressRange rg : emu.getTrackedMemoryWriteSet()) {
                if (!rg.getMinAddress().isMemoryAddress()) continue;
                long lo = rg.getMinAddress().getOffset(), n = rg.getLength();
                if (!mapped(lo, n)) return bad + "write outside the regions at " + h8(lo);
                StringBuilder s = new StringBuilder("W " + h8(lo) + " ");
                for (byte b : emu.readMemory(rg.getMinAddress(), (int) n)) s.append(String.format("%02x", b & 0xff));
                lines.add(s.toString());
            }
            int fl = 0;
            for (int i = 0; i < FLAGS.length; i++) fl |= (int) (reg(emu, FLAGS[i]) & 1) << FBIT[i];
            StringBuilder s = new StringBuilder("V " + v[0] + " OK");
            for (String r : REGS) s.append(' ').append(h8(reg(emu, r)));
            s.append(' ').append(h8(fl)).append(' ').append(h8(undef)).append(' ').append(steps);
            for (String l : lines) s.append('\n').append(l);
            if (fn.xmm) s.append('\n').append(XbFloat.exit(emu));
            return s.toString();
        } catch (Exception e) {
            return bad + "exception: " + e;
        } finally {
            emu.dispose();
        }
    }
}
