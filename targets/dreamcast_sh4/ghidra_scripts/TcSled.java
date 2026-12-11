// Branch sleds with no bound: `shll2 rN; braf rN` followed by 4-byte slots, each `bra case; nop` or `nop; nop`.
// Hand-written dispatch (Dynamite Cop's clipping routines 8c0ae760, 8c0af460, 8c0b1060, 8c0b1ca0, 8c0bbdc0,
// 8c0bc880: the index is a clip code a helper leaves in r9, no mask and no compare). TcSwitch takes a sled only
// behind `and #m,r0`, so Ghidra followed the one slot its constant propagation saw and the rest, with their cases,
// were in no function: every oracle run through another slot "executes code outside its body".
// The slots are read from the bytes: from the braf + 4, every 4 bytes, while a slot is `bra X; <any>` or
// `nop; nop` and lies in no other function; at least two slots and one `bra`. The run ends at the first other
// word, which is the code the last slot runs on into. Each slot gets a COMPUTED_JUMP reference from the braf and the
// body is recomputed from its flow, so the cases the slots branch to join it.
//
// The offset form (offsetSled): `mov rM,r0; add #imm,r0; ...; braf r0`, or `braf rN` with rN an index set elsewhere
// (imm 0, no shll2: 8c0aeca0's `braf r8`), the target an index plus a base past the
// braf, into a run of short instructions where every 2-byte step is an entry (a slot's delay-slot instruction
// included) and every `bra` goes back into the body or on inside the run: hand-written Duff-style chains (Dynamite
// Cop's lighting routine 8c0aee40: specular power by repeated `fmul`, entered at 8c0aef20 + r8). Read from the bytes
// from the base: plain instructions and `bra`s, up to two nops right after a `bra`'s slot (the padding), another
// transfer, a called function's entry, code the routine branches to from outside the run, or 128 bytes; the run ends after its last `bra`'s slot, with at least two
// `bra`s. A function whose entry is inside the run and that nothing outside the routine and the run refers to is a
// piece of it, removed so the routine's body takes the run: an entry made at a runtime call into the run (the old
// translation called 8c0aef2c) or TcOrphans' function at a slot only the braf reaches (8c0aef54). One the overrides
// list as "entry" is left (core/catalog_fixups passes it on as "not_entry" once this run is recorded); the run is
// recorded all the same.
//
// Script args: 1 the overrides file (TcOverride's, for its "entry" lines). 0 output file (function, braf, first slot, slots, bytes added[, 2 for the offset form: first is the
// base, slots the 2-byte entries, the run one 2-byte slot longer]). Runs on the master after TcSwitch (core/catalog_fixups.py). Idempotent: a slot
// with its reference in the body adds nothing.
//@category DecompPipeline
import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.*;
import ghidra.program.model.mem.*;
import ghidra.program.model.symbol.*;
import java.io.*;
import java.util.*;

public class TcSled extends GhidraScript {
    static final int BACK = 6, MAX_SLOTS = 64;

    int u16(Address a) throws Exception {
        return currentProgram.getMemory().getShort(a) & 0xffff;
    }

    /** True when the nearest instruction before `braf` that writes rN is `shll2 rN`. */
    boolean scaledBy4(Listing listing, Instruction braf, int reg) throws Exception {
        Register r = currentProgram.getRegister("r" + reg);
        Instruction p = braf;
        for (int i = 0; i < BACK; i++) {
            p = listing.getInstructionBefore(p.getAddress());
            if (p == null) return false;
            boolean writes = false;
            for (Object o : p.getResultObjects()) writes |= r.equals(o);
            if (writes) return u16(p.getAddress()) == (0x4008 | reg << 8);
        }
        return false;
    }

    /** The imm of `add #imm,rN` when that is the nearest instruction before `braf` that writes rN; 0 when none of the
     *  BACK instructions before it writes rN (the index comes from elsewhere: 8c0aeca0's `braf r8`, r8 an input); else
     *  null. */
    Integer offsetBy(Listing listing, Instruction braf, int reg) throws Exception {
        Register r = currentProgram.getRegister("r" + reg);
        Instruction p = braf;
        for (int i = 0; i < BACK; i++) {
            p = listing.getInstructionBefore(p.getAddress());
            if (p == null) return null;
            boolean writes = false;
            for (Object o : p.getResultObjects()) writes |= r.equals(o);
            if (!writes) continue;
            int w = u16(p.getAddress());
            return (w & 0xff00) == (0x7000 | reg << 8) ? (int) (byte) (w & 0xff) : null;
        }
        return 0;
    }

