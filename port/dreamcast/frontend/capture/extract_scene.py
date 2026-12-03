"""Extract just the main menu artwork from the supported 1.01d boot ROM."""
import argparse
import hashlib
import struct
from pathlib import Path
import numpy as np

ROOTS = [0x4106C, 0x46B3C, 0x428A4, 0x44A9C]
BASE = 0x8C000000

def extract(rom):
    if hashlib.sha1(rom).hexdigest() != "8951d1bb219ab2ff8583033d2119c899cc81f18c":
        raise ValueError("Expected the 2 MiB 1.01d ROM used to identify the menu objects")
    def unpack(fmt, off):
        return struct.unpack_from("<" + fmt, rom, off)
    def model(ptr, matrix):
        vertex, poly = [p - BASE for p in unpack("II", ptr)]
        first, count = unpack("HH", vertex+4)
        if rom[vertex] != 0x29:
            raise ValueError("Expected positions and normals")
        vn = np.frombuffer(rom, "<f4", count*6, vertex+8).reshape(count,6)
        pos = vn[:,:3] @ matrix[:3,:3].T + matrix[:3,3]
        normals = vn[:,3:] @ np.linalg.inv(matrix[:3,:3])
        color = (190,190,190,255)
        while rom[poly] != 255:
            kind = rom[poly]
            if kind < 16:
                poly += 2 if kind < 8 else 4
                continue
            end = poly + 4 + 2*unpack("H",poly+2)[0]
            if 16 <= kind < 32 and kind & 1:
                color = (*rom[poly+4:poly+7][::-1], rom[poly+7])
            if kind >= 64:
                if kind not in (64,65,66):
                    raise ValueError("Unrecognised strip type")
                flags, = unpack("H", poly+4)
                p = poly+6
                for _ in range(flags & 16383):
                    length, = unpack("h",p)
                    p += 2
                    indices = []
                    for k in range(abs(length)):
                        ix = unpack("H",p)[0] - first
                        if not 0 <= ix < count:
                            raise ValueError("Invalid strip index")
                        indices.append(ix)
                        p += 2 if kind == 64 else 6
                        if k >= 2:
                            p += 2*(flags>>14)
                            for i in indices[-3:]:
                                yield struct.pack("<6f4B",*pos[i],*normals[i],*color)
                if end-p not in (0,2):
                    raise ValueError("Invalid strip length")
            poly = end

    # Each of these motion descriptors has 60 frames and position/angle/scale slots.
    motions = [0x47308,0x497B4,0x4790C,0x49010]
    def subtree(ptr, parent, result):
        _, mesh, *fields = unpack("II3f3i3fII",ptr)
        index = len(result)
        result.append((mesh,parent,np.array(fields[:9],dtype=float).reshape(3,3)))
        if fields[9]: subtree(fields[9]-BASE,index,result)
        if fields[10]: subtree(fields[10]-BASE,parent,result)

    out = bytearray()
    for root, motion in zip(ROOTS,motions):
        nodes = []
        subtree(root,-1,nodes)
        data, frames, flags, kind = unpack("IIHH",motion)
        if (frames,flags,kind) != (60,7,67): raise ValueError("Unexpected motion layout")
        out.extend(struct.pack("<I",len(nodes)))
        world = []
        for node,(mesh,parent,rest) in enumerate(nodes):
            vertices = list(model(mesh-BASE,np.eye(4))) if mesh else []
            out.extend(struct.pack("<I",len(vertices)))
            out.extend(b"".join(vertices))
            slots = unpack("6I",data-BASE+24*node)
            poses = np.tile(rest,(60,1,1))
            for channel in range(3):
                if not slots[channel]: continue
                keytype = "i3i" if channel==1 else "i3f"
                keys = [unpack(keytype,slots[channel]-BASE+16*k) for k in range(slots[channel+3])]
                for axis in range(3):
                    poses[:,channel,axis] = np.interp(range(60),[k[0] for k in keys],[k[axis+1] for k in keys])
            matrices = []
            for frame,(pos,angles,scale) in enumerate([rest,*poses]):
                local = np.eye(4)
                for axis in (2,1,0):
                    angle = angles[axis]*np.pi/32768
                    c,s = np.cos(angle),np.sin(angle)
                    axes = [(axis+1)%3,(axis+2)%3]
                    rotation = np.eye(4)
                    rotation[np.ix_(axes,axes)] = [[c,-s],[s,c]]
                    local = local @ rotation
                local[:3,3] = pos
                matrix = local @ np.diag([*scale,1])
                if parent>=0: matrix = world[parent][frame] @ matrix
                matrices.append(matrix)
                out.extend(matrix.T.astype("<f4").tobytes())
            world.append(matrices)
    # Untwiddled ARGB4444 wordmark and twiddled ARGB4444 blue cloud texture.
    for offset in (0x89B60,0x80A20):
        width,height = unpack("HH",offset+12)
        for y in range(height):
            for x in range(width):
                index = y*width+x if rom[offset+9]==9 else sum(
                    (2*((x>>i)&1)+((y>>i)&1))<<(2*i) for i in range(6))
                value, = unpack("H",offset+16+2*index)
                out.extend(((value>>shift & 15)*17 for shift in (8,4,0,12)))
    return out

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rom",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    args.output.write_bytes(extract(args.rom.read_bytes()))
