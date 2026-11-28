"""Replay native player-box walks and record first divergent moves (INFO only)."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine_collision_oracle import ROOT, load, run

EPSILON = 0.01


def outcome(step):
    horizontal = step["horizontal"]
    if math.dist(horizontal, step["target"]) <= EPSILON:
        movement = "free"
    elif math.dist(horizontal[::2], step["start"][::2]) <= EPSILON:
        movement = "blocked"
    else:
        movement = "slid"
    return dict(step, movement=movement, landing="landed" if step["support"] else "fell")


def first_difference(reference, candidate):
    if reference is None or candidate is None:
        return None
    for index, (a, b) in enumerate(zip(reference["steps"], candidate["steps"]), 1):
        distance = math.dist(a["end"], b["end"])
        if distance <= EPSILON:
            continue
        a, b = outcome(a), outcome(b)
        moves = {a["movement"], b["movement"]}
        if bool(a["support"]) != bool(b["support"]):
            category = "c"
        elif moves == {"blocked", "free"}:
            category = "b"
        elif distance < 1 and "slid" in moves:
            category = "a"
        else:
            category = "d"
        return dict(step=index, distance=distance, category=category,
                    reference=a, candidate=b)
    return None


def replay(reference, candidate, previous, trials, directory):
    probes = [("t", np.asarray(t["start"]), np.asarray([t["seed"], trials["steps"], 8]))
              for t in trials["trials"]]
    walks = [run(dat, directory, f"trace_{i}", load(dat)[1], probes)
             for i, dat in enumerate((reference, candidate, previous))]
    differences = []
    for trial, a, b, old in zip(trials["trials"], *walks):
        for label, actual in (("reference", a), ("candidate", b)):
            endpoint = {key: actual[key] for key in ("position", "unsupported_steps")} if actual else None
            if endpoint != trial[label]:
                if (not endpoint or not trial[label]
                        or math.dist(endpoint["position"], trial[label]["position"]) > 1e-8
                        or endpoint["unsupported_steps"] != trial[label]["unsupported_steps"]):
                    raise ValueError(f"Trace changed {label} result for seed {trial['seed']}")
        first = first_difference(a, b)
        if first:
            step = first["step"] - 1
            differences.append(dict(first, start=trial["start"], seed=trial["seed"],
                                    endpoint_distance=trial["distance"],
                                    previous=outcome(old["steps"][step]) if old else None,
                                    previous_first=first_difference(a, old)))
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("reference", "candidate", "previous", "trials", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="wtrace_", dir=ROOT / "build") as directory:
        differences = replay(args.reference, args.candidate, args.previous,
                             json.loads(args.trials.read_text()), Path(directory))
    args.output.write_text(json.dumps(differences, indent=2) + "\n")
    print("INFO first walk divergence", dict(sorted(Counter(r["category"] for r in differences).items())))


if __name__ == "__main__":
    main()
