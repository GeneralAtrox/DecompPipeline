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
// Script args: 0 output file (function, braf, first slot, slots, bytes added). Runs on the master after TcSwitch
// (core/catalog_fixups.py). Idempotent: a slot with its reference in the body adds nothing.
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

    @Override
    public void run() throws Exception {
        Listing listing = currentProgram.getListing();
        Memory mem = currentProgram.getMemory();
        FunctionManager fm = currentProgram.getFunctionManager();
        ReferenceManager rm = currentProgram.getReferenceManager();
        int sleds = 0, added = 0;
        try (PrintWriter pw = new PrintWriter(new OutputStreamWriter(new FileOutputStream(getScriptArgs()[0]), "UTF-8"))) {
            List<Function> funcs = new ArrayList<>();
            for (Function f : fm.getFunctions(true)) funcs.add(f);
            for (Function f : funcs) {
                List<Instruction> brafs = new ArrayList<>();
                for (Instruction in : listing.getInstructions(f.getBody(), true))
                    if ((u16(in.getAddress()) & 0xf0ff) == 0x0023) brafs.add(in);
                for (Instruction braf : brafs) {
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
                    Set<Address> have = new HashSet<>();
                    for (Reference r : braf.getReferencesFrom()) have.add(r.getToAddress());
                    long before = f.getBody().getNumAddresses();
                    boolean changed = false;
                    for (Address s : slots) {
                        if (listing.getInstructionAt(s) == null) {
                            if (listing.getCodeUnitContaining(s) instanceof Data) clearListing(s);
                            disassemble(s);
                        }
                        if (listing.getInstructionAt(s) == null || have.contains(s)) continue;
                        rm.addMemoryReference(braf.getAddress(), s, RefType.COMPUTED_JUMP, SourceType.ANALYSIS, 0);
                        changed = true;
                    }
                    if (changed && !CreateFunctionCmd.fixupFunctionBody(currentProgram, f, monitor))
                        println("TcSled: body fixup failed for " + f.getEntryPoint());
                    long grown = f.getBody().getNumAddresses() - before;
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
