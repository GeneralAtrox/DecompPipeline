// Soft seeds from a matching symbol file (tools/symbol_seeds.py): a function at each code symbol's address that the
// census did not find, where Ghidra can make one cleanly. Never aborts the run: a seed that conflicts is skipped and
// its reason written. Not an oracle script (it lives outside the targets' ghidra_scripts, so no harness stamp depends
// on it); it runs only in a workspace whose project.json "symbol_set" names a set that passed the match test.
//
// Script args: 0 the names file (disc/symbol_names.tsv: "addr<TAB>name", P1 hex); 1 output path; 2 (optional) the
// catalog overrides file (state/catalog_overrides.txt): a "data" or "not_entry" address is never seeded.
// Output, one line per symbol not already a function's entry: "addr<TAB>name<TAB>added<TAB>body bytes" or
// "addr<TAB>name<TAB>skipped<TAB>reason". A seed is skipped when its address is outside the loaded image, inside
// another function's body, inside an instruction, defined as data, listed as data/not_entry, does not decode, decodes
// into a bad instruction (the decode is undone), or Ghidra makes no function there (likewise undone).
//@category DecompPipeline
import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.mem.*;
import java.io.*;
import java.nio.file.*;
import java.util.*;

public class TcSymSeed extends GhidraScript {
    private Listing listing;
    private FunctionManager fm;
    private BookmarkManager bm;

    /** Undo a seed's own disassembly (and the error marks it left) when the seed is refused. */
    private void undo(AddressSetView got) throws Exception {
        if (got == null || got.isEmpty()) return;
        for (AddressRange r : got) clearListing(r.getMinAddress(), r.getMaxAddress());
        List<Bookmark> marks = new ArrayList<>();
        bm.getBookmarksIterator(BookmarkType.ERROR).forEachRemaining(marks::add);
        for (Bookmark b : marks) if (got.contains(b.getAddress())) bm.removeBookmark(b);
    }

    /** The first error mark (a bad decode) inside got, or null. */
    private Address badMark(AddressSetView got) {
        Iterator<Bookmark> it = bm.getBookmarksIterator(BookmarkType.ERROR);
        while (it.hasNext()) {
            Address at = it.next().getAddress();
            if (got.contains(at)) return at;
        }
        return null;
    }

    /** Why the seed at a cannot be made (null: made); body[0] gets the new function's size. */
    private String seed(Address a, Set<Address> excluded, long[] body) throws Exception {
        MemoryBlock blk = currentProgram.getMemory().getBlock(a);
        if (blk == null || !blk.isInitialized()) return "outside the loaded image";
        if (excluded.contains(a)) return "catalog_overrides lists it as data or not an entry";
        Function owner = fm.getFunctionContaining(a);
        if (owner != null) return "inside the body of the function at " + owner.getEntryPoint();
        Instruction in = listing.getInstructionContaining(a);
        if (in != null && !in.getMinAddress().equals(a)) return "inside the instruction at " + in.getMinAddress();
        Data d = listing.getDefinedDataContaining(a);
        if (d != null && d.isDefined()) return "defined as data (" + d.getDataType().getName() + " at " + d.getMinAddress() + ")";
        AddressSetView got = null;
        if (in == null) {
            DisassembleCommand cmd = new DisassembleCommand(a, null, true);
            cmd.applyTo(currentProgram, monitor);
            got = cmd.getDisassembledAddressSet();
            if (listing.getInstructionAt(a) == null) {
                undo(got);
                return "does not decode as code";
            }
            Address bad = got == null ? null : badMark(got);
            if (bad != null) {
                undo(got);
                return "its code runs into a bad instruction at " + bad;
            }
        }
        Function f;
        try {
            f = createFunction(a, null);
        } catch (Exception e) {
            f = null;
        }
        if (f == null) {
            undo(got);
            return "Ghidra makes no function there";
        }
        body[0] = f.getBody().getNumAddresses();
        return null;
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        listing = currentProgram.getListing();
        fm = currentProgram.getFunctionManager();
        bm = currentProgram.getBookmarkManager();
        Set<Address> excluded = new HashSet<>();
        if (args.length > 2 && Files.exists(Paths.get(args[2]))) {
            for (String line : Files.readAllLines(Paths.get(args[2]))) {
                String[] p = line.trim().split("\\s+");
                if (p.length == 2 && (p[0].equals("data") || p[0].equals("not_entry")))
                    excluded.add(toAddr(Long.parseUnsignedLong(p[1], 16)));
            }
        }
        int added = 0, skipped = 0, present = 0;
        try (PrintWriter pw = new PrintWriter(new OutputStreamWriter(new FileOutputStream(args[1]), "UTF-8"))) {
            for (String line : Files.readAllLines(Paths.get(args[0]))) {
                String[] p = line.split("\t");
                if (p.length < 2 || p[0].isEmpty()) continue;
                Address a = toAddr(Long.parseUnsignedLong(p[0], 16));
                if (fm.getFunctionAt(a) != null) {
                    present++;
                    continue;
                }
                long[] body = {0};
                String why;
                try {
                    why = seed(a, excluded, body);
                } catch (Exception e) {  // soft: one seed's failure never stops the run
                    why = "error: " + e.getClass().getSimpleName() + ": " + String.valueOf(e.getMessage()).replace('\t', ' ').replace('\n', ' ');
                }
                if (why == null) {
                    pw.println(p[0] + "\t" + p[1] + "\tadded\t" + body[0]);
                    added++;
                } else {
                    pw.println(p[0] + "\t" + p[1] + "\tskipped\t" + why);
                    skipped++;
                }
            }
        }
        if (added > 0) analyzeChanges(currentProgram);
        println("TcSymSeed: " + added + " function(s) added from symbols, " + skipped + " skipped, " + present
                + " already functions");
    }
}
