// The vector registers' and XER[SO]'s entry values of a function with vector words, and the caller-visible vector
// registers it leaves (vectors.txt S and O, expected.txt VR; runner.c, tc_exit.c, x360_compare.py). LOCKED: the watcher
// agent may not change this file. Not a script itself.
//
// The oracle's register file (TcVmx.v) and XER[SO] start at 0, and the judge's C took any vector register or SO it read
// before setting it as 0 too, or was refused ("reads v64 ... before setting them, and the vector does not seed them":
// Too Human's 828d4210 takes its constants in v64..v70 from its caller). Here every vector register the body's vector
// ops read or write, and SO, get a value per vector, drawn after the vector's other entry seeds from their own generator
// (rnd, per set: TcVectors.entrySet), so a function without vector words draws nothing more and its harness is byte for
// byte as before (stamp scope "vmx", target.json). They are kept in the vector's entry values (TcOracle.entryVals:
// {r12, CR, repairs, SO, then four words per register of regs}), so a copy of a vector (probeWidths) keeps them.
//
// The judge compares what a caller sees of the vector file (exit_form.VISIBLE_V, fn_parts.vector_abi): v1 (the result)
// and v14..v31, v64..v127 (kept across a call). VR lists each of them whose value at exit differs from its entry value;
// the C's form (exit_form.vec_out) records the ones it writes and tc_exit.c prints the same. An expected.txt without a
// VR line (an older harness) is not compared on it.
//
// Nearest existing: TcExit.Seed - seeds r14..r31, f14..f31 and CR2..CR4 for the exit-state run only (target.json
// "exit_state", off), from one seed per run, not per vector; its XV lines print every nonzero vector register, the
// volatile ones too, and need the exit-state form. This seeds the normal run, so every judge run sees the values.
import ghidra.program.model.listing.Instruction;
import java.math.BigInteger;
import java.util.Arrays;
import java.util.Random;
import java.util.TreeSet;

final class TcVSeed {
    final int[] regs;               // the vector registers the body's vector ops read or write, ascending
    Random rnd = new Random(0);     // per set (entrySet)
    long[] cur;                     // the entry values of the run in progress (vm), for vr

    private TcVSeed(int[] regs) {
        this.regs = regs;
    }

    /** The function's seeds: null when its body has no vector op (nothing changes for it). */
    static TcVSeed of(TcOracle o) {
        TreeSet<Integer> rs = new TreeSet<>();
        boolean any = false;
        for (Instruction in : o.prog().getListing().getInstructions(o.body, true)) {
            TcVmx.Op op = TcBase.vmxOpAt(o.prog(), in.getAddress());
            if (op == null) continue;
            any = true;
            for (int r : op.vRead) rs.add(r);
            for (int r : op.vWrite) rs.add(r);
        }
        return any ? new TcVSeed(rs.stream().mapToInt(Integer::intValue).toArray()) : null;
    }

    /** The entry values' generator of set key k (TcVectors.makeVectors, seedExtras); returns entryRnd's, as before. */
    static Random entrySet(TcOracle o, long k) {
        if (o.vseed != null) o.vseed.rnd = new Random(k ^ 0x7ec5eed5a1L);
        return new Random(k ^ 0x5eedc0de12L);
    }

    /** A vector's entry values: {r12, CR, repairs} as before, then SO and the registers' words. */
    static long[] draw(TcOracle o, long r12, long cr) {
        TcVSeed s = o.vseed;
        if (s == null) return new long[] {r12, cr, 0};
        long[] e = new long[4 + 4 * s.regs.length];
        e[0] = r12;
        e[1] = cr;
        Random keep = o.rnd;
        o.rnd = s.rnd;      // niceFloat draws from rnd
        try {
            e[3] = s.rnd.nextInt(4) == 0 ? 1 : 0;
            for (int i = 0; i < s.regs.length; i++) {
                boolean splat = s.rnd.nextInt(4) == 0;  // a scalar in every lane, as vspltw makes
                for (int k = 0; k < 4; k++) {
                    long w = splat && k > 0 ? e[4 + 4 * i] : (s.rnd.nextInt(4) == 0 ? s.rnd.nextInt() : o.niceFloat());
                    e[4 + 4 * i + k] = w & 0xffffffffL;
                }
            }
        } finally {
            o.rnd = keep;
        }
        return e;
    }

    /** vectors.txt lines A (r12 and CR, when the function has those seeds), O and S. */
    static String lines(TcOracle o, long[] e) {
        StringBuilder b = new StringBuilder();
        if (o.seedR12 || o.seedCrMask != 0) b.append("A ").append(TcBase.hex64(e[0])).append(' ').append(TcBase.hex(e[1])).append('\n');
        TcVSeed s = o.vseed;
        if (s == null || e.length < 4) return b.toString();
        b.append("O ").append(e[3]).append('\n');
        for (int i = 0; i < s.regs.length; i++) {
            b.append(String.format("S %d %08x %08x %08x %08x%n", s.regs[i], e[4 + 4 * i], e[5 + 4 * i], e[6 + 4 * i], e[7 + 4 * i]));
        }
        return b.toString().replace("\r\n", "\n");
    }

    /** XER[SO] at entry (TcOracle.setEntry). */
    static void so(TcOracle o, ghidra.app.emulator.EmulatorHelper emu, long[] e) {
        if (o.vseed != null && e != null && e.length > 3) emu.writeRegister("xer_so", BigInteger.valueOf(e[3]));
    }

    /** The run's vector register file, seeded (TcOracle.runOracle). */
    static TcVmx vm(TcOracle o, long[] e) {
        TcVmx vm = new TcVmx();
        TcVSeed s = o.vseed;
        if (s == null) return vm;
        s.cur = e != null && e.length >= 4 ? e : null;
        for (int i = 0; s.cur != null && i < s.regs.length; i++) {
            for (int k = 0; k < 4; k++) vm.v[s.regs[i]][k] = (int) e[4 + 4 * i + k];
        }
        return vm;
    }

    static boolean visible(int n) {
        return n == 1 || n >= 14 && n < 32 || n >= 64 && n < 128;
    }

    /** expected.txt VR (TcOracle.collect): "" for a function without vector words. */
    static String vr(TcOracle o, TcVmx vm) {
        TcVSeed s = o.vseed;
        if (s == null) return "";
        StringBuilder b = new StringBuilder("VR");
        for (int n = 0; n < 128; n++) {
            if (!visible(n)) continue;
            int[] in = new int[4];
            int i = Arrays.binarySearch(s.regs, n);
            for (int k = 0; i >= 0 && s.cur != null && k < 4; k++) in[k] = (int) s.cur[4 + 4 * i + k];
            if (Arrays.equals(vm.v[n], in)) continue;
            b.append(String.format(" %d:%08x.%08x.%08x.%08x", n, vm.v[n][0], vm.v[n][1], vm.v[n][2], vm.v[n][3]));
        }
        return b.append('\n').toString();
    }
}
