"""Measure native player-sized box walks against a shipped and repacked DAT."""
import argparse
import json
import math
from pathlib import Path
import random
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine_collision_oracle import ROOT, load, rays, run


def compare(reference, candidate, directory, steps):
    model, offset = load(reference)
    _, candidate_offset = load(candidate)
    sides = ((reference, offset), (candidate, candidate_offset))
    down = [("r", a, b) for axis, a, b in rays(model.box, offset) if axis == 1 and a[1] > b[1]]
    hits = run(reference, directory, "walk_rays", offset, down)
    up = np.array([0, 84, 0])
    sweep = np.array([0, 96, 0])
    drops = [("f", np.array(hit) + up, np.array(hit) + up - sweep) for hit in hits if hit]
    landings = [run(dat, directory, f"walk_drops_{i}", frame, drops)
                for i, (dat, frame) in enumerate(sides)]
    rng = random.Random(1153)
    probes = []
    for a, b in zip(*landings):
        if not (a and b and a["landed"] and b["landed"]):
            continue
        if min(a["support_normal"][1], b["support_normal"][1]) < 0.7:
            continue
        if math.dist(a["bottom"], b["bottom"]) > 0.05:
            continue
        start = np.array(a["bottom"]) + [0, 36.25, 0]
        for _ in range(4):
            probes.append(("w", start, np.array([rng.randrange(2**24), steps, 8])))
    if not probes:
        raise ValueError("No shared walkable starts")

    records = [[run(dat, directory, f"walk_{i}_{j}", frame, probes) for j in range(2)]
               for i, (dat, frame) in enumerate(sides)]
    trials = []
    for (_, start, settings), a, b in zip(probes, records[0][0], records[1][0]):
        distance = math.dist(a["position"], b["position"]) if a and b else None
        trials.append(dict(start=start.tolist(), seed=int(settings[0]), reference=a,
                           candidate=b, distance=distance))
    distances = [trial["distance"] for trial in trials if trial["distance"] is not None]
    if not distances:
        raise ValueError("No walks completed on both DATs")
    return dict(steps=steps, floor_launches=len(drops), shared_floor_starts=len(probes) // 4,
                paired=len(distances), asymmetric=sum((t["reference"] is None) !=
                (t["candidate"] is None) for t in trials),
                neither=sum(t["reference"] is None and t["candidate"] is None for t in trials),
                over_point_one=sum(d > 0.1 for d in distances),
                over_one=sum(d > 1 for d in distances),
                over_sixteen=sum(d > 16 for d in distances),
                median=float(np.median(distances)), p95=float(np.percentile(distances, 95)),
                maximum=max(distances),
                supported_both=sum(bool(t["reference"] and t["candidate"] and
                    not (t["reference"]["unsupported_steps"] or t["candidate"]["unsupported_steps"]))
                    for t in trials),
                replay_disagreements=[sum(a != b for a, b in zip(*runs)) for runs in records],
                trials=trials)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--steps", type=int, default=64, choices=range(1, 1025), metavar="1..1024")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="walk_", dir=ROOT / "build") as temporary:
        result = compare(args.reference, args.candidate, Path(temporary), args.steps)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print("INFO player_walk " + json.dumps({key: value for key, value in result.items() if key != "trials"}))


if __name__ == "__main__":
    main()
