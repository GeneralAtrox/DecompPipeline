// Readies chosen function entries for TcOverride (tools/data_funcs.py --add and --auto): an entry address that lies
// under data of an undefined type (Ghidra's guess from a reference, which TcEntryCheck does not count as data) has
// that data cleared and is disassembled, so the next catalog run's TcOverride can make the function. Hydro Thunder
// 8c02ef80: the literal pool word 8c02ef7c of 8c02ef24 was typed undefined8 by a `mova`, over the next function's
// first instruction; TcOverride's disassemble did nothing and createFunction failed, so every catalog run failed.
// Typed data (a string, a pointer) is left alone: TcEntryCheck calls it "data" and --add refuses it. Not an oracle
// script (it lives outside the target's ghidra_scripts, so no harness stamp depends on it).
// Nearest existing: TcEntryCheck.java - read-only by design (its verdicts only); TcOverride.java - an oracle-folder
// script, so changing it would move every Dreamcast and Saturn harness stamp.
//
// Script args: 0 input file, one hex address per line. Prints one line per address it changed.
//@category DecompPipeline
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.data.Undefined;
import ghidra.program.model.listing.*;
import java.nio.file.*;

public class TcEntryClear extends GhidraScript {
    @Override
    public void run() throws Exception {
        Listing listing = currentProgram.getListing();
        int n = 0;
        for (String line : Files.readAllLines(Paths.get(getScriptArgs()[0]))) {
            String s = line.trim();
            if (s.isEmpty() || s.startsWith("#")) continue;
            Address x = toAddr(Long.parseLong(s, 16));
            if (listing.getInstructionAt(x) != null) continue;
            Data d = listing.getDataContaining(x);
            if (d == null || !Undefined.isUndefined(d.getDataType())) continue;
            Address lo = d.getMinAddress(), hi = d.getMaxAddress();
            clearListing(lo, hi);
            boolean ok = disassemble(x);
            println("TcEntryClear: " + s + " was under " + d.getDataType().getName() + " " + lo + ".." + hi
                    + (ok ? "; cleared and disassembled" : "; cleared, does not disassemble"));
            n++;
        }
        println("TcEntryClear: " + n + " entr(ies) cleared of undefined data");
    }
}
