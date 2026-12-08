// The census run to its fixed point. The catalog fixups (core/catalog_fixups.py) are separate scripts in a fixed order,
// and each acts on what the others make. TcDead and TcRuns start from the ends of the functions that exist when they
// run; TcOrphans and TcEntries, after them, make more functions (table entries, constant `jmp @rN` targets), whose
// ends are new starts, and the dead functions found there hold jumps TcEntries resolves in turn. One pass in that
// order therefore stopped part way, and how far depended on how often the census had been run on the project: after
// setup a `decomp.py catalog` added 616 functions to PenPen (450 TcDead, 164 TcRuns) and 25 to Dynamite Cop, the next
// one 46 and 3, and only the third changed nothing (laptop2, 2026-12-05).
// This script runs the whole list, in its order, round after round, until a round ends in the state it began in: the
// same function entries and bodies, the same decoded code, the same number of references. That state is the census.
// A run on a project already there changes nothing, and every project of one binary reaches the same one from setup.
// The bound (arg 2) is a fault, never a result: the script then names the scripts that still changed the program in
// the last round and throws, and core/catalog_fixups.require_settled refuses the catalog.
// Ghidra's analysis of what a script changed runs right after that script, inside the round. `decomp.py setup` runs
// with analysis on, and Ghidra used to analyse the whole list's changes once the list had ended: the functions and
// references it made then (Dynamite Cop: 4 functions) were met by no fixup until the next `decomp.py catalog`.
// TcSeed is on the list of a project with "seed_functions": run after the fixups it found 23 more functions in
// Dynamite Cop (the gaps after functions the fixups had made), so `decomp.py seed` changed a finished census.
// A quiet round may still hold work that cancels out inside it (one script makes what a later one removes): the
// first line names those scripts as "churn". It is the same every run, so it is no fault, but it is waste to remove.
//
// Script args: 0 the list file, one line per script: kind, output file ("-" for none), script, its arguments (tabs
// between them); kind "log" for an output that lists what that run changed (the rounds are joined, so the file lists
// every change of the census), "report" for one that lists what stands (the last round's is kept). 1 the output file:
// first line "# census settled in N rounds" (N counts the last, quiet round) or "# census NOT settled in N rounds:
// ...", then one line per script and round that changed anything (round, script, entries made, removed, bodies
// changed, code bytes decoded, cleared, references added less deleted) and under it the entries ("+", "-", "~").
// 2 the bound on rounds. Runs on the master in place of the list, before TcBodyCheck and TcCatalog.
//@category DecompPipeline
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.ReferenceManager;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

public class TcCensus extends GhidraScript {
    static class Step {
        String kind, out, script;
        String[] args;
        final List<String> log = new ArrayList<>();  // kind "log": the lines of every round so far
        final Set<String> seen = new HashSet<>();
    }

    /** What the fixups can change: every function's body, the decoded code and the number of references. */
    static class State {
        final Map<Address, String> bodies = new TreeMap<>();
        final AddressSet code = new AddressSet();
        long from, to;

        boolean same(State o) {
            return bodies.equals(o.bodies) && code.equals(o.code) && from == o.from && to == o.to;
        }
    }

    State state() {
        State s = new State();
        for (Function f : currentProgram.getFunctionManager().getFunctions(true))
            s.bodies.put(f.getEntryPoint(), f.getBody().toString());
        Address lo = null, hi = null;
        for (Instruction in : currentProgram.getListing().getInstructions(true)) {
            if (hi != null && hi.next() != null && hi.next().equals(in.getMinAddress())) {
                hi = in.getMaxAddress();
                continue;
            }
            if (lo != null) s.code.add(lo, hi);
            lo = in.getMinAddress();
            hi = in.getMaxAddress();
        }
        if (lo != null) s.code.add(lo, hi);
        ReferenceManager rm = currentProgram.getReferenceManager();
        s.from = rm.getReferenceSourceCount();
        s.to = rm.getReferenceDestinationCount();
        return s;
    }

