// Switch cases the census made functions of their own, joined back to the function that dispatches to them
// (TcSwitch.absorb). A `braf` table's targets are offsets from the dispatch, so they are that function's code; but
// when analysis resolved one case, TcOrphans made it a function (a computed reference is an entry reason), the cases
// after it followed (TcDead: a clean boundary), the shared epilogue the cases branch to did too, and Ghidra then
// overrode every jump into those entries as a call-return. TcSwitch, seeing function entries, left them as tail calls,
// and the oracle mocked each as a callee returning through the PR an earlier bsr left: an endless loop of calls, so no
// translation of the dispatcher could pass and it stayed a stub (an overlay's per-frame dispatcher, 2026-12-10).
// A piece: a function at a braf case target, not starting with a prologue, every reference to its entry from the
// dispatch, the dispatching function or another piece. Each piece's function is removed, the call-return overrides
// and call references into the pieces become jumps again, and TcSwitch.absorb takes the now free code into the body.
// A jmp table (absolute addresses) is left alone: its targets can be real functions (a virtual dispatch).
// Not a script itself; used by TcSwitch.
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.*;
import java.util.*;

final class TcSwitchFn {
    private TcSwitchFn() {
    }

    /** The pieces among t's case targets (class comment), in table order. */
    static Set<Function> pieces(TcSwitch s, TcSwitch.Table t) {
        Set<Function> cand = new LinkedHashSet<>();
        if (!t.kind.startsWith("braf")) return cand;
        for (long tg : t.targets) {
            Function g = s.fm.getFunctionAt(s.toAddr(tg));
            if (g != null && !g.equals(t.fn)) cand.add(g);
        }
        boolean changed = true;
        while (changed) {
            changed = false;
            for (Iterator<Function> it = cand.iterator(); it.hasNext();) {
                if (!local(s, it.next(), t, cand)) {
                    it.remove();
                    changed = true;
                }
            }
        }
        return cand;
    }

    static boolean local(TcSwitch s, Function g, TcSwitch.Table t, Set<Function> cand) {
        Instruction first = s.listing.getInstructionAt(g.getEntryPoint());
        if (first == null || TcOrphans.prologue(first)) return false;
        for (Reference r : s.getReferencesTo(g.getEntryPoint())) {
            Address from = r.getFromAddress();
            if (from.equals(t.jump.getAddress()) || t.fn.getBody().contains(from)) continue;
            Function h = s.getFunctionContaining(from);
            if (h == null || !cand.contains(h)) return false;
        }
        return true;
    }

    /** Removes the pieces' functions and turns the transfers into them back into jumps; the number removed. */
    static int join(TcSwitch s, TcSwitch.Table t) throws Exception {
        Set<Function> ps = pieces(s, t);
        if (ps.isEmpty()) return 0;
        AddressSet group = new AddressSet(t.fn.getBody());
        Set<Address> entries = new HashSet<>();
        for (Function g : ps) {
            group.add(g.getBody());
            entries.add(g.getEntryPoint());
        }
        for (Function g : ps) s.fm.removeFunction(g.getEntryPoint());
        ReferenceManager rm = s.getCurrentProgram().getReferenceManager();
        for (Instruction in : s.listing.getInstructions(group, true)) {
            List<Reference> into = new ArrayList<>();
            for (Reference r : in.getReferencesFrom()) if (entries.contains(r.getToAddress())) into.add(r);
            if (into.isEmpty()) continue;
            if (in.getFlowOverride() == FlowOverride.CALL_RETURN) in.setFlowOverride(FlowOverride.NONE);
            FlowType ft = in.getFlowType();
            RefType jump = ft.isComputed() ? RefType.COMPUTED_JUMP : ft.isConditional() ? RefType.CONDITIONAL_JUMP
                : RefType.UNCONDITIONAL_JUMP;
            for (Reference r : into) {
                if (!r.getReferenceType().isCall()) continue;
                rm.delete(r);
                rm.addMemoryReference(in.getAddress(), r.getToAddress(), jump, SourceType.ANALYSIS, r.getOperandIndex());
            }
        }
        s.println("TcSwitch: " + t.jump.getAddress() + " joined " + ps.size() + " case function(s) to " + t.fn.getEntryPoint());
        return ps.size();
    }
}
