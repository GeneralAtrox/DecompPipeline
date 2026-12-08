// Function entries the census got wrong because a transfer was never resolved, or resolved after the entries were
// made. Four rules, repeated together until nothing changes (a new function has jumps of its own):
//
//  calls    A call (jsr, bsr, bsrf) whose target is an instruction inside a function, not its entry, makes that
//           target an entry: the function is split there. Dynamite Cop 8c0a6430 calls nine routines through a `mova`
//           table; its word 0x0c0ade22 names the second entry of a hand-written routine whose first entry, 8c0ade20,
//           is one `fldi1 fr4` that runs on into it. TcSeed moved the call reference off the P0 mirror but made no
//           function (an instruction was there already), so the packet of 8c0a6430 held the callee's 480 lines as a
//           "shared tail", two ftrv among them, and the translator's C (a call) failed lint R9. A target in a delay
//           slot or inside an instruction is no entry: it is left for TcBodyCheck to count.
//  consts   A `jsr @rN` / `jmp @rN` with no flow reference whose register holds a constant gets the reference, and a
//           target in no function becomes one (decoded first when it never was). TcSeed.mirrorCalls does this for the
//           functions that exist when it runs; TcDead, TcRuns and TcOrphans make functions after it, and their jumps
//           stayed open: Dynamite Cop 8c0a5ef0 (TcDead) ends in `mov.l =0x0c0a45a0,r3; jmp @r3`, and 8c0a45a0 was never
//           decoded, so every oracle run "jumps outside its body ... not code". The constant comes from the code
//           (value()): a literal-pool word, `mov #imm`, a `mova` address, copies, `or`/`add` of two constants (the SDK's
//           cache routine jumps to its own next instruction through the P2 mirror: `mov.l =0xa0000000,r3;
//           mov.l =next,r4; or r3,r4; mov r4,r2; jmp @r2`), and a word of a table in the function's own literal pool
//           (`mova T,r0; mov r0,r14; ... mov.l @(disp,r14),r3`). P0 and P2 addresses fold to P1. A jump into the
//           function's own body, or into another function's, gets a COMPUTED_JUMP reference (TcTail's shared tail);
//           a jump to an entry is a tail call, as TcSeed writes it.
//  fall-ins A function no call reaches, that the code before it runs into, and that restores registers it never
//           saved (TcOrphans.popsUnpushed) is that code's epilogue: it joins the function running into it. TcOrphans
//           does this when nothing refers to the entry; this rule covers an entry that jumps or data words refer to
//           (PenPen 8c0213ca, 8c02afa8: `add #n,r15; lds.l @r15+,pr; rts`, made functions for one data word holding
//           their address). Jumps from other functions into it become shared tails. catalog_overrides entries stay.
//           Not when only g jumps to f's entry (a loop's head and its test: TcJumpIn.loopsBack).
//
//           An entry no call reaches that is the delay slot of the branch or call before it is never an entry
//           (Dynamite Cop 8c07a0cc, the slot of 8c07a07c's `jsr @r2`): it joins that function the same way. A jump
//           Ghidra typed as a call because its target was a function (a `bra` with a flow override, a `jmp @rN`
//           tail-call reference: 8c085b9e reaches its own epilogue 8c08951c both ways) is made a plain jump again.
//  free     Code in no function that a function branches or runs on into. A target with a prologue in its first
//           instructions is a function the branch tail-calls (Dynamite Cop 8c038470: `mov #86,r0; sts.l pr,@-r15`,
//           reached by `bf` from 8c0384c8). Any other is the branching function's own code, decoded after its body
//           was made (TcDead's 8c0a35d0 `bra 8c0a35f4`): the body is recomputed from its flow, nearest target first.
// Script args: 0 output file (one line per change: rule, address, what, why); 1 (optional) the catalog_overrides
// file. Runs on the master after TcOrphans, before TcJumpIn (a new jump target may be a jump-in continuation), TcPrune
// (which removes a decoded target that cannot run) and TcSwitch (core/catalog_fixups.py). Idempotent.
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

public class TcEntries extends GhidraScript {
    static final int BACK = 32;       // instructions value() walks back
    static final int POOL_REACH = 0x400;  // a table counts as the function's own this far past its body

    Memory mem;
    Listing listing;
    FunctionManager fm;
    ReferenceManager rm;
    PrintWriter pw;
    final Set<Address> excluded = new HashSet<>();  // catalog_overrides "data" / "not_entry"
    final Set<Address> keep = new HashSet<>();      // catalog_overrides "entry"

    int u16(Address a) throws Exception {
        return mem.getShort(a) & 0xffff;
    }

