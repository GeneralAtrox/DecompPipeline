// The first vector pass's results, set aside while TcVectors makes its rescue pass (TcVectors.makeVectors), and put
// back when the rescue pass is no better. Not a script itself; used by TcVectors.
// overtime: the overtime rescue pass (TcVectors class comment).
import java.util.*;

public class TcRescue {
    StringBuilder vout, eout;
    Map<String, Integer> invalid;
    Set<Integer> covDev, covAll, dirsDev, dirsAll;
    Map<Integer, Integer> blockHits;
    Map<Long, Integer> siteHits;
    List<TcReach.Entry> seeds;
    int[] valid, tried;
    int repaired;
    List<String> examples;
    boolean outOfTime;
    TcAlign align;

    // The overtime rescue: a pass with a tenth of the step limit in which a run hitting it gets its loop counts cut
    // (TcCount), kept when both sets reach the rescue threshold. Its budget is oracleRescueS of work (TcBudget) from
    // its start; when the step-limit fail-fast started it (TcVectors.earlyOvertime), up to the first pass's own budget
    // plus oracleRescueS, so it gets the work the first pass would have spent on runs to the full step limit (Spawn
    // 8c01bde0: 33 of 111 dev tries valid in its old 90 s, and no hidden set).
    static void overtime(TcVectors t, TcBase.Proto proto, List<Long> globals, List<String> hints, long seed, int ndev,
                         int nhidden) {
        if (t.facts.oracleRescueS <= 0 || t.facts.minValid <= 0) return;
        TcRescue first = take(t);
        long started = t.work();
        t.workEnd = started + TcBudget.of(t.facts, t.facts.oracleRescueS);
        if (t.earlyOvertime && t.facts.oracleBudgetS > 0) {
            t.workEnd = Math.max(t.workEnd, TcBudget.of(t.facts, t.facts.oracleBudgetS + t.facts.oracleRescueS));
        }
        t.stepLimit = TcBase.STEP_LIMIT / 10;
        t.countRepair = true;
        t.makeSets(proto, globals, hints, seed, ndev, nhidden, true);
        t.stepLimit = TcBase.STEP_LIMIT;
        t.countRepair = false;
        t.workEnd = 0;
        if (t.outside < 0 && t.valid[0] >= Math.min(t.facts.minValid, ndev)
            && t.valid[1] >= Math.min(t.facts.minValid, nhidden)) {
            t.outOfTime = false;
            t.rescued = true;
            return;
        }
        t.overtimeNote = String.format("%s; an overtime rescue cutting loop counts (step limit %d) made dev %d of %d,"
            + " hidden %d of %d valid in its budget%s%s", t.earlyOvertime ? "; the first pass stopped early ("
            + t.earlyNote + ")" : "", TcBase.STEP_LIMIT / 10, t.valid[0], t.tried[0], t.valid[1], t.tried[1],
            t.outside >= 0 ? ", then reached code outside the body at " + TcBase.hex(t.outside) : "",
            t.countSites.isEmpty() ? "" : "; no count found for the loop comparing at " + t.countSites);
        t.outside = -1;
        first.restore(t);
        t.outOfTime = true;
    }

    // The wide rescue (TcVectors.wide: TcRepair.capCut and shrink, MAX_REPAIRS_RESCUE repairs a vector): one more
    // rescue pass, only when the first pass and the plain rescue both left a set short of minValid, so a function
    // either serves keeps its vectors byte for byte (a regression sample of 300 had one function whose wider repairs
    // there spent its budget for fewer vectors: Dynamite Cop 8c0b1660). Kept when its smaller set is larger than the
    // better pass's so far; a run reaching code outside the body is kept, as the plain rescue's is, for the refusal.
    static void wide(TcVectors t, TcBase.Proto proto, List<Long> globals, List<String> hints, long seed, int ndev,
                     int nhidden) {
        if (t.outside >= 0 || t.outOfTime || t.facts.minValid <= 0 || (t.valid[0] >= Math.min(t.facts.minValid, ndev)
            && t.valid[1] >= Math.min(t.facts.minValid, nhidden))) return;
        TcRescue best = take(t);
        t.wide = true;
        t.makeSets(proto, globals, hints, seed, ndev, nhidden, true);
        t.wide = false;
        if (t.outside < 0 && (t.outOfTime || Math.min(t.valid[0], t.valid[1]) <= Math.min(best.valid[0], best.valid[1]))) {
            best.restore(t);
        } else {
            t.rescued = true;
        }
    }

