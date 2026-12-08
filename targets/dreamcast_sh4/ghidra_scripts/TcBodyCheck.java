// The census's built-in check: every transfer the code of a function makes that leaves its body for something that
// is not a function entry, and every entry that cannot be one. Counted per kind and listed, after all catalog fixups,
// on every catalog run (core/catalog_fixups.py), so a census fault shows at the census and not as a function the
// oracle later cannot test ("executes code outside its body", "jumps outside its body ... not code").
//
// Kinds (F = a fault of the census; I = information, a form the pipeline runs):
//   F entry_noncode     a function whose entry holds no instruction
//   F entry_slot        a function whose entry is the delay slot of the instruction before it
//   F noncode           a branch or fall-through to bytes that are no instruction
//   F mid_instruction   a branch or call into the middle of an instruction
//   F free              a branch or fall-through to code in no function
//   F call_noncode      a call to bytes that are no instruction
//   F call_no_entry     a call to code that is no function entry
//   I slot              a branch to a delay-slot instruction (TcTail.slotEntry runs it)
//   I tail              a branch or fall-through into another function's body (a shared tail, TcTail)
//   I run_on            a fall-through into the next function's entry (TcTail runOn)
//   I open              a jmp @rN / braf rN with no resolved target (a virtual jump, or an unbounded table)
// Calls and jumps to a function entry are what a census is for and are not listed.
//
// Script args: 0 output file: first line "# functions N faults F kind=count ...", then one line per transfer:
// function, from, kind, target. Read-only.
//@category DecompPipeline
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.*;
import java.io.*;
import java.util.*;

public class TcBodyCheck extends GhidraScript {
    static final Set<String> FAULTS = new HashSet<>(Arrays.asList(
        "entry_noncode", "entry_slot", "noncode", "mid_instruction", "free", "call_noncode", "call_no_entry"));

    Listing listing;
    FunctionManager fm;
    final List<String> rows = new ArrayList<>();
    final Map<String, Integer> counts = new TreeMap<>();

    void row(Function f, Address from, String kind, Address to) {
        rows.add(f.getEntryPoint() + "\t" + from + "\t" + kind + "\t" + (to == null ? "-" : to.toString()));
        counts.merge(kind, 1, Integer::sum);
    }

    void transfer(Function f, Instruction in, Address t, boolean call, boolean fall) {
        if (!t.isMemoryAddress() || f.getBody().contains(t)) return;
        Instruction ti = listing.getInstructionAt(t);
        if (ti == null) {
            boolean mid = listing.getInstructionContaining(t) != null;
            if (!mid && !currentProgram.getMemory().contains(t)) return;  // outside the image: the BIOS, a mirror
            row(f, in.getAddress(), mid ? "mid_instruction" : call ? "call_noncode" : "noncode", t);
        } else if (fm.getFunctionAt(t) != null) {
            if (fall) row(f, in.getAddress(), "run_on", t);
        } else if (call) {
            row(f, in.getAddress(), "call_no_entry", t);
        } else if (fm.getFunctionContaining(t) == null) {
            row(f, in.getAddress(), "free", t);
        } else {
            row(f, in.getAddress(), ti.isInDelaySlot() && !fall ? "slot" : "tail", t);
        }
    }

    @Override
    public void run() throws Exception {
        listing = currentProgram.getListing();
        fm = currentProgram.getFunctionManager();
        int functions = 0;
        for (Function f : fm.getFunctions(true)) {
            functions++;
            Instruction first = listing.getInstructionAt(f.getEntryPoint());
            if (first == null) {
                row(f, f.getEntryPoint(), "entry_noncode", null);
                continue;
            }
            if (first.isInDelaySlot()) row(f, f.getEntryPoint(), "entry_slot", null);
            for (Instruction in : listing.getInstructions(f.getBody(), true)) {
                FlowType ft = in.getFlowType();
                Set<Address> seen = new HashSet<>();
                for (Reference r : in.getReferencesFrom()) {
                    RefType t = r.getReferenceType();
                    if (!t.isFlow() || t.isFallthrough() || !seen.add(r.getToAddress())) continue;
                    transfer(f, in, r.getToAddress(), t.isCall() && !t.isTerminal(), false);
                }
                for (Address t : in.getFlows()) if (seen.add(t)) transfer(f, in, t, ft.isCall(), false);
                if (ft.isJump() && ft.isComputed() && seen.isEmpty()) row(f, in.getAddress(), "open", null);
                // the fall-through of the last word of a run of body code (a delay slot's is its branch's)
                Address next = in.getMaxAddress().next();
                if (next != null && !f.getBody().contains(next)) {
                    Instruction owner = in.isInDelaySlot() ? listing.getInstructionBefore(in.getAddress()) : in;
                    if (owner != null && owner.getFallThrough() != null && owner.getDelaySlotDepth() == (owner == in ? 0 : 1))
                        transfer(f, in, next, false, true);
                }
            }
        }
        int faults = 0;
        StringBuilder head = new StringBuilder();
        for (Map.Entry<String, Integer> c : counts.entrySet()) {
            if (FAULTS.contains(c.getKey())) faults += c.getValue();
            head.append(' ').append(c.getKey()).append('=').append(c.getValue());
        }
        try (PrintWriter pw = new PrintWriter(new OutputStreamWriter(new FileOutputStream(getScriptArgs()[0]), "UTF-8"))) {
            pw.println("# functions " + functions + " faults " + faults + head);
            for (String r : rows) pw.println(r);
        }
        println("TcBodyCheck: " + functions + " functions, " + faults + " out-of-body fault(s):" + head);
    }
}
