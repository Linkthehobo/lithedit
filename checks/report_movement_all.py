"""Write the all-map movement report from full movement_quality JSON runs."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from movement_quality import CLASSES


def intervals(routes):
    """Resample complete routes. Bound all-zero/all-one samples at route resolution."""
    routes = np.asarray(routes, dtype=np.int64).reshape(-1, 1 + len(CLASSES))
    if not len(routes):
        return [None] * len(CLASSES)
    rng = np.random.default_rng(1153)
    choices = rng.integers(len(routes), size=(10000, len(routes)))
    sampled_steps = routes[choices, 0].sum(axis=1)
    total_steps = routes[:, 0].sum()
    boundary = 1000 * (1 - 0.025 ** (1 / len(routes)))
    estimates = []
    for column in range(1, routes.shape[1]):
        counts = routes[:, column]
        rate = 1000 * counts.sum() / total_steps
        sampled = 1000 * counts[choices].sum(axis=1) / sampled_steps
        low, high = np.quantile(sampled, [0.025, 0.975])
        # A zero-width bootstrap interval cannot describe an unobserved defect.
        if rate == 0:
            high = boundary
        elif rate == 1000:
            low = 1000 - boundary
        estimates.append((rate, low, high))
    return estimates


def format_interval(estimate):
    if estimate is None:
        return "No valid routes"
    rate, low, high = estimate
    return f"{rate:.2f} [{low:.2f}, {high:.2f}]"


def report(summary, samples):
    with summary.open(encoding="utf-8-sig", newline="") as stream:
        names = [row["Map"].split("/", 1)[1] for row in csv.DictReader(stream)
                 if row["Map"].startswith("fomr/")]
    if not names or len(set(names)) != len(names):
        raise ValueError("Expected unique FoM:R maps in the sweep summary")
    lines = [
        "# Movement quality across FoM:R maps",
        "",
        f"FoM:R snapshot 2026-11-18 versus Terrain repacks from sweep {summary.parent.name}.",
        "Each DAT was sampled independently using a 24×24 grid, four ray-start heights,",
        "up to 576 walk starts, and 64 steps per accepted route. The fast check uses",
        "a 12×12 grid, up to 32 starts, and 16 steps.",
        "",
        "Rates are defects per 1,000 completed steps. Brackets are nominal 95% intervals",
        "from 10,000 bootstrap resamples of whole routes. All-zero and all-one samples",
        "use the exact binomial endpoint at route resolution, treating an affected route",
        "as potentially affected on every step. Neighboring routes can overlap. The intervals",
        "describe sampling variability under the route-resampling model. The two DATs may",
        "accept different starts, so this compares sampled routes and does not isolate a",
        "builder effect on identical routes. Flags require the repack's lower bound to exceed",
        "the shipped upper bound. These are per-class intervals without a multiple-testing adjustment.",
        "",
        "| Map | Shipped steps / routes | Repack steps / routes |",
        "| --- | ---: | ---: |",
    ]
    data = {}
    sources = {"shipped": Counter(), "repack": Counter()}
    for name in names:
        rows = {}
        for side in sources:
            row = json.loads((samples / f"{name}.{side}.json").read_text())
            routes = row["routes"]
            if (sum(route[0] for route in routes) != row["steps"]
                    or len(routes) != row["starts"] - row["invalid"]):
                raise ValueError(f"{name} {side} route totals disagree")
            for column, kind in enumerate(CLASSES, 1):
                if sum(route[column] for route in routes) != row["defects"][kind]["count"]:
                    raise ValueError(f"{name} {side} {kind} totals disagree")
            audit = row["phantom_support_sources"]
            if sum(audit.get(key, 0) for key in ("physics_bsp", "other_world_model", "no_world_polygon")) != row["defects"]["phantom_support"]["count"]:
                raise ValueError(f"{name} {side} phantom attribution is incomplete")
            sources[side].update(audit)
            rows[side] = (row["steps"], len(routes), intervals(routes))
        shipped, repack = rows["shipped"], rows["repack"]
        lines.append(f"| {name} | {shipped[0]:,} / {shipped[1]:,} | {repack[0]:,} / {repack[1]:,} |")
        data[name] = shipped[2], repack[2]
    for column, kind in enumerate(CLASSES):
        lines.extend(["", f"## {kind.replace('_', ' ').capitalize()}", "",
                      "| Map | Shipped rate [95% CI] | Repack rate [95% CI] | Repack worse |",
                      "| --- | ---: | ---: | --- |"])
        for name, (shipped, repack) in data.items():
            a, b = shipped[column], repack[column]
            flag = "**Yes**" if a and b and b[1] > a[2] else ""
            lines.append(f"| {name} | {format_interval(a)} | {format_interval(b)} | {flag} |")
    lines.extend(["", "## Phantom-support attribution", "",
                  "For each reported phantom contact, the engine's polygon handle identifies",
                  "the supporting BSP. The blocker check clips collision-blocker polygons",
                  "to the final footprint and tests the same vertical contact band.",
                  "Blocker overlap is counted independently of the engine handle.", "",
                  "| DAT | PhysicsBSP | Other world model | No world polygon | Blocker under footprint |",
                  "| --- | ---: | ---: | ---: | ---: |"])
    for side, counts in sources.items():
        numbers = " | ".join(f"{counts[key]:,}" for key in
                             ("physics_bsp", "other_world_model", "no_world_polygon", "blocker_under_footprint"))
        lines.append(f"| {side.capitalize()} | {numbers} |")
    total = sum(counts[key] for counts in sources.values() for key in
                ("physics_bsp", "other_world_model", "no_world_polygon"))
    physics = sum(counts["physics_bsp"] for counts in sources.values())
    if total:
        lines.extend(["", f"PhysicsBSP accounts for {physics:,} of {total:,} "
                      f"flagged support contacts ({physics / total:.1%})."])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("samples", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(report(args.summary, args.samples), encoding="utf-8")


if __name__ == "__main__":
    main()
