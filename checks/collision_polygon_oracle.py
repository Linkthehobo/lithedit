"""Tree-free first front-facing hit against every static physics BSP polygon."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jupiter_server_gate import inspect


def rays(box, offset, grid=24):
    low, high = np.asarray(box) + offset
    for axis in range(3):
        u, v = [i for i in range(3) if i != axis]
        for i in range(grid):
            for j in range(grid):
                start = low.copy()
                start[u] += (high[u] - low[u]) * (i + .5) / grid
                start[v] += (high[v] - low[v]) * (j + .5) / grid
                end = start.copy()
                end[axis] = high[axis]
                yield axis, start, end
                yield axis, end, start


class PolygonOracle:
    def __init__(self, model, offset):
        self.vertices = [np.asarray(vertices) + offset for _, vertices in model.polygons]
        self.bounds = np.asarray([(v.min(axis=0), v.max(axis=0)) for v in self.vertices])
        self.normals = np.asarray([plane[:3] for plane, _ in model.polygons])
        self.distances = np.asarray([plane[3] for plane, _ in model.polygons]) + self.normals @ offset

    def hit(self, axis, start, end):
        if not self.vertices:
            return None
        delta = end[axis] - start[axis]
        mask = self.normals[:, axis] * delta < 0
        for dim in range(3):
            lo, hi = sorted((start[dim], end[dim]))
            mask &= (self.bounds[:, 0, dim] <= hi + .01)
            mask &= (self.bounds[:, 1, dim] >= lo - .01)
        indices = np.flatnonzero(mask)
        normals = self.normals[indices]
        fractions = (self.distances[indices] - normals @ start) / (normals[:, axis] * delta)
        for k in np.argsort(fractions):
            t = fractions[k]
            if not 0 <= t <= 1:
                continue
            point = start + (end - start) * t
            vertices = self.vertices[indices[k]]
            edges = np.roll(vertices, -1, axis=0) - vertices
            signs = np.cross(edges, point - vertices) @ normals[k]
            epsilon = .01 * np.linalg.norm(edges, axis=1)
            if np.all(signs >= -epsilon) or np.all(signs <= epsilon):
                return float(point[axis])
        return None


def load(path):
    report, sections = inspect(path)
    if "world models/BSP" not in sections or "world tree" not in sections:
        raise ValueError(report)
    return sections["world models/BSP"][1], np.asarray(sections["world tree"][1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    reference, offset = load(args.reference)
    left = PolygonOracle(reference, offset)
    right = PolygonOracle(*load(args.candidate))
    total = agreement = hit_total = hit_agreement = 0
    for ray in rays(reference.box, offset):
        a, b = left.hit(*ray), right.hit(*ray)
        matched = a is b if a is None or b is None else abs(a - b) <= 4
        total += 1
        agreement += matched
        if a is not None or b is not None:
            hit_total += 1
            hit_agreement += matched
    print(json.dumps(dict(map=args.reference.stem, rays=[agreement, total],
                          hit_rays=[hit_agreement, hit_total])))


if __name__ == "__main__":
    main()
