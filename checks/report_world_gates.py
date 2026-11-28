"""Summarize batch_world_gates.py output as a Markdown report."""
from collections import Counter
import json
from pathlib import Path


def main():
    root = Path("build/gates")
    rows = [json.loads(line) for line in (root / "results.jsonl").read_text().splitlines()]
    groups = [[row for row in rows if row["source"] == source and row["map"] != "DominionExodus"]
              for source in ("shipped", "converter", "SDK")]
    lines = [
        "# Server-section gates", "",
        "Reproduce with `python -I checks/batch_world_gates.py` and "
        "`python -I checks/report_world_gates.py` from LithEdit.", "",
        "DominionExodus is v70 and is excluded. All probes and comparisons used local DAT files.", "",
        "| Section | Shipped | Converter | SDK |", "| --- | ---: | ---: | ---: |",
    ]
    for name in groups[0][0]["status"]:
        counts = " | ".join(f"{sum(row['status'].get(name) == '' for row in group)}/{len(group)}"
                            for group in groups)
        lines.append(f"| {name} | {counts} |")
    lines += ["", "## Loader diagnostics", ""]
    for group in groups:
        anomalies = Counter()
        max_deviation = 0
        for row in group:
            for details in row["geometry"].values():
                max_deviation = max(max_deviation, details.get("max plane deviation", 0))
                anomalies.update({key: value for key, value in details.items() if not key.startswith("max ")})
            for name, failure in row["status"].items():
                if failure:
                    lines.append(f"- {row['source']} {row['map']} / {name} — {failure}")
        lines.append(f"- {group[0]['source']} geometry warnings — {dict(anomalies)}. "
                     f"Maximum plane residual {max_deviation:.3f} world units.")
    lines += [
        "", "## Semantic comparisons", "",
        "Physics area is in squared world units. Solid volume is estimated in cubed world "
        "units within shipped physics bounds, using three axis grids of 24×24 lines each. "
        "Each line is read in both directions. A collision probe measures the first BSP entry "
        "into solid after free space, with a four-unit tolerance. The hit-only column excludes "
        "double misses. These probes cover static physics BSP occupancy. Dynamic world models "
        "and collision-blocker sweeps require separate runtime tests.", "",
        "Model counts show removed / added / common with changed bounds. Object counts compare "
        "class and sorted property records including flags and payload bytes, preserving multiplicity. "
        "JSONL contains exact object-byte equality, model names and changed bounds.", "",
        "| Map | Source | Physics polys | Area | Solid volume estimate | Rays | Hit rays | Models | Objects removed/added | Exact bytes |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    ranked = []
    for row in rows:
        m = row.get("comparison")
        if m is None:
            if row["source"] != "shipped":
                lines.append(f"| {row['map']} | {row['source']} | unavailable | | | | | | | |")
            continue
        count = " → ".join(f"{x:,}" for x in m["polygons"])
        area = " → ".join(f"{x:.3g}" for x in m["area"])
        volume = " → ".join(f"{x:.3g}" for x in m["solid_volume_estimate"])
        match, total = m["rays"]
        hit_match, hit_total = m["hit_rays"]
        model = "/".join(str(len(m[key])) for key in
                         ("models_removed", "models_added", "model_bounds_changed"))
        hit = f"{hit_match/hit_total:.1%} ({hit_total:,})" if hit_total else "—"
        lines.append(f"| {row['map']} | {row['source']} | {count} | {area} | {volume} | "
                     f"{match/total:.1%} | {hit} | {model} | "
                     f"{m['objects_removed']}/{m['objects_added']} | {m['object_bytes_equal']} |")
        if hit_total:
            ranked.append((hit_match/hit_total, row["source"], row["map"]))
    lines += ["", "### Lowest agreement on hit rays", ""]
    lines += [f"- {source} {name} — {ratio:.1%}" for ratio, source, name in sorted(ranked)[:8]]

    lines += [
        "", "## Diagnosis", "",
        "- The converter changes collision inputs before packing. In "
        "`tools/convert_fomr_world.py::reconstruct`, BSP faces without usable render matches "
        "can become Blocker brushes, while unmatched render triangles become RenderOnly. "
        "`tools/PreProcessor/PreWorld.cpp::CPreMainWorld::CollectBlockerPolys` removes "
        "physics blocker faces from the BSP and writes them into the collision blocker section. "
        "Ceresdelta goes from 164 to 15,622 collision blockers and Paris from 510 to 7,707. "
        "Their SDK compiles retain 164 and 510 respectively. CloneFac moves from zero to 162. "
        "This establishes a converter classification error before BSP regeneration. Its share "
        "of the remaining collision differences requires a controlled pack with the original "
        "collision classes retained.",
        "- Every compiled terrain map lost the shipped named BSPs. The converter nests brushes "
        "under matching object names and puts unmatched brushes at the root. "
        "`FindWorldModel.cpp::IsWorldModel` only recognizes classes with "
        "`CF_WORLDMODEL` in the project's Object.lto. Preserve BSP ownership and verify "
        "the source hierarchy and class flags at that boundary. Paris alone is missing 800 BSPs.",
        "- Exact object bytes matched in zero of 39 comparisons. The existing Ceresdelta oracle "
        "retains all identities and attributes its 131 changed properties to raw integer, "
        "rotation and vector values. Reconcile native object serialization with the original "
        "records before claiming lossless object round trips.",
        "- SDK comparisons combine ER source differences and a new pack. Their results cannot "
        "isolate PreProcessor behavior. Parse and compare authored brush classifications, "
        "then use a fixed-input pack to separate packing effects from reconstruction effects.",
        "- Geometry tolerances of 0.25 world units for plane residual and 0.002 for squared "
        "normal length are diagnostics, because shipped data exceeds both. Legacy leaf "
        "visibility list payloads are length-checked and skipped by WorldBsp::Load. The runtime "
        "does not interpret them as polygon lists. Node polygon indices and leaf aliases are checked.",
    ]
    (root / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