    /** A transfer other than `bra` (rts, rte, jmp, jsr, braf, bsrf, bt, bf, bt/s, bf/s, bsr, trapa, sleep). */
    static boolean transfer(int w) {
        int hi = w >> 12, lo = w & 0xf0ff;
        return w == 0x000b || w == 0x002b || w == 0x001b || lo == 0x402b || lo == 0x400b || lo == 0x0023
            || lo == 0x0003 || hi == 0xb || (w & 0xff00) == 0xc300
            || (w & 0xf900) == 0x8900;  // 89 bt, 8b bf, 8d bt/s, 8f bf/s
    }

    /** True when something other than f and the run from base refers to g's entry (a real function there). */
    boolean calledFromOutside(Function f, Function g, Address base) {
        for (Reference r : getReferencesTo(g.getEntryPoint())) {
            Address a = r.getFromAddress();
            if (!f.getBody().contains(a) && !g.getBody().contains(a)
                    && !(a.compareTo(base) >= 0 && a.subtract(base) < 0x80)) return true;
        }
        return false;
    }

    /** True when a flow reference other than the braf's comes to p from outside the 128 bytes from base. */
    boolean enteredFromOutside(Instruction braf, Address base, Address p) {
        for (Reference r : getReferencesTo(p)) {
            Address a = r.getFromAddress();
            if (!r.getReferenceType().isFlow() || a.equals(braf.getAddress())) continue;
            if (a.compareTo(base) < 0 || a.subtract(base) >= 0x80) return true;
        }
        return false;
    }

    /** The end (exclusive) of the offset form's run from base for f, or null when there is none (see the header). */
    Address offsetSled(Function f, Instruction braf, Address base) throws Exception {
        Memory mem = currentProgram.getMemory();
        FunctionManager fm = currentProgram.getFunctionManager();
        Address lastBra = null;
        List<Address[]> bras = new ArrayList<>();
        for (Address p = base; p.subtract(base) < 0x80; p = p.add(2)) {
            MemoryBlock b = mem.getBlock(p);
            if (b == null || !b.isInitialized() || !b.contains(p.add(1))) break;
            Function g = fm.getFunctionAt(p);
            if (g != null && g != f && calledFromOutside(f, g, base)) break;
            Function h = fm.getFunctionContaining(p);
            if (h != null && h != f && h.getEntryPoint().compareTo(base) < 0) break;
            int w = u16(p);
            if (lastBra != null && p.equals(lastBra.add(4)) && w == 0x0009 && u16(p.add(2)) == 0x0009) break;
            if (p.compareTo(base) > 0 && enteredFromOutside(braf, base, p)) break;  // the routine's own code resumes
            if (transfer(w)) break;
            if (w >> 12 == 0xa) {
                int d = w & 0xfff;
                bras.add(new Address[] {p, p.add(4L + 2L * (d >= 0x800 ? d - 0x1000 : d))});
                lastBra = p;
            }
        }
        if (bras.size() < 2) return null;
        Address end = lastBra.add(4);
        Set<Function> pieces = new HashSet<>();
        for (Address p = base; p.compareTo(end) < 0; p = p.add(2)) {  // what else is there: only pieces of the run
            Function h = fm.getFunctionContaining(p);
            if (h == null || h == f) continue;
            if (h.getEntryPoint().compareTo(base) < 0 || calledFromOutside(f, h, base)) return null;
            pieces.add(h);  // it may have taken the routine's code with it (8c0aed0c: 8c0aeca0's loop)
        }
        for (Address[] x : bras) {  // a bra goes to the routine, the run, a piece, or code of no function
            Function h = fm.getFunctionContaining(x[1]);
            if (h != null && h != f && !pieces.contains(h)) return null;
        }
        return end;
    }

    /** Every slot from first to end (exclusive), each step bytes, decoded and given a COMPUTED_JUMP reference from
     *  the braf; the body then recomputed from its flow when anything was added. The bytes the body grew by. */
    long takeIn(Listing listing, Function f, Instruction braf, Address first, Address end, int step) throws Exception {
        Set<Address> have = new HashSet<>();
        for (Reference r : braf.getReferencesFrom()) have.add(r.getToAddress());
        long before = f.getBody().getNumAddresses();
        boolean changed = false;
        for (Address s = first; s.compareTo(end) < 0; s = s.add(step)) {
            if (listing.getInstructionAt(s) == null) {
                if (listing.getCodeUnitContaining(s) instanceof Data) clearListing(s);
                disassemble(s);
            }
            if (listing.getInstructionAt(s) == null || have.contains(s)) continue;
            currentProgram.getReferenceManager().addMemoryReference(braf.getAddress(), s, RefType.COMPUTED_JUMP,
                SourceType.ANALYSIS, 0);
            changed = true;
        }
        if (changed && !CreateFunctionCmd.fixupFunctionBody(currentProgram, f, monitor))
            println("TcSled: body fixup failed for " + f.getEntryPoint());
        return f.getBody().getNumAddresses() - before;
    }