    boolean image(long a) {
        MemoryBlock b = a >= 0x8c010000L && a < 0x8d000000L ? mem.getBlock(toAddr(a)) : null;
        return b != null && b.isInitialized();
    }

    /** A RAM address in P0 (0x0c..), P1 (0x8c..) or P2 (0xac..) form as its P1 form; anything else unchanged. */
    static long fold(long v) {
        v &= 0xffffffffL;
        long low = v & 0x1fffffffL, seg = v >>> 29;
        return (seg == 0 || seg == 4 || seg == 5) && low >= 0x0c000000L && low < 0x0d000000L ? low | 0x80000000L : v;
    }

    boolean writes(Instruction in, int reg) {
        Register r = currentProgram.getRegister("r" + reg);
        for (Object o : in.getResultObjects()) if (r.equals(o)) return true;
        return false;
    }

    boolean jumpedTo(Instruction in) {
        for (Reference r : getReferencesTo(in.getAddress())) {
            RefType t = r.getReferenceType();
            if (t.isFlow() && !t.isFallthrough() && !t.isCall()) return true;
        }
        return false;
    }

    /** The one instruction of f that sets rN (pops aside), for a callee-saved register a label hides; else null. */
    Instruction onlyWriter(Function f, int reg) throws Exception {
        Instruction one = null;
        for (Instruction in : listing.getInstructions(f.getBody(), true)) {
            if (!writes(in, reg) || (u16(in.getAddress()) & 0xf0ff) == 0x60f6) continue;  // mov.l @r15+,rN
            if (one != null) return null;
            one = in;
        }
        return one;
    }

    /** The constant rN holds just before `at` runs, read from f's code, or null when it is no constant. */
    Long value(Function f, Instruction at, int reg, int budget) throws Exception {
        Instruction cur = at;
        while (budget-- > 0) {
            if (jumpedTo(cur)) break;  // a label: another path may bring another value
            Instruction p = listing.getInstructionBefore(cur.getAddress());
            if (p == null || !f.getBody().contains(p.getAddress()) || !p.getMaxAddress().next().equals(cur.getAddress()))
                return null;
            if (p.isInDelaySlot()) {  // cur follows a branch or call and its delay slot
                Instruction owner = listing.getInstructionBefore(p.getAddress());
                if (owner == null || owner.getFallThrough() == null) return null;  // cur is not reached from p
                if (owner.getFlowType().isCall() && reg < 8) return null;         // the callee's r0..r7
            }
            if (writes(p, reg)) return defined(f, p, reg, budget);
            cur = p;
        }
        if (reg < 8 || reg > 14) return null;
        Instruction w = onlyWriter(f, reg);
        return w == null || w == at ? null : defined(f, w, reg, Math.min(budget, 8));
    }

    /** The constant p (which writes rN) leaves in rN, or null. */
    Long defined(Function f, Instruction p, int reg, int budget) throws Exception {
        if (budget <= 0) return null;
        long pc = p.getAddress().getOffset();
        int w = u16(p.getAddress()), n = (w >> 8) & 0xf, m = (w >> 4) & 0xf;
        if (n != reg && (w & 0xff00) != 0xc700) return null;
        if ((w & 0xff00) == 0xc700) return reg == 0 ? (pc & ~3L) + 4 + 4L * (w & 0xff) : null;              // mova
        if (w >> 12 == 0xd) return mem.getInt(toAddr((pc & ~3L) + 4 + 4L * (w & 0xff))) & 0xffffffffL;     // mov.l pool
        if (w >> 12 == 0x9) return mem.getShort(toAddr(pc + 4 + 2L * (w & 0xff))) & 0xffffffffL;           // mov.w pool
        if (w >> 12 == 0xe) return (long) (byte) w & 0xffffffffL;                                           // mov #imm
        if ((w & 0xf00f) == 0x6003) return value(f, p, m, budget);                                          // mov rM,rN
        if ((w & 0xf00f) == 0x200b || (w & 0xf00f) == 0x300c) {                                             // or, add
            Long a = value(f, p, n, budget), b = value(f, p, m, budget);
            if (a == null || b == null) return null;
            return ((w & 0xf00f) == 0x200b ? a | b : a + b) & 0xffffffffL;
        }
        if (w >> 12 == 0x5) {                                                         // mov.l @(disp,rM),rN
            Long base = value(f, p, m, budget);
            if (base == null) return null;
            long word = fold(base) + 4L * (w & 0xf);
            long lo = f.getBody().getMinAddress().getOffset(), hi = f.getBody().getMaxAddress().getOffset() + POOL_REACH;
            if (word < lo || word >= hi || !image(word) || !image(word + 3)) return null;  // only its own literal pool
            if (listing.getInstructionContaining(toAddr(word)) != null && f.getBody().contains(toAddr(word))) return null;
            return mem.getInt(toAddr(word)) & 0xffffffffL;
        }
        return null;
    }

