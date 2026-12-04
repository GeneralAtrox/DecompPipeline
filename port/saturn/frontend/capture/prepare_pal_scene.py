"""Prepare the PAL startup model and independently audition the two cockpit sound sequences."""
import struct
from pathlib import Path
from zlib import compress


def read_seed(state):
    """Mednafen/Beetle uncompressed state, 32-byte header followed by named sections."""
    pos = 32
    while pos + 36 <= len(state):
        name = state[pos:pos+32].rstrip(b"\0")
        size, = struct.unpack_from("<I", state, pos + 32)
        pos += 36
        end = pos + size
        if not name or end > len(state):
            break
        if name == b"MAIN":
            while pos < end:
                length = state[pos]
                field = state[pos+1:pos+1+length]
                pos += 1 + length
                length, = struct.unpack_from("<I", state, pos)
                pos += 4
                if field == b"WorkRAMH" and length == 0x100000:
                    data = bytearray(state[pos:pos+length])
                    data[::2], data[1::2] = data[1::2], data[::2]
                    return model(data)
                pos += length
        pos = end
    raise ValueError("Missing initialized PAL scene memory")


def model(ram):
    def words(at, count):
        return struct.unpack_from(f">{count}h", ram, at)

    def longs(at, count):
        return struct.unpack_from(f">{count}i", ram, at)

    if words(0x408bc, 1) != (97,) or longs(0x4174c, 1) != (0x06039a80,):
        raise ValueError("Expected the initialized PAL scene before its first visible update")
    result = bytearray()
    entries = []

    def visit(address, parent):
        node = address - 0x06000000
        index, kind = words(node, 2)
        if len(entries) >= 226 or not 0 <= index < 226:
            raise ValueError("Unexpected PAL scene hierarchy")
        slot = len(entries)
        entries.append(index)
        def table(at):
            return words(at + 2 * index, 1)[0]
        result.extend(struct.pack("<8i", index, parent, kind, longs(node + 20, 1)[0],
                                  table(0x5578c), table(0x55d68), table(0x55f5c), table(0x56150)))
        result.extend(struct.pack("<6i", *longs(node + 24, 6)))
        for base in (0x45d8c, 0x45d8c + 32000):
            result.extend(struct.pack("<12i", *longs(base + index * 128, 12)))
        # The SH-2 projects the first four face vertices and reflects them across Z.
        result.extend(struct.pack("<12i", *longs(0x69fd0 + index * 100 + 4, 12)))
        result.extend(struct.pack("<12i", *longs(0x45d8c + index * 128 + 48, 12)))
        result.extend(struct.pack("<12i", *longs(0x77a90 + index * 76 + 28, 12)))
        result.extend(struct.pack("<8i", *longs(0x45d8c + index * 128 + 96, 8)))
        child_table = longs(node + 68, 1)[0] - 0x06000000
        for child in longs(child_table + 4, longs(child_table, 1)[0]):
            visit(child, slot)

    for root in longs(0x408f4, longs(0x408f0, 1)[0]):
        visit(root, -1)
    if sorted(entries) != list(range(226)):
        raise ValueError("Incomplete startup mesh")
    # Follow target and its resting Y, used by the camera pitch calculation.
    result.extend(struct.pack("<2i", entries.index(words(0x40cec, 1)[0]), longs(0x40cf4, 1)[0]))
    return bytes(result)


def sound_ram_offset(state):
    pos = 32
    while pos + 36 < len(state):
        section = state[pos:pos + 32].rstrip(b"\0")
        length, = struct.unpack_from("<I", state, pos + 32)
        pos += 36
        end = pos + length
        if not section or end > len(state):
            break
        if section == b"SCSP":
            while pos < end:
                n = state[pos]
                key = state[pos + 1:pos + 1 + n]
                pos += 1 + n
                size, = struct.unpack_from("<I", state, pos)
                pos += 4
                if key == b"RAM" and size == 524288:
                    return pos
                pos += size
        pos = end
    raise ValueError("Missing SCSP sound RAM")


