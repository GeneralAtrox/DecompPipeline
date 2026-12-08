// Cap mode: a function no vector of which ends is compared at a call count instead (for TcVectors). Not a script.
//
// A task's main loop, or a loop only its mocked callees end, never returns in the oracle: every vector ran to
// TcOracle.CALL_LIMIT (or the step limit) and was invalid, so the function could not be tested at all. In cap mode a
// run ends when its call number CALLS has been made and mocked (TcOracle.capAt), and everything observable up to
// there is its result, exactly as at a halt (TcExit): the ordered calls with their arguments, the memory written so
// far, the registers the harness compares. expected.txt says `HALT CAP n`, the vector carries line `c n`, and the C
// runners end the run at the return of their n-th tc_call (tc_cap.h). Both sides stop at the same event: a call is
// the one point where the C must have done all the original has done (the judge already compares every call in order),
// so the comparison at the cap is exact. A function that returns earlier is a normal vector, compared as ever.
//
// Only calls can be a cap. The original's instruction count has no counterpart in C, and stores are no events either
// (a compiler may merge or reorder them between two calls). So a run at the step limit is capped at the last call it
// made inside the limit; one that makes no call before its endless loop stays untestable (a wait loop: TcSpin).
//
// pass: run only when every other pass left a set short of TcFacts.minValid or out of time, so a function they serve
// keeps its vectors byte for byte. Kept when both sets then reach minValid; TcPrepare reports "cap_vectors" and the
// checker's verdict for such a harness is "PASS at cap", never PASS (core/compare.PASS_AT_CAP).
// CALLS is TcOracle.RETS at its default: every scripted call result has been used at the cap.
import java.util.*;

final class TcCap {
    static final int CALLS = 256;

    private TcCap() {
    }

    static void pass(TcVectors t, TcBase.Proto proto, List<Long> globals, List<String> hints, long seed, int ndev,
                     int nhidden) {
        int dev = Math.min(t.facts.minValid, ndev), hidden = Math.min(t.facts.minValid, nhidden);
        if (t.outside >= 0 || t.facts.minValid <= 0 || (!t.outOfTime && t.valid[0] >= dev && t.valid[1] >= hidden)) return;
        TcRescue best = TcRescue.take(t);
        long seconds = t.facts.oracleRescueS > 0 ? t.facts.oracleRescueS : t.facts.oracleBudgetS;
        t.workEnd = seconds > 0 ? t.work() + TcBudget.of(t.facts, seconds) : 0;
        t.stepLimit = TcBase.STEP_LIMIT / 10;  // a run at the step limit is run twice (run)
        t.cap = true;
        t.makeSets(proto, globals, hints, seed, ndev, nhidden, true);
        t.cap = false;
        t.stepLimit = TcBase.STEP_LIMIT;
        t.workEnd = 0;
        if (t.outside < 0 && (t.outOfTime || t.valid[0] < dev || t.valid[1] < hidden)) {
            best.restore(t);  // no better: the function is refused as before
            t.capAt = -1;
            return;
        }
        t.rescued = true;
        t.capNote = null;
        t.capAt = CALLS;  // the later passes' runs (TcReach, TcBoundPass) end at the same cap
    }

    // One vector's run in a cap pass: with the cap at CALLS; a run that still ends at the step limit after some call
    // is run again with the cap at its last call. Outside a cap pass: TcVectors.runRepaired, unchanged.
    static TcOracle.Result run(TcVectors t, TcInputs.Vec[] box, Random h, List<Long> consts, boolean rescue, int[] nrep) {
        if (t.cap) t.capAt = CALLS;
        TcOracle.Result r = t.runRepaired(box, h, consts, rescue, nrep);
        if (!t.cap || r.ok || !r.stepLimited || r.calls.isEmpty()) return r;
        t.capAt = r.calls.size();
        r = t.runOracle(box[0]);
        if (r.ok && !t.patchesInRam(box[0])) {
            r.ok = false;
            r.reason = "input patches memory outside RAM";
        }
        return r;
    }

    // vectors.txt line c of a capped vector, and expected.txt's HALT line of a halted one.
    static String vec(TcOracle.Result r) {
        return r.cap > 0 ? "c " + r.cap + "\n" : "";
    }

    static String halt(TcOracle.Result r) {
        return r.cap > 0 ? "HALT CAP " + r.cap + "\n" : r.spun ? "HALT SPIN\n" : "HALT\n";
    }

    // oracle_summary.json: the vectors compared at a cap (none: nothing).
    static String summary(TcVectors t) {
        int n = 0;
        for (int i = t.eout.indexOf("\nHALT CAP "); i >= 0; i = t.eout.indexOf("\nHALT CAP ", i + 1)) n++;
        return n > 0 ? "\"cap_vectors\":" + n + ",\"cap_calls\":" + CALLS + "," : "";
    }
}