    // The extra passes (TcVectors.makeVectors, last; flag TcVectors.extra): dc-cnt's generation (TcRepair chain, gbr and
    // countCut, step-limit count cuts with compared registers first, call-cap count cuts, the dev set's budget share)
    // runs only here. Every earlier pass (first, overtime, rescue, wide, cap) runs with it off, so up to here the
    // vectors, ids and work are join4's byte for byte, and a function whose sets hold the written vectors the checker
    // needs (TcAlign.valid: address-error runs are counted in valid but not written) never gets here. A set still short
    // then gets more tries, in rescue mode: a plain pass, a wide one, then one at a call cap (TcCap: a run ending at
    // CALLS calls is compared there), each only while a set is short, from oracleRescueS of work of its own (TcBudget),
    // under its own seed, with vector ids after every try made. They only append (no take or restore): no set
    // can end with fewer written vectors than join4's passes made, and those stay as written: checked below, an error if
    // broken. A first pass out of time keeps its refusal unless both sets end served. Dynamite Cop 8c0a9050 (27 dev
    // vectors on join4, 15 when the dev set's budget share and the chain repair ran in the plain passes) is why.
    static void extra(TcVectors t, TcBase.Proto proto, List<Long> globals, List<String> hints, long seed, int ndev,
                      int nhidden) {
        int need0 = Math.min(t.facts.minValid, ndev), need1 = Math.min(t.facts.minValid, nhidden);
        int[] before = t.align.valid.clone();
        if (t.outside >= 0 || t.facts.minValid <= 0 || t.facts.oracleRescueS <= 0
            || before[0] >= need0 && before[1] >= need1) return;
        String plain = t.vout.toString();
        boolean late = t.outOfTime;  // join4's refusal for time, kept unless both sets end served
        t.outOfTime = false;
        t.extra = true;
        for (int step = 0; step < 3 && t.outside < 0 && (t.align.valid[0] < need0 || t.align.valid[1] < need1); step++) {
            t.workEnd = t.work() + TcBudget.of(t.facts, t.facts.oracleRescueS);  // each step's own
            t.outOfTime = false;
            int written = t.align.valid[0] + t.align.valid[1];
            boolean full0 = t.align.valid[0] >= need0, full1 = t.align.valid[1] >= need1;
            int want0 = full0 ? t.valid[0] : ndev + (t.tried[0] + 7) / 8;  // 8 tries a wanted vector
            int want1 = full1 ? t.valid[1] : nhidden + (t.tried[1] + 7) / 8;
            Map<Long, Integer> sites = new TreeMap<>(t.siteHits);  // makeSets starts the call-site counts at 0
            t.idBase = t.tried[0] + t.tried[1];  // every id written so far is below the tries made
            t.wide = step == 1;
            t.cap = step == 2;  // TcCap.run: runs end at the cap, a tenth of the step limit
            t.stepLimit = step == 2 ? TcBase.STEP_LIMIT / 10 : TcBase.STEP_LIMIT;
            t.makeSets(proto, globals, hints, seed ^ (0x7f4a7c159e3779b9L * (step + 1)), want0, want1, true);
            for (Map.Entry<Long, Integer> e : sites.entrySet()) t.siteHits.merge(e.getKey(), e.getValue(), Integer::sum);
            if (step == 2) t.capAt = t.align.valid[0] + t.align.valid[1] > written ? TcCap.CALLS : -1;  // later passes too
        }
        t.extra = t.wide = t.cap = false;
        t.stepLimit = TcBase.STEP_LIMIT;
        t.outOfTime = late && (t.align.valid[0] < need0 || t.align.valid[1] < need1);  // the extra budget's end is no refusal
        t.workEnd = 0;
        t.idBase = 0;
        t.idNext = t.tried[0] + t.tried[1];  // TcAlign.replace's ids go on after these
        t.toppedUp = t.align.valid[0] + t.align.valid[1] - before[0] - before[1];
        if (t.align.valid[0] < before[0] || t.align.valid[1] < before[1] || !t.vout.toString().startsWith(plain)) {
            throw new IllegalStateException("TcRescue.extra: a set lost vectors the join4 passes wrote");
        }
    }

    // Takes t's results and leaves t empty for the next pass.
    static TcRescue take(TcVectors t) {
        TcRescue s = new TcRescue();
        s.vout = t.vout;
        s.eout = t.eout;
        s.invalid = t.invalid;
        s.covDev = t.covDev;
        s.covAll = t.covAll;
        s.dirsDev = t.dirsDev;
        s.dirsAll = t.dirsAll;
        s.blockHits = t.blockHits;
        s.siteHits = t.siteHits;
        s.seeds = t.seeds;
        s.valid = t.valid;
        s.tried = t.tried;
        s.repaired = t.repaired;
        s.examples = t.examples;
        s.outOfTime = t.outOfTime;
        s.align = t.align;
        t.vout = new StringBuilder();
        t.eout = new StringBuilder();
        t.invalid = new TreeMap<>();
        t.covDev = new TreeSet<>();
        t.covAll = new TreeSet<>();
        t.dirsDev = new TreeSet<>();
        t.dirsAll = new TreeSet<>();
        t.blockHits = new TreeMap<>();
        t.siteHits = new TreeMap<>();
        t.seeds = new ArrayList<>();
        t.valid = new int[2];
        t.tried = new int[2];
        t.repaired = 0;
        t.examples = new ArrayList<>();
        t.outOfTime = false;
        t.align = new TcAlign();
        return s;
    }

    // Puts this pass back; the pass set aside keeps up to 3 of its failed tries' examples, marked, after this pass's own
    // (oracle_summary.json "examples": what a rescue or wide pass ran into, for the next repair).
    void restore(TcVectors t) {
        for (int i = 0; i < Math.min(3, t.examples.size()); i++) examples.add("rescue pass: " + t.examples.get(i));
        t.vout = vout;
        t.eout = eout;
        t.invalid = invalid;
        t.covDev = covDev;
        t.covAll = covAll;
        t.dirsDev = dirsDev;
        t.dirsAll = dirsAll;
        t.blockHits = blockHits;
        t.siteHits = siteHits;
        t.seeds = seeds;
        t.valid = valid;
        t.tried = tried;
        t.repaired = repaired;
        t.examples = examples;
        t.outOfTime = outOfTime;
        t.align = align;
    }
}
