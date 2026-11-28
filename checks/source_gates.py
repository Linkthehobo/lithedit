"""Check that a base-aware edit preserves brush properties and lighting coverage."""
import argparse
from collections import defaultdict
from math import hypot
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "checks"))

from handover_source import field, matched, parse, unquote
from jupiter_render_gate import VERT, check
from lightmap_compare import Atlas, decode, luminance

PROPERTIES = (
    "Type", "Lighting", "Visible", "ReceiveLight", "ReceiveShadows",
    "ReceiveSunlight", "ClipLight", "CastShadowMesh", "Detail", "NotAStep",
    "RenderGroup",
)


def brushes(sections):
    (proplists,) = field(sections, "globalproplist")
    (root,) = field(sections, "nodehierarchy")
    pending = [root]
    while pending:
        node = pending.pop()[1:]
        children = field(node, "childlist")
        if children:
            pending.extend(reversed(children[0]))
        if field(node, "type") != ("brush",):
            continue
        (pid,) = field(field(node, "properties"), "propid")
        properties = {unquote(prop[1]): field(prop, "data") for prop in proplists[int(pid)][1]}
        (index,) = field(node, "brushindex")
        (node_id,) = field(node, "nodeid")
        name = unquote(properties.get("Name", ('""',))[0])
        yield name or f"Brush #{int(node_id)}", int(index), properties


def brush_properties(path):
    grouped = defaultdict(list)
    for name, _, properties in brushes(parse(path)):
        grouped[name].append({key: properties[key] for key in PROPERTIES if key in properties})
    return grouped


def brush_property_problems(base: Path, edited: Path) -> list[str]:
    before, after = map(brush_properties, (base, edited))
    problems = []
    for name in before.keys() & after.keys():
        _, _, pairs = matched(before[name], after[name])
        for old, new in pairs:
            changed = [key for key in PROPERTIES if old.get(key) != new.get(key)]
            if changed:
                problems.append(f"brush properties: {name}: changed {', '.join(changed)}")
    return sorted(problems)


def object_properties(path):
    sections = parse(path)
    (proplists,) = field(sections, "globalproplist")
    (root,) = field(sections, "nodehierarchy")
    pending = [root]
    rows = {}
    while pending:
        node = pending.pop()[1:]
        children = field(node, "childlist")
        if children:
            pending.extend(reversed(children[0]))
        if field(node, "type") != ("object",):
            continue
        (node_id,) = field(node, "nodeid")
        props = field(node, "properties")
        (pid,) = field(props, "propid")
        (class_name,) = field(props, "name")
        node_id = int(node_id)
        if node_id in rows:
            raise ValueError(f"Duplicate object ID {node_id}")
        entries = proplists[int(pid)][1]
        rows[node_id] = (class_name, {unquote(prop[1]): (prop[0], prop[2], field(prop, "data"))
                                    for prop in entries})
    return rows


def object_property_problems(base, edited, *, allowed=None, added=(), removed=(), templates=None):
    before, after = map(object_properties, (base, edited))
    allowed = allowed or {}
    problems = []
    if after.keys() - before.keys() != set(added) or before.keys() - after.keys() != set(removed):
        problems.append("object properties: unexpected objects added or removed")
    origins = {node_id: before[node_id] for node_id in before.keys() & after.keys()}
    if templates:
        new_ids = after.keys() - before.keys()
        if templates.keys() - new_ids:
            problems.append("object properties: template check must target a new object")
        origins.update({node_id: templates[node_id] for node_id in templates.keys() & new_ids})
    for node_id, (old_class, old) in origins.items():
        new_class, new = after[node_id]
        if old_class != new_class or old.keys() != new.keys():
            problems.append(f"object properties: {node_id}: class or property set changed")
            continue
        permitted = allowed.get(node_id, ())
        for key, entry in old.items():
            if entry[:2] != new[key][:2] or (entry != new[key] and key not in permitted):
                problems.append(f"object properties: {node_id}: {key} changed")
    return sorted(problems)


# Baked RGB uses 0-255. In the Andromeda Preview proof, the broken
# build was below 1 throughout; 4 also allows near-black quantization noise.
BLACK_LUMINANCE = 4
MINIMUM_COVERAGE = 0.5
# Centroids of four equal-area subdivisions of a triangle.
SAMPLE_WEIGHTS = ((4, 1, 1), (1, 4, 1), (1, 1, 4), (2, 2, 2))


def lighting_coverage(path: Path) -> tuple[int, int]:
    """Count lit and total lightmapped main-world polygons."""
    weighted_light = defaultdict(float)
    areas = defaultdict(float)

    def section(data, vertex_start, triangles, width, height, compressed, location, materials):
        atlas = Atlas(width, height, decode(width, height, compressed))
        for a, b, c, polygon in triangles:
            vertices = [struct.unpack_from("<5f", data, vertex_start + VERT * i)
                        for i in (a, b, c)]
            x, y, z = (q - p for p, q in zip(vertices[0][:3], vertices[1][:3]))
            u, v, w = (q - p for p, q in zip(vertices[0][:3], vertices[2][:3]))
            area = hypot(y*w - z*v, z*u - x*w, x*v - y*u)
            if not area:
                continue
            light = 0.0
            for weights in SAMPLE_WEIGHTS:
                uv = [sum(vertex[i] * weight for vertex, weight in zip(vertices, weights)) / 6
                      for i in (3, 4)]
                light += luminance(atlas.sample(*uv))
            # The same source polygon can be split across triangles and blocks.
            weighted_light[polygon] += area * light / len(SAMPLE_WEIGHTS)
            areas[polygon] += area

    result = check(path, lightmapped=section)
    if not result.startswith("ok "):
        raise ValueError(f"{path}: {result}")
    return sum(weighted_light[p] >= area * BLACK_LUMINANCE for p, area in areas.items()), len(areas)


def render_problems(dat: Path, base_dat: Path | None = None) -> list[str]:
    lit, total = lighting_coverage(dat)
    if not total:
        return ["lighting coverage: no lightmapped main-world polygons"]
    base_lit, base_total = lighting_coverage(base_dat) if base_dat else (0, 0)
    base_coverage = base_lit / base_total if base_total else 0
    minimum = MINIMUM_COVERAGE * base_coverage if base_coverage else MINIMUM_COVERAGE
    coverage = lit / total
    if coverage < minimum:
        baseline = f"; base {base_coverage:.2%}" if base_coverage else ""
        return [f"lighting coverage: {lit:,}/{total:,} lit ({coverage:.2%}; "
                f"minimum {minimum:.2%}{baseline})"]
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--edited", type=Path, required=True)
    parser.add_argument("--dat", type=Path)
    parser.add_argument("--base-dat", type=Path)
    parser.add_argument("--brush-and-lighting-only", action="store_true",
                        help="Use a shipped base for brush and lighting comparisons of authored worlds")
    args = parser.parse_args()

    problems = []
    try:
        problems.extend(brush_property_problems(args.base, args.edited))
        if not args.brush_and_lighting_only:
            problems.extend(object_property_problems(args.base, args.edited))
        if args.dat:
            problems.extend(render_problems(args.dat, args.base_dat))
    except (OSError, ValueError, IndexError, struct.error) as error:
        problems.append(f"source gates: {error}")
    for problem in problems:
        print(problem)
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
