"""NumPy evaluator for the NV2A register words in D3DPIXELSHADERDEF.

Nearest existing: xbp_gpu_raster.py, which supplies texture samples and the fixed-function stages.
"""

import struct

import numpy as np


def bound_words(definition, constants):
    words = list(struct.unpack("<60I", definition))
    # Each stage's C0 and C1 selectors, followed by the final combiner's pair.
    for i, word in enumerate((*range(10, 26), 43, 44)):
        mapping = words[57 + i // 8] >> (4 * (i % 8)) & 15
        words[word] = constants.get(mapping, words[word])
    return words


def _input(regs, field, alpha=False):
    value = regs[field & 15]
    channel = 3 if field & 16 else 2
    if alpha or field & 16:
        value = value[:, channel:channel + 1]
        if not alpha:
            value = np.broadcast_to(value, (len(value), 3))
    else:
        value = value[:, :3]
    unsigned = np.maximum(value, 0)
    return (unsigned, 1 - np.minimum(unsigned, 1), 2 * unsigned - 1, 1 - 2 * unsigned,
            unsigned - .5, .5 - unsigned, value, -value)[field >> 5 & 7]


def _inputs(regs, word, alpha=False):
    return [_input(regs, word >> shift, alpha) for shift in (24, 16, 8, 0)]


def _writes(regs, src, dst, select_cd, alpha=False):
    a, b, c, d = _inputs(regs, src, alpha)
    ab, cd = a * b, c * d
    if dst & 0x2000:
        ab = ab.sum(axis=1, keepdims=True)
    if dst & 0x1000:
        cd = cd.sum(axis=1, keepdims=True)
    total = np.where(select_cd, cd, ab) if dst & 0x4000 else ab + cd
    mode = dst >> 15 & 7
    scale = (1, 1, 2, 2, 4, 4, .5, .5)[mode]
    bias = .5 if mode & 1 else 0
    channels = slice(3, 4) if alpha else slice(0, 3)
    for shift, result, blue_to_alpha in ((4, ab, 0x80000), (0, cd, 0x40000), (8, total, 0)):
        reg = dst >> shift & 15
        if reg:
            value = np.clip((result - bias) * scale, -1, 1)
            yield reg, channels, value
            if not alpha and dst & blue_to_alpha:
                yield reg, slice(3, 4), value[:, -1:]


def evaluate(words, diffuse, specular, fog, textures, constant):
    """Execute general combiner stages simultaneously per RGBA pair, then the final combiner."""
    regs = [np.zeros_like(diffuse) for _ in range(16)]
    regs[3], regs[4], regs[5] = fog.copy(), diffuse.copy(), specular.copy()
    for i, texture in enumerate(textures):
        regs[8 + i] = texture.copy()
    regs[12][:, 3] = regs[8][:, 3]
    control = words[53]
    for stage in range(min(control & 255, 8)):
        regs[1] = np.broadcast_to(constant(words[10 + (stage if control & 0x1000 else 0)]), diffuse.shape)
        regs[2] = np.broadcast_to(constant(words[18 + (stage if control & 0x10000 else 0)]), diffuse.shape)
        alpha = regs[12][:, 3:4]
        select_cd = alpha >= .5 if control & 0x100 else (np.clip(alpha, 0, 1) * 255).astype(int) & 1
        rgb_writes = list(_writes(regs, words[34 + stage], words[45 + stage], select_cd))
        alpha_writes = list(_writes(regs, words[stage], words[26 + stage], select_cd, alpha=True))
        for reg, channels, value in rgb_writes + alpha_writes:
            regs[reg][:, channels] = value
    if not (words[8] or words[9]):
        return np.clip(regs[12], 0, 1)
    regs[1] = np.broadcast_to(constant(words[43]), diffuse.shape)
    regs[2] = np.broadcast_to(constant(words[44]), diffuse.shape)
    settings = words[9] & 255
    spec, spare = regs[5][:, :3], regs[12][:, :3]
    total = (1 - spec if settings & 0x40 else spec) + (1 - spare if settings & 0x20 else spare)
    regs[14][:, :3] = np.clip(total, 0, 1) if settings & 0x80 else total
    e, f, _, _ = _inputs(regs, words[9])
    regs[15][:, :3] = e * f
    a, b, c, d = _inputs(regs, words[8])
    g = _input(regs, words[9] >> 8, alpha=True)
    return np.clip(np.concatenate([a * b + (1 - a) * c + d, g], axis=1), 0, 1)
