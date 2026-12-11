// Load a Dreamcast overlay binary into an already-analyzed main-binary Ghidra project (cloned from 1ST_READ.BIN).
// Script arguments: <overlay_file_path> <base_hex>
//  - splits the uninitialized RAM block at [base, base + len), converts it to initialized bytes from overlay_file_path
//    with read/write/execute enabled
//  - pins FPSCR_PR / FPSCR_SZ / FPSCR_FR to 0 across the overlay range (single precision, matching TcSetup)
//  - seeds disassembly at the overlay base address (TcSeed + TcCensus follow in the same headless launch)
//@category DecompPipeline
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.ProgramContext;
import ghidra.program.model.mem.*;
import java.math.BigInteger;
import java.nio.file.Files;
import java.nio.file.Paths;

public class TcOverlay extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 2) {
            throw new IllegalArgumentException("TcOverlay requires <overlay_file_path> <base_hex>");
        }
        byte[] data = Files.readAllBytes(Paths.get(args[0]));
        if (data.length == 0) {
            println("TcOverlay: empty overlay file, nothing to load");
            return;
        }
        long base = Long.parseUnsignedLong(args[1], 16);
        Address lo = toAddr(base);
        Address endIncl = toAddr(base + data.length - 1);
        Address hi = toAddr(base + data.length);

        Memory mem = currentProgram.getMemory();
        MemoryBlock blk = mem.getBlock(lo);
        if (blk == null) {
            throw new IllegalStateException("TcOverlay: no memory block at " + lo);
        }
        if (!blk.getStart().equals(lo)) {
            mem.split(blk, lo);
            blk = mem.getBlock(lo);
        }
        if (blk.getEnd().compareTo(hi) >= 0) {
            mem.split(blk, hi);
            blk = mem.getBlock(lo);
        }
        if (!blk.isInitialized()) {
            blk = mem.convertToInitialized(blk, (byte) 0);
        }
        mem.setBytes(lo, data);
        blk.setRead(true);
        blk.setWrite(true);
        blk.setExecute(true);

        ProgramContext ctx = currentProgram.getProgramContext();
        for (String name : new String[] {"FPSCR_PR", "FPSCR_SZ", "FPSCR_FR"}) {
            Register reg = currentProgram.getRegister(name);
            ctx.setValue(reg, lo, endIncl, BigInteger.ZERO);
        }

        disassemble(lo);
        println("TcOverlay: loaded " + data.length + " bytes at " + lo + ".." + endIncl);
    }
}
