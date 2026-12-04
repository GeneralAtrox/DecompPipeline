"""Prepare the PAL player's artwork and mono startup sample from MPR-17933."""
import argparse
import ctypes
import hashlib
import struct
from pathlib import Path

PAL_SHA256 = "96e106f740ab448cf89f0dd49dfbac7fe5391cb6bd6e14ad5e3061c13330266f"


def unpack(rom, address):
    """SH-2 loader at 0x1e0c. Each flag word describes sixteen tokens, LSB first."""
    data = bytearray()

    def word():
        nonlocal address
        value, = struct.unpack_from(">H", rom, address)
        address += 2
        return value

    def group(count):
        nonlocal address
        flags = word()
        for bit in range(count):
            token = word()
            mode = token >> 12
            if flags & (1 << bit):
                data.extend(token.to_bytes(2, "big"))
            elif mode == 0:
                data.extend(bytes([data[-1]]) * (token + 3))
            else:
                length = mode + 1
                if mode == 1:
                    length = rom[address] + 17
                    address += 1
                distance = token & 4095
                for _ in range(length):
                    data.append(data[-distance])

    if word() != 0x1001:
        raise ValueError("Unexpected module header")
    for _ in range(word()):
        group(16)
    trim, tail = rom[address:address + 2]
    address += 2
    if tail:
        group(tail)
    return data[:len(data) - trim]


