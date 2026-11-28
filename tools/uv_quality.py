"""Measure shipped render UVs against mappings selected by the converter.

Errors are in texels and allow one whole-tile offset per axis per triangle.
Samples without finite UVs or emitted geometry are counted separately.
usage: python -I tools/uv_quality.py <world.dat> [<world.dat> ...] [--json out.json]
"""
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import convert_fomr_world as cv  # noqa: E402


def measure(dat):
    from kaitai_lithtech_dat_struct import LithtechDat
    data = LithtechDat.from_file(str(dat))
    main = next(m for m in data.world_tree.world_models if m.world_info_flag & 16)
    source_triangles = sum(bool(texture) for _, texture, _, _
                           in cv.render_faces(data.render_data.render_nodes))
    errors = []
    stats = defaultdict(int)

    def observe(mapping, sample):
        texture, points, uv = sample
        if all(math.isfinite(value) for pair in uv for value in pair):
            errors.append(cv.mapping_error(mapping, points, uv, cv.texture_size(texture)))

    for _ in cv.reconstruct(main, data.render_data.render_nodes, stats, observe):
        pass
    errors.sort()
    return {
        "triangles": len(errors),
        "unmeasured_triangles": source_triangles - len(errors),
        "over_1_texel": sum(e > 1 for e in errors),
        "over_16_texels": sum(e > 16 for e in errors),
        "p99": errors[int(len(errors) * 0.99)] if errors else None,
        "stats": dict(stats),
    }


def main():
    args = sys.argv[1:]
    out = None
    if "--json" in args:
        out = args[args.index("--json") + 1]
        args = [a for a in args if a not in ("--json", out)]
    sys.path.insert(0, str(cv.PARSER))
    report = {}
    for path in map(Path, args):
        report[path.stem] = r = measure(path)
        print(f"{path.stem}: tris={r['triangles']} >1tx={r['over_1_texel']} "
              f"unmeasured={r['unmeasured_triangles']} {r['stats']}")
    if out:
        Path(out).write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
