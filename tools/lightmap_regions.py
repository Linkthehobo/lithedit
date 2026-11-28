"""Report connected regions of large baked-lightmap differences as JSON.

Material names are candidates from the render block's passes sharing a
polygon reference. Overhead hits are vertical main-BSP probes, independent
of the packer's point-light rays and any movable world models.
"""
import argparse
from collections import Counter, defaultdict
from itertools import product
from math import sqrt
import json
from pathlib import Path
from statistics import mean, median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "checks"))
sys.path.insert(0, str(ROOT / "tools"))
from lightmap_compare import SPACING, Surface, compare_surfaces, grid, read_surfaces
from convert_fomr_world import PARSER, SURF_CLIPLIGHT, SURF_INVISIBLE, SURF_SKY, cross, xyz


def clusters(samples):
    """Connect adjacent X/Z grid positions within one grid step vertically."""
    columns = defaultdict(list)
    for index, ((x, _, z), *_) in enumerate(samples):
        columns[x, z].append(index)

    remaining = set(range(len(samples)))
    for index in range(len(samples)):
        if index not in remaining:
            continue
        remaining.remove(index)
        component = [index]
        for current in component:
            x, y, z = samples[current][0]
            for dx, dz in product((-SPACING, 0, SPACING), repeat=2):
                for neighbor in columns.get((x + dx, z + dz), ()):
                    if neighbor in remaining and abs(y - samples[neighbor][0][1]) <= SPACING:
                        remaining.remove(neighbor)
                        component.append(neighbor)
        yield [samples[i] for i in component]


def source_details(path, columns):
    from kaitai_lithtech_dat_struct import LithtechDat

    with open(path, "rb") as stream:
        data = LithtechDat.from_io(stream)
        main = next(model for model in data.world_tree.world_models if model.world_info_flag & 16)
        def material(surface):
            index = surface.texture_index
            return main.texture_names[index] if index < len(main.texture_names) else ""

        surfaces = [main.surfaces[polygon.surface_index] for polygon in main.polygons]
        details = [(surface.flags, material(surface)) for surface in surfaces]
        overhead = defaultdict(list)
        for index, (polygon, (mask, texture)) in enumerate(zip(main.polygons, details)):
            if not (mask & (SURF_SKY | SURF_CLIPLIGHT)):
                continue
            points = [xyz(main.points[i]) for i in polygon.vertices_indices]
            for i in range(1, len(points) - 1):
                triangle = Surface((points[0], points[i], points[i + 1]), None, None)
                if abs(triangle.det) < 1e-7:
                    continue
                for ix, iz in product(grid(*triangle.bounds(0), SPACING), grid(*triangle.bounds(2), SPACING)):
                    x, z = (ix + 0.5) * SPACING, (iz + 0.5) * SPACING
                    if (x, z) not in columns:
                        continue
                    weights = triangle.weights(x, z)
                    if weights is not None:
                        kind = "sky" if mask & SURF_SKY else "invisible" if mask & SURF_INVISIBLE else "clip"
                        overhead[x, z].append((triangle.height(weights), kind, texture, index))
        return getattr(data.world.world_info_string, "data", ""), details, overhead


def describe(component, metadata, overhead):
    points, shipped, rebuilt, before, after, shift = zip(*component)

    def polygons(surfaces, details):
        records = Counter(s.source for s in surfaces)
        return [
            {
                "block": block, "section": section, "shader": shader,
                "polygon": polygon,
                "texture_candidates": [name.decode("ascii", "replace") for name in materials
                                       if not name.startswith(b"LightAnim_")],
                "bsp_texture": details[polygon][1] if polygon < len(details) else None,
                "flags": hex(details[polygon][0]) if polygon < len(details) else None,
                "samples": count,
            }
            for (block, section, shader, polygon, materials), count in records.most_common()
        ]

    def spacing(surface):
        (u0, v0), (u1, v1), (u2, v2) = surface.uv
        uv_area = abs((u1 - u0) * (v2 - v0) - (u2 - u0) * (v1 - v0))
        if not uv_area:
            return None
        width_exponent = (surface.atlas.width - 1).bit_length()
        height_exponent = (surface.atlas.height - 1).bit_length()
        padded_area = 1 << (width_exponent + height_exponent)
        world_area = sqrt(sum(component ** 2 for component in cross(surface.b, surface.c)))
        return sqrt(world_area / (uv_area * padded_area))

    def median_spacing(surfaces):
        values = [value for surface in surfaces if (value := spacing(surface)) is not None]
        return median(values) if values else None

    def cover(hits):
        labels = Counter()
        for x, y, z in points:
            hit = min((row for row in hits.get((x, z), ()) if row[0] > y + 0.5), default=None)
            labels[hit[1:] if hit else ("no hit", "", None)] += 1
        return [{"kind": kind, "texture": texture, "polygon": polygon, "samples": count}
                for (kind, texture, polygon), count in labels.most_common()]

    return {
        "bounds": [list(map(min, zip(*points))), list(map(max, zip(*points)))],
        "samples": len(points),
        "mean_signed": mean(shift),
        "shipped_rgb": list(map(mean, zip(*before))),
        "rebuilt_rgb": list(map(mean, zip(*after))),
        "median_world_units_per_texel": list(map(median_spacing, (shipped, rebuilt))),
        "vertical_cover": [cover(hits) for hits in overhead],
        "shipped": polygons(shipped, metadata[0]),
        "rebuilt": polygons(rebuilt, metadata[1]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shipped", type=Path)
    parser.add_argument("rebuilt", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(PARSER))
    paths = (args.shipped, args.rebuilt)
    samples = []

    def collect(point, shipped, rebuilt, before, after, shift):
        if abs(shift) > 32:
            samples.append((point, shipped, rebuilt, before, after, shift))

    result = compare_surfaces(*map(read_surfaces, paths), observe=collect)
    columns = {(x, z) for (x, _, z), *_ in samples}
    world_info, metadata, overhead = zip(*(source_details(path, columns) for path in paths))
    regions = sorted(clusters(samples), key=len, reverse=True)
    print(json.dumps({
        "comparison": result,
        "world_info": world_info,
        "over_32": len(samples),
        "darker": sum(row[-1] < 0 for row in samples),
        "clusters": [describe(region, metadata, overhead) for region in regions],
    }, indent=2))


if __name__ == "__main__":
    main()