    /** Decodes never-decoded bytes at t as code a function can start with; false when they are not (TcSeed.create). */
    boolean decode(Address t) throws Exception {
        if (listing.getInstructionAt(t) != null) return true;
        if (listing.getInstructionContaining(t) != null || !TcOrphans.untypedOrNone(listing, t)) return false;
        for (Reference r : getReferencesTo(t))
            if (r.getReferenceType().isRead() || r.getReferenceType().isWrite()) return false;  // loaded as data
        Data d = listing.getDefinedDataContaining(t);
        if (d != null) clearListing(d.getMinAddress(), d.getMaxAddress());
        disassemble(t);
        Instruction in = listing.getInstructionAt(t);
        if (in == null) return false;
        Instruction[] last = new Instruction[1];
        if (TcPrune.runsIntoNonCode(listing, t, last) != null) {
            clearListing(t, last[0].getMaxAddress());
            return false;
        }
        return true;
    }

    /** Makes t (an instruction) a function entry, splitting the function that holds it. */
    boolean entry(Address t, String rule, String why) throws Exception {
        if (fm.getFunctionAt(t) != null) return false;
        Function old = fm.getFunctionContaining(t);
        Function nf = createFunction(t, null);
        if (nf == null && old != null) {  // Ghidra refused the overlap: take the old one away, make both again
            Address oe = old.getEntryPoint();
            String name = old.getSymbol().getSource() == SourceType.DEFAULT ? null : old.getName();
            fm.removeFunction(oe);
            nf = createFunction(t, null);
            if (createFunction(oe, name) == null) pw.println("# " + rule + "\t" + oe + "\tlost its function at the split\t" + why);
        }
        if (nf == null) {
            pw.println("# " + rule + "\t" + t + "\tno function could be made\t" + why);
            return false;
        }
        pw.println(rule + "\t" + t + "\t" + (old == null ? "new function" : "split from " + old.getEntryPoint()) + "\t" + why);
        return true;
    }

    /** Rule calls. Returns the number of entries made. */
    int callTargets() throws Exception {
        Map<Address, Address> want = new TreeMap<>();
        for (Function f : fm.getFunctions(true)) {
            for (Instruction in : listing.getInstructions(f.getBody(), true)) {
                int w = u16(in.getAddress());
                if (!callOp(in.getAddress())) continue;
                for (Reference r : in.getReferencesFrom()) {
                    Address t = r.getToAddress();
                    if (!r.getReferenceType().isCall() || !t.isMemoryAddress() || fm.getFunctionAt(t) != null) continue;
                    Instruction ti = listing.getInstructionAt(t);
                    if (ti == null || ti.isInDelaySlot() || excluded.contains(t)) continue;
                    want.putIfAbsent(t, in.getAddress());
                }
            }
        }
        int n = 0;
        for (Map.Entry<Address, Address> e : want.entrySet())
            if (entry(e.getKey(), "call", "called at " + e.getValue())) n++;
        return n;
    }

    /** Rule consts. Returns the number of references added. */
    int constTargets() throws Exception {
        int n = 0;
        List<Function> funcs = new ArrayList<>();
        for (Function f : fm.getFunctions(true)) funcs.add(f);
        for (Function f0 : funcs) {
            if (fm.getFunctionAt(f0.getEntryPoint()) == null) continue;  // removed in a split this round
            List<Instruction> open = new ArrayList<>();
            for (Instruction in : listing.getInstructions(f0.getBody(), true)) {
                int w = u16(in.getAddress());
                if ((w & 0xf0ff) != 0x400b && (w & 0xf0ff) != 0x402b) continue;  // jsr @rN, jmp @rN
                boolean resolved = false;
                for (Reference r : in.getReferencesFrom())
                    resolved |= r.getReferenceType().isFlow() && mem.contains(r.getToAddress());
                if (!resolved) open.add(in);
            }
            for (Instruction in : open) {
                Function f = fm.getFunctionContaining(in.getAddress());
                if (f == null) continue;
                int w = u16(in.getAddress());
                boolean call = (w & 0xf0ff) == 0x400b;
                Long v = value(f, in, (w >> 8) & 0xf, BACK);
                if (v == null) continue;
                long tv = fold(v);
                Address t = toAddr(tv);
                if ((tv & 1) != 0 || !image(tv) || excluded.contains(t)) continue;
                if (!decode(t)) {
                    pw.println("# const\t" + in.getAddress() + "\ttarget " + t + " is no code\t" + String.format("%08x", v));
                    excluded.add(t);
                    continue;
                }
                if (listing.getInstructionAt(t).isInDelaySlot()) continue;
                Function g = fm.getFunctionContaining(t);
                RefType type;
                if (call) type = RefType.COMPUTED_CALL;  // callTargets makes the entry if it is inside a function
                else if (g != null && !g.getEntryPoint().equals(t)) type = RefType.COMPUTED_JUMP;
                else type = RefType.COMPUTED_CALL_TERMINATOR;
                if (g == null && !entry(t, "const", "target of " + in.getAddress())) continue;
                for (Reference r : in.getReferencesFrom())
                    if (r.getReferenceType().isFlow() && !mem.contains(r.getToAddress())) rm.delete(r);
                rm.addMemoryReference(in.getAddress(), t, type, SourceType.ANALYSIS, 0);
                pw.println("const\t" + in.getAddress() + "\t" + type.getName() + " " + t + "\t" + String.format("%08x", v));
                n++;
            }
        }
        return n;
    }