    @Override
    public void run() throws Exception {
        Listing listing = currentProgram.getListing();
        Memory mem = currentProgram.getMemory();
        FunctionManager fm = currentProgram.getFunctionManager();
        int sleds = 0, added = 0;
        try (PrintWriter pw = new PrintWriter(new OutputStreamWriter(new FileOutputStream(getScriptArgs()[0]), "UTF-8"))) {
            Set<Address> pinned = new HashSet<>();  // the overrides' "entry" lines
            if (getScriptArgs().length > 1)
                for (String ln : java.nio.file.Files.readAllLines(java.nio.file.Paths.get(getScriptArgs()[1])))
                    if (ln.startsWith("entry ")) pinned.add(toAddr(Long.parseLong(ln.substring(6).trim(), 16)));
            List<Function> funcs = new ArrayList<>();
            for (Function f : fm.getFunctions(true)) funcs.add(f);
            for (Function f : funcs) {
                List<Instruction> brafs = new ArrayList<>();
                for (Instruction in : listing.getInstructions(f.getBody(), true))
                    if ((u16(in.getAddress()) & 0xf0ff) == 0x0023) brafs.add(in);
                for (Instruction braf : brafs) {
                    int reg = (u16(braf.getAddress()) >> 8) & 0xf;
                    Integer imm = offsetBy(listing, braf, reg);
                    if (imm != null && imm >= 0 && (imm & 1) == 0 && !scaledBy4(listing, braf, reg)) {
                        Address base = braf.getAddress().add(4L + imm), end = offsetSled(f, braf, base);
                        if (end != null) {
                            long before = f.getBody().getNumAddresses();
                            boolean cut = false;
                            for (Address p = base; p.compareTo(end) < 0; p = p.add(2)) {
                                Function h = fm.getFunctionAt(p);
                                if (h != null && h != f && !pinned.contains(p)) cut |= fm.removeFunction(p);
                            }
                            if (cut && !CreateFunctionCmd.fixupFunctionBody(currentProgram, f, monitor))
                                println("TcSled: body fixup failed for " + f.getEntryPoint());
                            Address last = end.subtract(2);  // the last bra's slot: no entry (it would run on past the run)
                            for (Reference r : braf.getReferencesFrom())
                                if (r.getToAddress().equals(last)) currentProgram.getReferenceManager().delete(r);
                            takeIn(listing, f, braf, base, last, 2);
                            long grown = f.getBody().getNumAddresses() - before;
                            int n = (int) (end.subtract(base) / 2) - 1;  // not the last slot: run as itself it would run on past the end
                            pw.println(f.getEntryPoint() + "\t" + braf.getAddress() + "\t" + base + "\t" + n + "\t"
                                + grown + "\t2");
                            sleds++;
                            added += grown;
                            continue;
                        }
                    }
                    if (!scaledBy4(listing, braf, (u16(braf.getAddress()) >> 8) & 0xf)) continue;
                    List<Address> slots = new ArrayList<>();
                    int bras = 0;
                    for (Address s = braf.getAddress().add(4); slots.size() < MAX_SLOTS; s = s.add(4)) {
                        MemoryBlock b = mem.getBlock(s);
                        if (b == null || !b.isInitialized() || !b.contains(s.add(3))) break;
                        int w0 = u16(s), w1 = u16(s.add(2));
                        boolean bra = w0 >> 12 == 0xa;
                        if (!bra && !(w0 == 0x0009 && w1 == 0x0009)) break;
                        Function g = fm.getFunctionContaining(s);
                        if (g != null && g != f) break;
                        slots.add(s);
                        if (bra) bras++;
                    }
                    if (slots.size() < 2 || bras == 0) continue;
                    long grown = takeIn(listing, f, braf, slots.get(0), slots.get(slots.size() - 1).add(4), 4);
                    pw.println(f.getEntryPoint() + "\t" + braf.getAddress() + "\t" + slots.get(0) + "\t" + slots.size()
                        + "\t" + grown);
                    sleds++;
                    added += grown;
                }
            }
        }
        println("TcSled: " + sleds + " unbounded branch sled(s), " + added + " byte(s) taken into their functions");
    }
}
