"""Compare native rays, native MoveObject drops, and static box-floor contacts."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collision_polygon_oracle import PolygonOracle, load, rays

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "tools"))
from guard import guard_path


def run(world, directory, name, offset, probes):
    stage = directory / "Worlds"
    stage.mkdir(exist_ok=True)
    world_name = f"{directory.name}_{name}"
    shutil.copyfile(world, stage / f"{world_name}.dat")
    commands = directory / f"{name}.txt"
    results = directory / f"{name}.json"
    with commands.open("w", encoding="ascii") as stream:
        for kind, start, end in probes:
            coordinates = (*(start - offset), *(end if kind in {"w", "t"} else end - offset))
            stream.write(kind + " " + " ".join(f"{x:.9g}" for x in coordinates) + "\n")
    env = dict(os.environ, LITHEDIT_PROBE_INPUT=str(commands), LITHEDIT_PROBE_OUTPUT=str(results))
    process = subprocess.run([
        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
        str(ROOT / "tools/run_world.ps1"), "-World", world_name,
        "-WorldRoot", str(directory), "-QuitAfterLoad", "-TimeoutSeconds", "120",
    ], env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
       creationflags=subprocess.CREATE_NO_WINDOW)
    if not results.is_file():
        log = ROOT / "run" / f"{world_name}.log"
        raise RuntimeError(f"{world}: engine produced no samples. See {log}. "
                           f"{process.stderr.decode(errors='replace')}")
    records = json.loads(results.read_text())
    if len(records) != len(probes):
        raise ValueError(f"{world}: expected {len(probes)} records, got {len(records)}")
    def in_source_frame(point):
        return tuple(p + float(o) for p, o in zip(point, offset))

    for index, record in enumerate(records):
        if isinstance(record, dict):
            key = "position" if "position" in record else "bottom"
            record[key] = in_source_frame(record[key])
            for step in record.get("steps", ()):
                for field in ("start", "target", "horizontal", "end"):
                    step[field] = in_source_frame(step[field])
        elif record is not None:
            records[index] = in_source_frame(record)
    return records


def clip_footprint_edge(vertices, axis, limit, direction):
    """Clip a polygon against one vertical side of the box footprint."""
    clipped = []
    for previous, current in zip(vertices[-1:] + vertices[:-1], vertices):
        before = direction * (previous[axis] - limit)
        after = direction * (current[axis] - limit)
        if (before >= 0) != (after >= 0):
            clipped.append(previous + (current - previous) * (before / (before - after)))
        if after >= 0:
            clipped.append(current)
    return clipped


class FloorContacts(PolygonOracle):
    half_dims = np.array([16, 36, 16])

    def sample(self, center, end_bottom):
        """Return (clear, landing height) for the static main-world surfaces.

        Clip to the full X/Z footprint so an off-center ledge or the high edge
        of a slope can support the box. Use vertices in source coordinates so
        BSP splitting planes, traversal order and movement retries do not
        determine the landing height.
        """
        if not self.vertices:
            return True, None
        low, high = center - self.half_dims, center + self.half_dims
        sweep_low = (low[0], end_bottom, low[2])
        nearby = np.all(self.bounds[:, 0] <= high, axis=1)
        nearby &= np.all(self.bounds[:, 1] >= sweep_low, axis=1)
        landing = None
        for index in np.flatnonzero(nearby):
            vertices = list(self.vertices[index])
            for axis in (0, 2):
                vertices = clip_footprint_edge(vertices, axis, low[axis], 1)
                vertices = clip_footprint_edge(vertices, axis, high[axis], -1)
            if not vertices:
                continue
            min_y = min(vertex[1] for vertex in vertices)
            max_y = max(vertex[1] for vertex in vertices)
            if min_y < high[1] and max_y > low[1]:
                return False, None
            if self.normals[index, 1] > 0 and end_bottom <= max_y <= low[1]:
                landing = max_y if landing is None else max(landing, max_y)
        return True, landing


def compare_engine_floors(reference, candidate, directory, offsets, placements):
    """Replay native start validation and MoveObject in fresh processes."""
    sides = (("reference", reference, offsets[0]), ("candidate", candidate, offsets[1]))

    def replay(tag, world, offset, probes, phase):
        if not probes:
            return [], []
        return tuple(run(world, directory, f"{tag}_{phase}_{index}", offset, probes)
                     for index in range(2))

    checks = [replay(*side, placements, "validate") for side in sides]
    valid = []
    counts = [0, 0, 0]
    mismatches = []
    for (_, start, end), a, b in zip(placements, checks[0][0], checks[1][0]):
        clear_a, clear_b = a is not None, b is not None
        if clear_a and clear_b:
            valid.append(("f", start, end))
        elif clear_a != clear_b:
            counts[1] += 1
            mismatches.append(dict(kind="f_start", start=list(start),
                                   reference=clear_a, candidate=clear_b))

    drops = [replay(*side, valid, "drop") for side in sides]
    counts[2] = len(valid)
    for (_, start, end), a, b in zip(valid, drops[0][0], drops[1][0]):
        landed_a = bool(a and a["landed"])
        landed_b = bool(b and b["landed"])
        if landed_a or landed_b:
            counts[1] += 1
            if landed_a and landed_b and abs(a["bottom"][1] - b["bottom"][1]) <= 1:
                counts[0] += 1
            else:
                mismatches.append(dict(kind="f", start=list(start), end=list(end),
                                       reference=a, candidate=b))

    repeatability = {}
    for (tag, _, _), validations, landings in zip(sides, checks, drops):
        repeatability[tag] = [
            sum(a != b for a, b in zip(*validations)) + sum(a != b for a, b in zip(*landings)),
            len(placements) + len(valid),
        ]
    return counts, repeatability, mismatches


def compare(reference, candidate, directory):
    model, offset = load(reference)
    candidate_model, candidate_offset = load(candidate)
    segments = list(rays(model.box, offset))
    probes = [("r", a, b) for _, a, b in segments]
    a = run(reference, directory, "reference", offset, probes)
    b = run(candidate, directory, "candidate", candidate_offset, probes)
    left = FloorContacts(model, offset)
    right = FloorContacts(candidate_model, candidate_offset)

    ray_hits = [0, 0, len(segments)]
    floors = [0, 0, 0]
    mismatches = []
    rejected = []
    placements = []
    no_landing = 0
    for (axis, start, end), x, y in zip(segments, a, b):
        if x is not None or y is not None:
            ray_hits[1] += 1
            if x is not None and y is not None and math.dist(x, y) <= 4:
                ray_hits[0] += 1
            else:
                mismatches.append(dict(kind="r", start=list(start), end=list(end),
                                       reference=x, candidate=y))
        if axis != 1 or start[1] <= end[1] or x is None:
            continue
        launch = start.copy()
        launch[1] = x[1] + left.half_dims[1] + 48
        end_bottom = x[1] - 48
        target = launch.copy()
        target[1] = end_bottom + left.half_dims[1]
        placements.append(("v", launch, target))
        clear_a, height_a = left.sample(launch, end_bottom)
        clear_b, height_b = right.sample(launch, end_bottom)
        if not (clear_a and clear_b):
            rejected.append(dict(start=list(launch), reference_clear=clear_a, candidate_clear=clear_b))
            if clear_a != clear_b:
                floors[1] += 1
                mismatches.append(dict(kind="geometry_start", start=list(launch),
                                       reference=clear_a, candidate=clear_b))
            continue
        floors[2] += 1
        if height_a is None and height_b is None:
            no_landing += 1
            continue
        floors[1] += 1
        if height_a is not None and height_b is not None and abs(height_a - height_b) <= 1:
            floors[0] += 1
        else:
            mismatches.append(dict(kind="geometry_floor", start=list(launch), end_bottom=end_bottom,
                                   reference=height_a, candidate=height_b))
    engine, repeatability, engine_mismatches = compare_engine_floors(
        reference, candidate, directory, (offset, candidate_offset), placements)
    return dict(ray_hits=ray_hits, floors_geometry=floors, floors_engine=engine,
                engine_replay=repeatability, mismatches=mismatches + engine_mismatches,
                reference_hits=a, candidate_hits=b, invalid_starts=rejected, no_landing=no_landing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--gate", action="store_true")
    args = parser.parse_args()
    if args.output:
        try:
            guard_path(args.output)
            if args.output.resolve() in {args.reference.resolve(), args.candidate.resolve()}:
                raise ValueError("the output must differ from the input DATs")
        except (PermissionError, ValueError) as exc:
            parser.error(f"--output: {exc}")
    with tempfile.TemporaryDirectory(prefix="probe_", dir=ROOT / "build") as temporary:
        result = compare(args.reference, args.candidate, Path(temporary))
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    failed = False
    replay = result["engine_replay"]
    deterministic = all(different == 0 and total > 0 for different, total in replay.values())
    for key in ("ray_hits", "floors_geometry", "floors_engine"):
        matched, informative, total = result[key]
        passed = informative > 0 and matched == informative
        enforce = args.gate and (key != "floors_engine" or deterministic)
        failed |= enforce and not passed
        label = ("PASS" if passed else "FAIL") if enforce else "INFO"
        detail = ""
        if key == "floors_engine":
            rates = ", ".join(
                f"{side} {different}/{count} ({different / count:.2%})" if count else f"{side} no probes"
                for side, (different, count) in replay.items()
            )
            detail = f"; self-disagreement: {rates}"
        probe_type = "ray probes" if key == "ray_hits" else "drop probes"
        print(f"{label} {key}: {matched}/{informative} agree ({total} {probe_type}){detail}")
    print(f"INFO invalid geometry floor starts: {len(result['invalid_starts'])}")
    return int(args.gate and failed)


if __name__ == "__main__":
    sys.exit(main())