def encode_cue(audio):
    import array
    import sys
    pcm = array.array("h")
    pcm.frombytes(b"".join(audio))
    if not any(pcm) or any(abs(v) > 2 for v in pcm[-2048:]):
        raise ValueError("Incomplete PAL panel sound sequence")
    while len(pcm) > 2 and max(abs(pcm[-1]), abs(pcm[-2])) <= 1:
        del pcm[-2:]
    count = len(pcm) // 2
    # Same-channel deltas make the enclosing lossless compression more effective.
    for i in range(len(pcm) - 1, 1, -1):
        pcm[i] = ((pcm[i] - pcm[i - 2] + 32768) & 65535) - 32768
    if sys.byteorder != "little":
        pcm.byteswap()
    return count, pcm.tobytes()


def render_menu_cues(lib, held, audio):
    """Operate the PAL menu in an isolated core and export only its stereo cues."""
    def press(button, frames):
        audio.clear()
        held.add(button)
        lib.retro_run()
        lib.retro_run()
        held.clear()
        for _ in range(frames-2):
            lib.retro_run()
        return audio

    # The region-only disc starts with Play/Pause selected in the centre.
    move = encode_cue(press(7, 100))
    press(5, 100)
    opened = encode_cue(press(0, 150))
    # The alternate panel opens with Time Display selected in the centre.
    press(7, 100)
    press(5, 100)
    closed = encode_cue(press(0, 150))
    # Repeat plays the confirmation tone with the transport stopped.
    press(6, 100)
    press(5, 100)
    confirm = encode_cue(press(0, 100))
    result = bytearray()
    for tag, a, b in ((b"GSEQ", opened, closed), (b"USEQ", move, confirm)):
        result += a[1] + b[1] + struct.pack("<4sII", tag, a[0], b[0])
    return result


def render_panel_cues(lib, buffer, audio):
    """Audition isolated PAL bank 0 sequences with no controller, CD audio or video."""
    def snapshot():
        if not lib.retro_serialize(buffer, len(buffer)):
            raise ValueError("Could not initialize the PAL sound bank")
        return buffer.raw
    quiet = snapshot()
    ram = sound_ram_offset(quiet)
    # The driver's sine instrument and the two sequence slots must be initialized.
    if quiet[ram + 0x107c6:ram + 0x107ce] != bytes.fromhex("0000c10482093f0e"):
        raise ValueError("PAL menu instrument bank did not initialize")
    def key_on(seed, player, sequence):
        data = bytearray(seed)
        # The state stores 68000 words little endian. Command 01 starts a sequence.
        data[ram + 0x760:ram + 0x766] = bytes((0, 1, 0, player, 15, sequence))
        if not lib.retro_unserialize(bytes(data), len(data)):
            raise ValueError("Could not start PAL sound sequence")
    result = bytearray()
    counts = []
    for seq in (7, 6):
        key_on(quiet, 3, 3)  # Button confirmation, one field before the panel sound.
        audio.clear()
        lib.retro_run()
        key_on(snapshot(), 4, seq)
        for _ in range(117):
            lib.retro_run()
        count, data = encode_cue(audio)
        counts.append(count)
        result.extend(data)
    return result + struct.pack("<4sII", b"PSEQ", *counts)