    boolean callOp(Address a) throws Exception {
        return (u16(a) & 0xf0ff) == 0x400b || u16(a) >> 12 == 0xb || (u16(a) & 0xf0ff) == 0x0003;  // jsr, bsr, bsrf
    }

    /** Rule fall-ins. Returns the number of entries removed. */
    int fallIns() throws Exception {
        Map<Address, Function> merge = new LinkedHashMap<>();
        for (Function g : fm.getFunctions(true)) {
            Address x = g.getEntryPoint();
            if (keep.contains(x) || currentProgram.getSymbolTable().isExternalEntryPoint(x)) continue;
            boolean called = false;
            for (Reference r : getReferencesTo(x))
                called |= r.getReferenceType().isFlow() && listing.getInstructionAt(r.getFromAddress()) != null
                    && callOp(r.getFromAddress());
            Instruction prev = listing.getInstructionBefore(x), first = listing.getInstructionAt(x);
            if (called || prev == null || first == null || !prev.getMaxAddress().next().equals(x)) continue;
            Function f = fm.getFunctionContaining(prev.getAddress());
            if (f == null || f == g || merge.containsKey(f.getEntryPoint()) || merge.containsValue(g)) continue;
            if (!first.isInDelaySlot()) {
                if (!x.equals(prev.getFallThrough())) continue;
                if (prev.isInDelaySlot()) {
                    Instruction br = listing.getInstructionBefore(prev.getAddress());
                    if (br == null || br.getFallThrough() == null) continue;
                }
                if (!TcOrphans.popsUnpushed(currentProgram, g)) continue;
            }
            if (TcJumpIn.loopsBack(currentProgram, f, g)) continue;  // a loop's head and its test: TcJumpIn's
            merge.put(x, f);
        }
        Map<Function, AddressSet> had = new HashMap<>();
        for (Map.Entry<Address, Function> m : merge.entrySet())
            had.computeIfAbsent(m.getValue(), f -> new AddressSet(f.getBody())).add(fm.getFunctionAt(m.getKey()).getBody());
        for (Map.Entry<Address, Function> m : merge.entrySet()) {
            Address x = m.getKey();
            StringBuilder refs = new StringBuilder();
            for (Reference r : getReferencesTo(x)) {
                refs.append(r.getReferenceType().getName()).append('@').append(r.getFromAddress()).append(' ');
                Instruction in = listing.getInstructionAt(r.getFromAddress());
                if (in == null || !r.getReferenceType().isFlow()) continue;
                if (in.getFlowOverride() != FlowOverride.NONE) in.setFlowOverride(FlowOverride.NONE);
                if ((u16(in.getAddress()) & 0xf0ff) != 0x402b || r.getReferenceType() == RefType.COMPUTED_JUMP) continue;
                rm.delete(r);
                rm.addMemoryReference(r.getFromAddress(), x, RefType.COMPUTED_JUMP, SourceType.ANALYSIS, r.getOperandIndex());
            }
            fm.removeFunction(x);
            pw.println("fall-in\t" + x + "\tjoined " + m.getValue().getEntryPoint() + "\t"
                + (refs.length() == 0 ? "none" : refs.toString().trim()));
        }
        for (Function f : new LinkedHashSet<>(merge.values())) {
            CreateFunctionCmd.fixupFunctionBody(currentProgram, f, monitor);
            AddressSet lost = had.get(f).subtract(f.getBody());  // as TcJumpIn: no code is left in no function
            List<Function> holders = new ArrayList<>();
            fm.getFunctionsOverlapping(lost).forEachRemaining(holders::add);
            for (Function o : holders) lost = lost.subtract(o.getBody());
            if (!lost.isEmpty()) f.setBody(f.getBody().union(lost));
        }
        return merge.size();
    }