def startup_pcm(rom, boot):
    # SH-2 0x060136e4. Eight interleaved 28-sample units per sound group.
    length, = struct.unpack_from(">I", rom, 0x24016)
    coeff = struct.unpack_from(">8h", boot, 0x3674)
    previous = older = 0
    pcm = bytearray()
    for block in range((length + 223) // 224):
        offset = 0x24036 + (block // 18) * 2324 + (block % 18) * 128
        for unit in range(8):
            control = rom[offset + 4 + unit]
            a, b = coeff[(control >> 4) * 2:][:2]
            for i in range(28):
                nibble = (rom[offset + 16 + 4 * i + unit // 2] >> (4 * (unit % 2))) & 15
                sample = (((nibble ^ 8) - 8) << 12) >> (control & 15)
                sample += (previous * a >> 8) + (older * b >> 8)
                older, previous = previous, ((sample + 32768) & 65535) - 32768
                pcm.extend(struct.pack("<h", previous))
    return pcm[:length * 2]


def ship_model(sky):
    # Object descriptors reference vertices in 16.16 units and four indices per face.
    vertices = []
    faces = []
    for descriptor in (0xfd5c, 0xfe10, 0xfe7c, 0xffd8, 0x104f4, 0x10fb0, 0x1173c):
        count, polygons, points, _, indices, _ = struct.unpack_from(">HH4I", sky, descriptor)
        for i in range(polygons):
            *quad, flags, surface = struct.unpack_from(">6H", sky, indices - 0x6070000 + i * 12)
            faces.append(bytes([len(vertices) + j for j in quad] + [surface - 300, flags >> 8]))
        for i in range(count):
            vertices.append(struct.unpack_from(">3i", sky, points - 0x6070000 + i * 12))
    data = bytearray(struct.pack("<HH", len(vertices), len(faces)))
    for point in vertices:
        data.extend(struct.pack("<3h", *point))
    data.extend(b"".join(faces))
    for i in range(7):
        _, _, _, w, h, _, source = struct.unpack_from(">6HI", sky, 0xfb68 + i * 20)
        pixels = struct.unpack_from(f">{w*h}H", sky, source - 0x6070000)
        data.extend(struct.pack(f"<HH{w*h}H", w, h, *pixels))
    for offset in (0x17a0, 0x1d58, 0x2b54, 0x2e80, 0x3258, 0x36a4):
        header = struct.unpack_from(">8i", sky, offset)
        count = header[0]
        controls = struct.unpack_from(f">{count}H", sky, offset + 32)
        data.extend(struct.pack(f"<8i{count}H", *header, *controls))
    return data


def pack_assets(rom, mesh, extra_sounds=None):
    if hashlib.sha256(rom).hexdigest() != PAL_SHA256:
        raise ValueError("Expected a PAL MPR-17933 ROM")
    boot, hud, globe = (unpack(rom, address) for address in (0x7000, 0x58f64, 0x62cc0))
    assets = bytearray()

    def sprite(w, h, colors):
        assets.extend(struct.pack("<HH", w, h))
        assets.extend(struct.pack(f"<{w * h}H", *colors))

    def direct(block, offset, w, h):
        sprite(w, h, struct.unpack_from(f">{w * h}H", block, offset))

    def indexed(offset, w, h, lut):
        palette = struct.unpack_from(">16H", hud, lut) if isinstance(lut, int) else lut
        pixels = []
        for byte in hud[offset:offset + w * h // 2]:
            for i in (byte >> 4, byte & 15):
                pixels.append((0x8000 | palette[i]) if i else 0)
        sprite(w, h, pixels)

    def tiles(offset, lut, rows, opaque):
        palette = struct.unpack_from(">256H", boot, lut)
        width = len(rows[0]) * 8
        pixels = []
        for row in rows:
            for y in range(8):
                for tile in row:
                    for x in range(8):
                        i = boot[offset + tile * 64 + y * 8 + x] if tile >= 0 else 0
                        pixels.append(0x8000 | palette[i] if opaque or i else 0)
        sprite(width, len(rows) * 8, pixels)

    tiles(0xf3e0, 0xf1e0, [range(y * 40, y * 40 + 40) for y in range(14)], True)
    direct(boot, 0x194e0, 152, 95)
    # NBG2's nonempty character cells, rows 18..26 of the PAL name table.
    masks = ("....###############......", "....################.....",
             "....################.....", "....################.....",
             "#####################.###", "####.########.###########",
             "##########.##.##########.", "##########.#############.",
             "######.###.######.###.##.")
    indices = iter(range(1, 176))
    tiles(0xc5e0, 0xc304, [[next(indices) if c == "#" else -1 for c in row]
                            for row in masks], False)
    direct(boot, 0x20650, 216, 16)
    for offset, w, h in ((0x26a8, 160, 128), (0x2a4, 128, 36), (0xd048, 32, 32),
                         (0xd84c, 32, 32), (0xe050, 32, 32)):
        direct(hud, offset, w, h)
    for i in range(8):
        indexed(0x12a04 + i * 0x204, 32, 32, (0x80, 0xa0, 0xc0)[min(i, 2)])
    indexed(0xcfb4, 72, 4, 0x40)
    indexed(0x10b68, 48, 13, 0x100)
    indexed(0x22f18, 40, 6, 0x140)
    indexed(0x15458, 24, 6, 0x140)
    indexed(0x159b8, 8, 16, 0x140)
    for i in range(10):
        indexed(0x15a40 + i * 0x44, 8, 16, 0x140)
    # NBG0 packs 40 occupancy bits per row. Both planes number occupied cells
    # consecutively from one. The region outside the flare is palette index zero.
    masks = [int.from_bytes(boot[0x3b1d+y*5:0x3b22+y*5], "big") for y in range(23)]
    indices = iter(range(1, 512))
    tiles(0x3b66, 0x3918, [[next(indices) if bits & (1 << (39-x)) else -1
                            for x in range(5, 29)] for bits in masks], False)
    spans = [(17,28), (16,28), (15,28), (13,30), (12,30), (11,30), (10,30),
             (10,29), (11,28), (14,26), (12,25), (12,24), (18,22)]
    indices = iter(range(1, 188))
    tiles(0x9404, 0x9126, [[next(indices) if lo <= x < hi else -1
                            for x in range(10, 30)] for lo, hi in spans], False)
    direct(hud, 0x10864, 24, 16)
    for offset in (0xe854, 0xf058, 0xf85c, 0x10060):
        direct(hud, offset, 32, 32)
    for i in range(8):
        indexed(0x13a24 + i * 0x204, 32, 32, 0xe0)
    for i in range(6):
        direct(globe, i * 0x804 + 4, 32, 32)
    # Reset dialog: the metal frame, folding rails and switch caps are separate.
    direct(globe, 0x301c, 208, 64)
    indexed(0x17d1c, 104, 64, 0x180)
    indexed(0x17018, 208, 32, 0x180)
    indexed(0x1bb7c, 48, 24, 0x260)
    def legend(text, palette):
        lut = struct.unpack_from(">16H", hud, palette)
        words = []
        for y in range(16):
            for ch in text:
                glyph = 0x1a8ec if ch == "?" else 0x19ed4 + (ord(ch) - ord("A")) * 0x44
                for col in range(4):
                    byte = 0 if ch == " " else hud[glyph + y * 4 + col]
                    words.extend((lut[v] | 0x8000) if v else 0 for v in (byte >> 4, byte & 15))
        sprite(len(text) * 8, 16, words)
    legend("CLEAR ALL SETTINGS?", 0x1a0)
    for word in ("YES", "NO"):
        for palette in (0x220, 0x1a0):
            legend(word, palette)
    # LCD glyphs and language-specific legends. Slots 7 and 10 are recoloured
    # by the firmware for remaining time and the program editor.
    lcd_words = (0x22f18, 0x15458, 0x22d28, 0x15588, 0x154a4, 0x23010, 0x155ec, 0x22e20, 0x157f8, 0x156b4, 0x22e9c, 0x15718, 0x15908, 0x22f94, 0x154f0, 0x22da4, 0x1577c, 0x1553c, 0x1599c, 0x2308c, 0x15650, 0x15874)
    for soft, ink in ((0x4640,0x2520), (0x01ef,0x00c5), (0x5ca9,0x2402)):
        palette = list(struct.unpack_from(">16H", hud, 0x140))
        palette[7], palette[10] = soft, ink
        for address in (*lcd_words, *(0x15a40+i*0x44 for i in range(10)), 0x159b8, 0x159fc):
            width, height = struct.unpack_from(">HH", hud, address-4)
            indexed(address, width, height, palette)
    indexed(0xc6ac, 96, 24, 0)
    indexed(0xcb30, 96, 24, 0x20)
    direct(globe, 0x9820, 208, 64)
    direct(globe, 0x10024, 208, 64)
    indexed(0x193bc, 8, 8, 0x240)
    # Each group contains the five draw runs from the PAL audio dialogs.
    # The circumflex position in the BIOS alphabet holds the capital O umlaut.
    for pitch, program, surround, mute, vocals in (
        ("ADJUST PITCH", "PROGRAM SEQUENCE", "ADJUST SURROUND", "MUTE", "VOCALS"),
        ("TONALITE", "PROGRAMME", "SURROUND", "SANS", "VOIX"),
        ("TONO", "PROGRAMMA", "SURROUND", "SENZA", "VOCE"),
        ("TONH^HE", "PROGRAMM", "SURROUND", "OHNE", "STIMME"),
        ("TONO", "PROGRAMA", "SURROUND", "SIN", "VOZ"),
    ):
        for text in (pitch, program, surround):
            legend(text, 0x1a0)
        for palette in (0x220, 0x1a0):
            legend(mute, palette)
            legend(vocals, palette)
    indexed(0x1b178, 160, 32, 0x260)
    indexed(0x194e8, 16, 16, 0x200)
    indexed(0x193e0, 16, 16, 0x1a0)
    for palette in (0x1a0, 0x220):
        for digit in range(10):
            indexed(0x1956c + digit*0x84, 16, 16, palette)
        for digit in range(10):
            indexed(0x19a94 + digit*0x44, 8, 16, palette)
    settings = unpack(rom, 0x748a0)
    palette = struct.unpack_from(">256H", settings, 0x8538)
    sprite(160,16,[0x8000 | palette[settings[0x7b38 + (x//16)*256 + (y//8)*128 +
                      ((x//8)%2)*64 + (y%8)*8 + x%8]] for y in range(16) for x in range(160)])
    version = b"PAL-C-V1.01a"
    sprite(len(version)*8, 8, [0xe739 if settings[0x8fb0+(c-32)*8+y] & (128 >> x) else 0
                                for y in range(8) for c in version for x in range(8)])
    # Time Display captions carry inline colour commands. Compose both active
    # selections from the firmware's proportional Latin and full-width Japanese fonts.
    font = unpack(rom, 0x4b134)
    jp_glyphs = {0x8e9e:0x146fc, 0x8ad4:0x14b1c, 0x8146:0x147dc, 0x8c6f:0x14b3c,
                 0x89df:0x14b5c, 0x815e:0x146bc, 0x8e63:0x14b7c, 0x82e8:0x1477c}
    for lang, off in enumerate((0x151cf, 0x154a4, 0x15a64, 0x15774, 0x16039, 0x15d2d)):
        glyphs, width, group = [], 0, 0
        while font[off]:
            ch = font[off]
            off += 1
            if ch < 32:
                group = ch
                continue
            if lang == 5:
                glyph = jp_glyphs[ch*256 + font[off]]
                off += 1
            else:
                glyph = 0x125e8 + 32*(ch - (32 if ch < 160 else 64))
            rows = struct.unpack_from(">16H", font, glyph)
            glyphs.append((width, group, rows))
            bits = 0
            for row in rows:
                bits |= row
            width += 16 if lang == 5 else 18-(bits & -bits).bit_length() if bits else 6
        for active in (3, 4):
            pixels = [0]*(width*16)
            for x, group, rows in glyphs:
                for y, row in enumerate(rows):
                    for i in range(16):
                        if row & (32768 >> i):
                            pixels[y*width+x+i] = 0xa11f if group == active else 0x8000
            sprite(width, 16, pixels)
    for address in (0x16c10, 0x16e14):
        indexed(address, 32, 32, 0x160)
    for digit in range(10):
        indexed(0x15ce8+digit*0x184, 24, 32, 0x160)
    # The German title spans two rows. The special letter slots are the
    # original HUD alphabet indices for Ü, Í and the inverted question mark.
    for question, yes, no in (
        ("EFFACER PARAMETRES?", "OUI", "NON"),
        ("CLEAR CONFIGURAZIONI?", "SI", "NO"),
        ("ZUR_CKSETZEN?", "JA", "NEIN"),
        ("hBORRAR AJUSTES?", "Sc", "NO"),
    ):
        legend(question, 0x1a0)
        for word in (yes, no):
            for palette in (0x220, 0x1a0):
                legend(word, palette)
    legend("EINSTELLUNGEN", 0x1a0)
    # System editor font maps, Latin and Japanese glyphs, and six string tables.
    assets.extend(settings[0x94aa:0xda67] + b"\0")
    # The Latin font stores 16 rows of 16 bits per printable character.
    for c in range(32, 127):
        rows = struct.unpack_from(">16H", font, 0x125e8 + (c-32)*32)
        assets.extend(struct.pack("<16H", *rows))
    sky = unpack(rom, 0x68478)
    # RBG0 is a rotating 512x512 plane of 8x8 tiles with an RGB888 palette.
    assets.extend(sky[0x11784:0x1193c])
    names = struct.unpack_from(">4096I", sky, 0x2883c)
    for row in range(512):
        for name in names[(row // 8) * 64:(row // 8 + 1) * 64]:
            offset = 0x1193c + (name - 0x2000) * 32 + (row % 8) * 8
            assets.extend(sky[offset:offset + 8])
    ship = ship_model(sky)
    scene = bytearray()
    import zlib
    if mesh[:8] not in (b"PALMESH1", b"PALMESH2"):
        raise ValueError("Invalid PAL startup model")
    payload = zlib.decompress(mesh[8:])
    cues = b""
    if mesh[:8] == b"PALMESH2":
        model_size, = struct.unpack_from("<I", payload)
        cues = payload[4 + model_size:]
        payload = payload[4:4 + model_size]
    scene += payload
    for offset, count, kind in ((0x2abfc, 257, "i"), (0x2b000, 1024, "i"), (0x24454, 101, "i"), (0x245f8, 101, "i"),
                                (0x2479c, 101, "h"), (0x2486e, 101, "h"), (0x24254, 128, "H"),
                                (0x24354, 128, "H"), (0x22288, 92, "H"), (0x17fe0, 1344, "H")):
        scene.extend(struct.pack(f"<{count}{kind}", *struct.unpack_from(f">{count}{kind}", boot, offset)))
    sound = unpack(rom, 0x1d000)
    coefficients = [v >> 3 for v in struct.unpack_from(">64h", sound, 0xd040)]
    taps = struct.unpack_from(">32H", sound, 0xd0c0)
    assets.extend(struct.pack("<64h32H", *coefficients, *taps))
    if len(cues)<12 or cues[-12:-8]!=b"USEQ":
        if extra_sounds is None:
            raise ValueError("This older mesh needs --panel-sounds PanelSounds.zlib or regeneration with --core")
        cues += zlib.decompress(extra_sounds.read_bytes())
    return assets + startup_pcm(rom, boot) + struct.pack("<I", len(ship)) + ship + scene + cues


def compress(data):
    # Windows Compression API, XPRESS Huffman. Also available in the port runtime.
    dll = ctypes.WinDLL("cabinet", use_last_error=True)
    handle = ctypes.c_void_p()
    if not dll.CreateCompressor(4, None, ctypes.byref(handle)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        written = ctypes.c_size_t()
        src = bytes(data)
        dll.Compress(handle, src, len(src), None, 0, ctypes.byref(written))
        dest = ctypes.create_string_buffer(written.value)
        if not dll.Compress(handle, src, len(src), dest, len(dest), ctypes.byref(written)):
            raise ctypes.WinError(ctypes.get_last_error())
        return b"SATPAL10" + struct.pack("<I", len(src)) + dest.raw[:written.value]
    finally:
        dll.CloseCompressor(handle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rom", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--panel-sounds", type=Path)
    parser.add_argument("--mesh", required=True, type=Path)
    parser.add_argument("--rc", type=Path)
    parser.add_argument("--hd-logo", type=Path)
    parser.add_argument("--hd-metal", type=Path)
    parser.add_argument("--hd-sega", type=Path)
    parser.add_argument("--hd-hud-header", type=Path)
    parser.add_argument("--hd-hud-hull", type=Path)
    parser.add_argument("--hd-orbs", type=Path)
    args = parser.parse_args()
    args.output.write_bytes(compress(pack_assets(args.rom.read_bytes(), args.mesh.read_bytes(), args.panel_sounds)))

    if args.rc:
        resources = [f'201 RCDATA "{args.output.resolve().as_posix()}"']
        for asset, size, resource in ((args.hd_logo, (1320, 1024), 202),
                                      (args.hd_metal, (1280, 448), 203),
                                      (args.hd_sega, (3840, 1280), 204),
                                      (args.hd_hud_header, (1024, 144), 205),
                                      (args.hd_hud_hull, (1280, 512), 206),
                                      (args.hd_orbs, (2048, 1024), 207)):
            if asset:
                with asset.open("rb") as image:
                    header = image.read(24)
                if resource == 204 and header[16:24] == struct.pack(">II",178,60):
                    size, resource = (178,60), 208
                if resource == 207 and header[16:24] == struct.pack(">II", 2048, 768):
                    size = (2048, 768)
                if header[:8] != b"\x89PNG\r\n\x1a\n" or header[16:24] != struct.pack(">II", *size):
                    raise ValueError(f"{asset.name} must be a {size[0]}x{size[1]} PNG")
                resources.append(f'{resource} RCDATA "{asset.resolve().as_posix()}"')
        args.rc.write_text("\n".join(resources) + "\n", encoding="utf-8")