def initialize(core, bios):
    """Initialize the model and audition the two panel cues offline."""
    import ctypes as c
    import os
    import tempfile
    import shutil
    import hashlib
    from prepare_pal import PAL_SHA256
    if hashlib.sha256(bios.read_bytes()).hexdigest() != PAL_SHA256:
        raise ValueError("Expected PAL firmware MPR-17933")
    lib = c.CDLL(str(core.resolve()))
    uint, ptr = c.c_uint, c.c_void_p
    size = c.c_size_t

    class Variable(c.Structure):
        _fields_ = [("key", c.c_char_p), ("value", c.c_char_p)]

    class Game(c.Structure):
        _fields_ = [("path", c.c_char_p), ("data", ptr), ("size", size), ("meta", c.c_char_p)]

    callbacks, options = [], {}

    def hook(name, returns, args, function):
        cb = c.CFUNCTYPE(returns, *args)(function)
        callbacks.append(cb)
        getattr(lib, "retro_set_" + name)(cb)

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        directory = os.fsencode(temp)
        shutil.copyfile(bios, root / "mpr-17933.bin")
        # Region marker only. The drive is never asked for gameplay or audio data.
        disc = bytearray(2048 * 32)
        disc[:16] = b"SEGA SEGASATURN "
        disc[0x40] = ord("E")
        (root / "region.bin").write_bytes(disc)
        cue = root / "region.cue"
        cue.write_text('FILE "region.bin" BINARY\n TRACK 01 MODE1/2048\n INDEX 01 00:00:00\n', encoding="ascii")

        def environment(cmd, data):
            if cmd in (9, 31):
                c.cast(data, c.POINTER(c.c_char_p))[0] = directory
                return True
            if cmd == 10:
                return c.cast(data, c.POINTER(c.c_int))[0] in (1, 2)
            if cmd == 16:
                vars_ = c.cast(data, c.POINTER(Variable))
                i = 0
                while vars_[i].key:
                    options[vars_[i].key] = vars_[i].value.split(b"; ")[-1].split(b"|")[0]
                    i += 1
                options[b"beetle_saturn_region"] = b"Europe"
                return True
            if cmd == 15:
                var = c.cast(data, c.POINTER(Variable))
                if var[0].key in options:
                    var[0].value = options[var[0].key]
                    return True
            if cmd == 3:
                c.cast(data, c.POINTER(c.c_bool))[0] = True
                return True
            return False

        hook("environment", c.c_bool, [uint, ptr], environment)
        hook("video_refresh", None, [ptr, uint, uint, size], lambda *_: None)
        audio = []
        def samples(ptr_, count):
            if collecting:
                audio.append(c.string_at(ptr_, count * 4))
            return count
        collecting = False
        hook("audio_sample_batch", size, [ptr, size], samples)
        hook("audio_sample", None, [c.c_int16, c.c_int16], lambda *_: None)
        hook("input_poll", None, [], lambda: None)
        held = set()
        hook("input_state", c.c_int16, [uint] * 4, lambda port, dev, idx, key: int(port==0 and key in held))
        lib.retro_load_game.restype = c.c_bool
        lib.retro_serialize_size.restype = size
        lib.retro_serialize.argtypes = [ptr, size]
        lib.retro_serialize.restype = c.c_bool
        lib.retro_unserialize.argtypes = [ptr, size]
        lib.retro_unserialize.restype = c.c_bool
        lib.retro_init()
        loaded = False
        try:
            loaded = lib.retro_load_game(c.byref(Game(os.fsencode(cue), None, 0, None)))
            if not loaded:
                raise ValueError("Reference core could not initialize the PAL module")
            lib.retro_set_controller_port_device(0, 1)
            buffer = c.create_string_buffer(lib.retro_serialize_size())
            previous = None
            for tick in range(110):
                lib.retro_run()
                if tick >= 60 and lib.retro_serialize(buffer, len(buffer)):
                    try:
                        seed = read_seed(buffer.raw)
                    except ValueError:
                        continue
                    if seed == previous:
                        for _ in range(1000):
                            lib.retro_run()
                        collecting = True
                        if not lib.retro_serialize(buffer,len(buffer)):
                            raise ValueError("Could not save the initial PAL menu state")
                        home = buffer.raw
                        cues = render_panel_cues(lib, buffer, audio)
                        if not lib.retro_unserialize(home,len(home)):
                            raise ValueError("Could not restore the initial PAL menu state")
                        cues += render_menu_cues(lib, held, audio)
                        return struct.pack("<I", len(seed)) + seed + cues
                    previous = seed
            raise ValueError("Reference core did not expose the expected initialized PAL mesh")
        finally:
            if loaded:
                lib.retro_unload_game()
            lib.retro_deinit()


if __name__ == "__main__":
    import argparse
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("bios", type=Path)
    args.add_argument("--core", required=True, type=Path)
    args.add_argument("output", type=Path)
    opts = args.parse_args()
    opts.output.write_bytes(b"PALMESH2" + compress(initialize(opts.core, opts.bios), 9))