    /** True when a prologue push comes within the first instructions at t, before any branch. */
    boolean prologueNear(Address t) {
        Instruction in = listing.getInstructionAt(t);
        for (int i = 0; i < 4 && in != null; i++, in = in.getNext()) {
            if (TcOrphans.prologue(in)) return true;
            if (in.getFlowType() != RefType.FALL_THROUGH) return false;
        }
        return false;
    }

    /** Rule free. Returns the number of targets placed. */
    int freeTargets() throws Exception {
        Map<Address, TreeMap<Address, Function>> reach = new TreeMap<>();  // free target -> entry -> function reaching it
        for (Function f : fm.getFunctions(true)) {
            for (Instruction in : listing.getInstructions(f.getBody(), true)) {
                List<Address> to = new ArrayList<>(Arrays.asList(in.getFlows()));
                for (Reference r : in.getReferencesFrom())
                    if (r.getReferenceType().isJump()) to.add(r.getToAddress());
                if (callOp(in.getAddress())) to.clear();  // a call's target is rule calls'
                if (in.getFallThrough() != null && !in.isInDelaySlot()) to.add(in.getFallThrough());
                for (Address t : to) {
                    Instruction ti = t.isMemoryAddress() ? listing.getInstructionAt(t) : null;
                    if (ti == null || ti.isInDelaySlot() || fm.getFunctionContaining(t) != null || excluded.contains(t)) continue;
                    reach.computeIfAbsent(t, k -> new TreeMap<>()).put(f.getEntryPoint(), f);
                }
            }
        }
        int n = 0;
        List<Address> order = new ArrayList<>(reach.keySet());  // nearest to its function first: its flow takes the rest
        order.sort(Comparator.comparingLong(t -> reach.get(t).floorKey(t) == null ? Long.MAX_VALUE : t.subtract(reach.get(t).floorKey(t))));
        for (Address t : order) {
            Map.Entry<Address, TreeMap<Address, Function>> e = Map.entry(t, reach.get(t));
            if (fm.getFunctionContaining(t) != null) continue;  // an earlier target's flow took it
            if (prologueNear(t)) {
                if (entry(t, "free", "branched to from " + e.getValue().firstKey())) n++;
                continue;
            }
            Map.Entry<Address, Function> below = e.getValue().floorEntry(t);
            Function f = below != null ? below.getValue() : e.getValue().firstEntry().getValue();
            if (!CreateFunctionCmd.fixupFunctionBody(currentProgram, f, monitor) || !f.getBody().contains(t)) {
                pw.println("# free\t" + t + "\tdid not join " + f.getEntryPoint() + "\t-");
                excluded.add(t);
                continue;
            }
            pw.println("free\t" + t + "\tjoined " + f.getEntryPoint() + "\treached from " + e.getValue().keySet());
            n++;
        }
        return n;
    }

    @Override
    public void run() throws Exception {
        mem = currentProgram.getMemory();
        listing = currentProgram.getListing();
        fm = currentProgram.getFunctionManager();
        rm = currentProgram.getReferenceManager();
        if (getScriptArgs().length > 1) {
            for (String line : java.nio.file.Files.readAllLines(java.nio.file.Paths.get(getScriptArgs()[1]))) {
                String[] p = line.trim().split("\\s+");
                if (p.length == 2 && (p[0].equals("data") || p[0].equals("not_entry")))
                    excluded.add(toAddr(Long.parseLong(p[1], 16)));
                if (p.length == 2 && p[0].equals("entry")) keep.add(toAddr(Long.parseLong(p[1], 16)));
            }
        }
        int calls = 0, consts = 0, joined = 0, free = 0;
        try (PrintWriter out = new PrintWriter(new OutputStreamWriter(new FileOutputStream(getScriptArgs()[0]), "UTF-8"))) {
            pw = out;
            for (int round = 0; round < 12; round++) {
                int c = constTargets(), k = callTargets(), j = fallIns(), fr = freeTargets();
                consts += c;
                calls += k;
                joined += j;
                free += fr;
                if (c + k + j + fr == 0) break;
            }
        }
        println("TcEntries: " + calls + " call target(s) made entries, " + consts + " constant jump/call target(s) resolved, "
            + joined + " fall-in fragment(s) joined, " + free + " free branch target(s) placed");
    }
}
