"""Fit the two periodic menu grids to sampled PowerVR triangle strips."""
import argparse
import struct
from pathlib import Path

import numpy as np


def read_strips(data):
    frames = {}
    offset = 0
    vertex = np.dtype([("position", "<f4", 3), ("color", "u1", 4)])
    while offset < len(data):
        generation, count = struct.unpack_from("<II", data, offset)
        if count not in (26, 32):
            raise ValueError("Unexpected cloud strip length")
        points = np.frombuffer(data, vertex, count, offset+8)
        frames.setdefault(generation, []).append(points)
        offset += 8+count*vertex.itemsize
    for generation, strips in sorted(frames.items()):
        if [len(strip) for strip in strips] != [26]*12+[32]*15:
            continue
        grids = []
        for start, n in ((0, 12), (12, 15)):
            points = np.stack([strip[::2] for strip in strips[start:start+n]] +
                              [strips[start+n-1][1::2]]).reshape(-1)
            grids.append(np.column_stack((points["position"], points["color"][:, 3])))
        yield generation, np.concatenate(grids)


def fit(data):
    generations, points = zip(*read_strips(data))
    ticks = np.asarray(generations)-generations[0]
    if ticks[-1] < 8192:
        raise ValueError("Capture two full sky cycles to check the fit")
    points = np.asarray(points, dtype=float)
    train = ticks < ticks[-1]*.75
    output = bytearray()
    for grid, step in ((points[:, :169], 125), (points[:, 169:], 16)):
        phase = ticks*(2*np.pi*step/65536)
        basis = np.column_stack((np.ones_like(phase), np.cos(phase), np.sin(phase)))
        # Recover a linear sinusoid before the perspective division.
        depth = 1/grid[:, :, 2:3]
        xyz = np.concatenate((grid[:, :, :2]*depth, depth), axis=2)
        coefficients = np.linalg.lstsq(basis[train], xyz[train].reshape(train.sum(), -1),
                                       rcond=None)[0].reshape(3, -1, 3)
        # Opacity clips to zero at the edges. Only fit the visible samples.
        alphas = grid[:, :, 3]
        alpha = np.zeros((3, alphas.shape[1], 1))
        for i, values in enumerate(alphas.T):
            visible = train & (values > 0)
            if visible.any():
                alpha[:, i, 0] = np.linalg.lstsq(basis[visible], values[visible]+.5,
                                                 rcond=None)[0]
        coeff = np.concatenate((coefficients, alpha), axis=2).astype("<f4")
        predicted = np.einsum("tb,bnc->tnc", basis[~train], coeff)
        xy = predicted[:, :, :2]/predicted[:, :, 2:3]
        opacity = np.clip(predicted[:, :, 3], 0, 255).astype(int)
        pixel_error = abs(xy-grid[~train, :, :2]).max()
        alpha_error = abs(opacity-alphas[~train]).max()
        if pixel_error > .001 or alpha_error > 1:
            raise ValueError(f"Grid mismatch ({pixel_error} pixels, {alpha_error} alpha)")
        print(f"Step {step}: held-out error {pixel_error:.6f} pixels, {alpha_error:.0f}/255 opacity")
        output.extend(coeff.transpose(1, 0, 2).copy().tobytes())
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("strips", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_bytes(fit(args.strips.read_bytes()))
