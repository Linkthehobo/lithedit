"""Score native box movement against the collision polygons of a single DAT."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine_collision_oracle import ROOT, clip_footprint_edge, load, run
from jupiter_server_gate import inspect

HALF = np.array([16, 36, 16])
EPSILON = 0.01
CONTACT = 0.25  # Native clearance plus float error at world coordinates.
DROP = 8
CLASSES = ("snag", "fall_through", "phantom_support")
CORNERS = np.array([[-16, -16], [-16, 16], [16, -16], [16, 16]])
HORIZONTAL = [0, 2]


class Geometry:
    def __init__(self, model, offset):
        self._load(model.polygons, offset)

    @classmethod
    def from_polygons(cls, polygons, offset):
        geometry = cls.__new__(cls)
        geometry._load(polygons, offset)
        return geometry

    def _load(self, polygons, offset):
        self.faces = [np.asarray(vertices) + offset for _, vertices in polygons]
        self.normals = np.asarray([plane[:3] for plane, _ in polygons]).reshape(-1, 3)
        self.bounds = np.asarray([(v.min(axis=0), v.max(axis=0)) for v in self.faces]).reshape(-1, 2, 3)
        self.cells = {}

    def nearby(self, low, high):
        # Cache one generous horizontal neighborhood per cell, then test exact bounds.
        cell = tuple(np.floor(low[HORIZONTAL] / 128).astype(int))
        if cell not in self.cells:
            origin = np.asarray(cell) * 128
            self.cells[cell] = np.flatnonzero(
                np.all(self.bounds[:, 0, HORIZONTAL] <= origin + 192, axis=1)
                & np.all(self.bounds[:, 1, HORIZONTAL] >= origin, axis=1))
        indices = self.cells[cell]
        bounds = self.bounds[indices]
        return indices[np.all(bounds[:, 0] <= high, axis=1) & np.all(bounds[:, 1] >= low, axis=1)]

    def contacts(self, center, bottom, top):
        low = center - HALF
        high = center + HALF
        low[1], high[1] = bottom, top
        corners = center[HORIZONTAL] + CORNERS
        for index in self.nearby(low, high):
            normal = self.normals[index]
            if normal[1] <= 0:
                continue
            vertices = self.faces[index]
            clipped = list(vertices)
            for axis in HORIZONTAL:
                clipped = clip_footprint_edge(clipped, axis, low[axis], 1)
                clipped = clip_footprint_edge(clipped, axis, high[axis], -1)
            if not clipped:
                continue
            heights = np.asarray(clipped)[:, 1]
            if heights.max() < bottom or heights.min() > top:
                continue
            edges = np.roll(vertices, -1, axis=0)[:, HORIZONTAL] - vertices[:, HORIZONTAL]
            relative = corners[:, None, :] - vertices[None, :, HORIZONTAL]
            cross = edges[:, 0] * relative[:, :, 1] - edges[:, 1] * relative[:, :, 0]
            tolerance = EPSILON * np.linalg.norm(edges, axis=1)
            full = normal[1] >= 0.7 and (np.all(cross >= -tolerance) or np.all(cross <= tolerance))
            yield int(index), float(heights.max()), full

    def sweep(self, start, target):
        # The horizontal sweep hull is the intersection of slabs normal to X,
        # Z and the perpendicular to motion. Shrink the box by EPSILON so a
        # surface that only touches its boundary does not obstruct motion.
        motion = target - start
        perpendicular = np.array([-motion[2], 0, motion[0]])
        perpendicular /= np.linalg.norm(perpendicular)
        center = start @ perpendicular

        def overlaps(vertices, half):
            low = np.minimum(start, target) - half
            high = np.maximum(start, target) + half
            clipped = list(vertices)
            for axis in range(3):
                clipped = clip_footprint_edge(clipped, axis, low[axis], 1)
                clipped = clip_footprint_edge(clipped, axis, high[axis], -1)
            radius = half @ np.abs(perpendicular)
            projected = [np.append(v, v @ perpendicular) for v in clipped]
            projected = clip_footprint_edge(projected, 3, center - radius, 1)
            return bool(clip_footprint_edge(projected, 3, center + radius, -1))

        near = HALF + CONTACT
        low, high = np.minimum(start, target) - near, np.maximum(start, target) + near
        obstruction, walls = [], []
        for index in self.nearby(low, high):
            vertices = self.faces[index]
            if overlaps(vertices, HALF - EPSILON):
                obstruction.append(int(index))
            elif abs(self.normals[index, 1]) <= 0.1 and overlaps(vertices, near):
                walls.append(int(index))
        return obstruction, walls

    def judge(self, step):
        start, target, horizontal, end = (np.asarray(step[key], dtype=float)
                                          for key in ("start", "target", "horizontal", "end"))
        defects = {}
        missed = math.dist(horizontal[HORIZONTAL], target[HORIZONTAL])
        if math.dist(horizontal[HORIZONTAL], start[HORIZONTAL]) <= EPSILON and missed > EPSILON:
            obstruction, walls = self.sweep(start, target)
            if walls and not obstruction:
                defects["snag"] = dict(size=missed, faces=walls)
        launch, landed = horizontal[1] - HALF[1], end[1] - HALF[1]
        if not step["support"] or landed < launch - CONTACT:
            initial = {index for index, height, full in
                       self.contacts(horizontal, launch - DROP - CONTACT, launch + CONTACT)
                       if full and height <= launch + CONTACT}
            # A slide during the drop can move the box off the first face
            # or lower the correct landing height on that same face.
            for index, height, full in self.contacts(end, landed - CONTACT, launch + CONTACT):
                if not (index in initial and full and height <= launch + CONTACT):
                    continue
                missed_floor = landed < height - CONTACT or (
                    not step["support"] and abs(landed - height) <= CONTACT)
                if missed_floor:
                    size = max(0, height - landed)
                    existing = defects.get("fall_through")
                    if not existing or size > existing["size"]:
                        defects["fall_through"] = dict(size=size, faces=[index])
        if step["support"] and not any(self.contacts(end, landed - CONTACT, landed + CONTACT)):
            nearby = list(self.contacts(end, landed - DROP, landed + DROP))
            gap = min((abs(height - landed) for _, height, _ in nearby), default=DROP)
            defects["phantom_support"] = dict(size=min(gap, DROP), faces=[],
                                               engine_face=step["support"]["face"])
        return defects


def sample(dat, geometry, model, offset, directory, grid, walks, steps, audit=None):
    low, high = np.asarray(model.box) + offset
    columns = []
    for i in range(grid):
        for j in range(grid):
            for top in (1, 0.75, 0.5, 0.25):
                start = low + (high - low) * np.array([(i + .5) / grid, top, (j + .5) / grid])
                end = start.copy()
                end[1] = low[1]
                columns.append(("r", start, end))
    hits = run(dat, directory, "columns", offset, columns)
    rng = random.Random(1153)
    seeded_hits = [(hit, rng.randrange(2**24)) for hit in hits]
    rng.shuffle(seeded_hits)
    probes = []
    chosen = set()
    for hit, seed in seeded_hits:
        if hit is None:
            continue
        point = np.asarray(hit)
        contacts = list(geometry.contacts(point, point[1] - 1, point[1] + 16))
        if not contacts:
            continue
        _, height, full = max(contacts, key=lambda item: item[1])
        key = tuple(np.round([point[0], height, point[2]], 3))
        if full and key not in chosen:
            chosen.add(key)
            probes.append(("t", point + [0, height - point[1] + 36.25, 0],
                           np.array([seed, steps, 8])))
        if len(probes) == walks:
            break
    records = run(dat, directory, "walks", offset, probes) if probes else []
    count = 0
    routes = []
    support_sources = Counter()
    defects = {kind: [] for kind in CLASSES}
    for probe, record in zip(probes, records):
        if not record:
            continue
        route_counts = Counter()
        for number, step in enumerate(record["steps"], 1):
            count += 1
            for kind, defect in geometry.judge(step).items():
                route_counts[kind] += 1
                if kind == "phantom_support" and audit is not None:
                    physics_index, model_count, blockers = audit
                    world_index, _ = defect["engine_face"]
                    if world_index == physics_index:
                        support_sources["physics_bsp"] += 1
                    elif 0 <= world_index < model_count:
                        support_sources["other_world_model"] += 1
                    else:
                        support_sources["no_world_polygon"] += 1
                    end = np.asarray(step["end"])
                    bottom = end[1] - HALF[1]
                    if any(blockers.contacts(end, bottom - CONTACT, bottom + CONTACT)):
                        support_sources["blocker_under_footprint"] += 1
                defects[kind].append(dict(defect, step=number, seed=int(probe[2][0]),
                                          position=step["start"], walk_start=probe[1].tolist(),
                                          trace=step))

        routes.append([len(record["steps"]), *(route_counts[kind] for kind in CLASSES)])

    def summarize(rows):
        worst = {}
        for row in sorted(rows, key=lambda row: -row["size"]):
            location = tuple(round(value, 2) for value in row["position"])
            worst.setdefault(location, row)
            if len(worst) == 10:
                break
        return dict(count=len(rows), per_1000=1000 * len(rows) / count if count else None,
                    worst=list(worst.values()))

    return dict(steps=count, starts=len(probes), invalid=sum(record is None for record in records),
                routes=routes, phantom_support_sources=dict(support_sources),
                defects={kind: summarize(rows) for kind, rows in defects.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dat", type=Path)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--divergences", type=Path)
    parser.add_argument("--side", choices=("reference", "candidate"))
    args = parser.parse_args()
    if bool(args.divergences) != bool(args.side):
        parser.error("--divergences and --side must be provided together")
    started = time.perf_counter()
    try:
        audit = None
        if args.full:
            _, sections = inspect(args.dat)
            if not {"world models/BSP", "world tree", "collision blockers"} <= sections.keys():
                raise ValueError("world geometry or collision blockers could not be parsed")
            models, model = sections["world models/BSP"]
            offset = np.asarray(sections["world tree"][1])
            blockers = Geometry.from_polygons(sections["collision blockers"], offset)
            audit = (models.index(model), len(models), blockers)
        else:
            model, offset = load(args.dat)
        geometry = Geometry(model, offset)
        with tempfile.TemporaryDirectory(prefix="movement_", dir=ROOT / "build") as directory:
            result = sample(args.dat, geometry, model, offset, Path(directory),
                            *((24, 576, 64) if args.full else (12, 32, 16)), audit=audit)
        if args.divergences:
            rows = json.loads(args.divergences.read_text())
            result["divergences"] = [dict(seed=row["seed"], step=row["step"],
                                          category=row["category"], position=row[args.side]["start"],
                                          defects=geometry.judge(row[args.side]))
                                     for row in rows if row["category"] in {"b", "c"}]
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"INFO movement_quality unavailable ({error})")
        return 1
    result["seconds"] = round(time.perf_counter() - started, 2)
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    rates = " ".join(f"{kind}={item['per_1000']:.2f}/1000"
                     for kind, item in result["defects"].items() if result["steps"])
    print(f"INFO movement_quality steps={result['steps']} invalid_starts={result['invalid']}/{result['starts']} "
          f"{rates or 'no scorable walks'} ({result['seconds']:.2f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