    /** The lines of what `step` changed between a and b in `round`, empty when nothing. */
    List<String> changes(int round, Step step, State a, State b) {
        List<String> out = new ArrayList<>();
        if (a.same(b)) return out;
        List<String> made = new ArrayList<>(), gone = new ArrayList<>(), moved = new ArrayList<>();
        for (Map.Entry<Address, String> e : b.bodies.entrySet()) {
            String was = a.bodies.get(e.getKey());
            if (was == null) made.add("+\t" + e.getKey());
            else if (!was.equals(e.getValue())) moved.add("~\t" + e.getKey());
        }
        for (Address e : a.bodies.keySet()) if (!b.bodies.containsKey(e)) gone.add("-\t" + e);
        out.add(round + "\t" + step.script + "\t" + made.size() + "\t" + gone.size() + "\t" + moved.size() + "\t"
            + b.code.subtract(a.code).getNumAddresses() + "\t" + a.code.subtract(b.code).getNumAddresses() + "\t"
            + (b.from - a.from));
        out.addAll(made);
        out.addAll(gone);
        out.addAll(moved);
        return out;
    }

    List<Step> steps(String file) throws Exception {
        List<Step> out = new ArrayList<>();
        for (String line : Files.readAllLines(Paths.get(file), StandardCharsets.UTF_8)) {
            String[] p = line.split("\t", -1);
            if (p.length < 3) continue;
            Step s = new Step();
            s.kind = p[0];
            s.out = p[1];
            s.script = p[2];
            s.args = Arrays.copyOfRange(p, 3, p.length);
            out.add(s);
        }
        return out;
    }

    /** Keeps what the script wrote this round: a later round's lines follow the earlier ones, a repeated line once. */
    void keep(Step s, int round) throws Exception {
        if (!s.kind.equals("log") || !Files.exists(Paths.get(s.out))) return;
        List<String> fresh = new ArrayList<>();
        for (String line : Files.readAllLines(Paths.get(s.out), StandardCharsets.UTF_8))
            if (s.seen.add(line)) fresh.add(line);
        if (round > 1 && !fresh.isEmpty()) s.log.add("# census round " + round);
        s.log.addAll(fresh);
        Files.write(Paths.get(s.out), s.log, StandardCharsets.UTF_8);
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        List<Step> steps = steps(args[0]);
        int bound = Integer.parseInt(args[2]);
        List<String> rows = new ArrayList<>();
        Set<String> busy = new LinkedHashSet<>();  // the scripts that changed the program in the last round
        String head = null;
        State now = state();
        for (int round = 1; round <= bound && head == null; round++) {
            State began = now;
            busy.clear();
            for (Step s : steps) {
                try {
                    runScript(s.script, s.args);
                } catch (Exception e) {
                    head = "# census NOT settled in " + round + " rounds: " + s.script + " failed: " + e;
                    break;
                }
                keep(s, round);
                analyzeChanges(currentProgram);  // Ghidra's own answer to the script's changes belongs to the round
                State next = state();
                List<String> ch = changes(round, s, now, next);
                if (!ch.isEmpty()) busy.add(s.script.replace(".java", ""));
                rows.addAll(ch);
                now = next;
            }
            if (head == null && now.same(began))
                head = "# census settled in " + round + " rounds" + (busy.isEmpty() ? "" : " (churn: " + String.join(", ", busy) + ")");
        }
        if (head == null)
            head = "# census NOT settled in " + bound + " rounds: the last round still changed the program ("
                + String.join(", ", busy) + ")";
        List<String> out = new ArrayList<>();
        out.add(head);
        out.add("# round\tscript\tentries made\tremoved\tbodies changed\tcode bytes decoded\tcleared\treferences");
        out.addAll(rows);
        Files.write(Paths.get(args[1]), out, StandardCharsets.UTF_8);
        println("TcCensus: " + head.substring(2));
        if (head.contains("NOT settled")) throw new IllegalStateException(head.substring(2));
    }
}
