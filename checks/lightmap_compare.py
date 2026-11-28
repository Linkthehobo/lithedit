"""Compare baked main-world lightmaps at fixed world-space floor samples."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from math import ceil, floor, hypot
from pathlib import Path
from statistics import mean, median
import struct
import sys

# Also support the workflow's python -I invocation.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from jupiter_render_gate import VERT, check
else:
    from .jupiter_render_gate import VERT, check

SPACING = 64
PLANE_TOLERANCE = 0.5


def decode(width, height, data):
    # Jupiter runtime/shared/src/lightmap_compress.cpp:162-224
    if width < 1 or height < 1:
        raise ValueError("invalid lightmap dimensions")
    expected = width * height * 3
    pixels = bytearray()
    cursor = 0
    while cursor < len(data):
        tag = data[cursor]
        count = (tag & 127) + 1
        repeat = bool(tag & 128)
        size = 3 if repeat else 3 * count
        end = cursor + 1 + size
        if end > len(data) or len(pixels) + 3 * count > expected:
            raise ValueError("invalid lightmap span")
        span = data[cursor + 1:end]
        pixels.extend(span * count if repeat else span)
        cursor = end
    if len(pixels) != expected:
        raise ValueError("incomplete lightmap")
    return bytes(pixels)


@dataclass(frozen=True)
class Atlas:
    width: int
    height: int
    pixels: bytes

    def sample(self, u, v):
        # Jupiter runtime/render_a/src/sys/d3d/d3d_rendershader_lightmap.cpp:73-87,
        # 162-177 and 222-231. UV0 addresses the padded texture. Stored rows
        # have the unpadded pitch. Jupiter runtime/shared/src/pixelformat.cpp:258-266
        # reads RGB bytes and swaps red/blue for the destination texture.
        # See Jupiter
        # tools/PreProcessor/Packer_PC/PCLMPacker.cpp:498-513 and :651-665
        # for the atlas UV normalization and border removal.
        pitch = 1 << (self.width - 1).bit_length()
        rows = 1 << (self.height - 1).bit_length()
        x = min(self.width - 1, max(0, floor(u * pitch)))
        y = min(self.height - 1, max(0, floor(v * rows)))
        offset = 3 * (y * self.width + x)
        return tuple(self.pixels[offset:offset + 3])


class Surface:
    def __init__(self, positions, uv, atlas):
        self.positions = positions
        self.uv = uv
        self.atlas = atlas
        a, b, c = positions
        self.b = tuple(q - p for p, q in zip(a, b))
        self.c = tuple(q - p for p, q in zip(a, c))
        bx, by, bz = self.b
        cx, cy, cz = self.c
        self.det = bx * cz - bz * cx
        nx, ny, nz = bz * cy - by * cz, -self.det, bx * cy - by * cx
        length = hypot(nx, ny, nz)
        self.normal = (
            tuple(component / length for component in (nx, ny, nz))
            if length else (0, 0, 0)
        )

    def weights(self, x, z):
        ax, _, az = self.positions[0]
        dx, dz = x - ax, z - az
        bx, _, bz = self.b
        cx, _, cz = self.c
        b = (dx * cz - dz * cx) / self.det
        c = (bx * dz - bz * dx) / self.det
        a = 1 - b - c
        if min(a, b, c) >= -1e-7:
            return a, b, c
        return None

    def height(self, weights):
        return sum(p[1] * w for p, w in zip(self.positions, weights))

    def colour(self, weights):
        u = sum(uv[0] * w for uv, w in zip(self.uv, weights))
        v = sum(uv[1] * w for uv, w in zip(self.uv, weights))
        return self.atlas.sample(u, v)

    def bounds(self, axis):
        values = [point[axis] for point in self.positions]
        return min(values), max(values)


def read_surfaces(path):
    surfaces = []

    def section(data, vertex_start, triangles, width, height, compressed, location, materials):
        atlas = Atlas(width, height, decode(width, height, compressed))
        for a, b, c, polygon in triangles:
            # Jupiter runtime/render_a/src/sys/d3d/d3d_renderblock.cpp:51-61.
            vertices = [
                struct.unpack_from("<5f", data, vertex_start + VERT * index)
                for index in (a, b, c)
            ]
            surface = Surface([v[:3] for v in vertices], [v[3:5] for v in vertices], atlas)
            if surface.normal[1] >= 0.7:
                surface.source = (*location, polygon, tuple(sorted(materials.get(polygon, ()))))
                surfaces.append(surface)

    # The shared reader traverses submodels for validation. Their render
    # positions can be entity-local, so compare only main-world triangles.
    status = check(path, lightmapped=section)
    if not status.startswith("ok"):
        raise ValueError(f"{Path(path).name}: {status}")
    return surfaces


def cells(low, high, spacing):
    return range(floor(low / spacing), floor(high / spacing) + 1)


def grid(low, high, spacing):
    return range(ceil(low / spacing - 0.5), floor(high / spacing - 0.5) + 1)


def compare_surfaces(shipped, rebuilt, spacing=SPACING, observe=None):
    index = defaultdict(list)
    for surface in rebuilt:
        for ix in cells(*surface.bounds(0), spacing):
            for iz in cells(*surface.bounds(2), spacing):
                index[ix, iz].append(surface)

    seen = set()
    deltas = []
    unmatched = 0
    for surface in shipped:
        for ix in grid(*surface.bounds(0), spacing):
            for iz in grid(*surface.bounds(2), spacing):
                x, z = (ix + 0.5) * spacing, (iz + 0.5) * spacing
                weights = surface.weights(x, z)
                if weights is None:
                    continue
                y = surface.height(weights)
                key = ix, round(y, 3), iz
                if key in seen:
                    continue
                seen.add(key)
                best = None
                best_distance = PLANE_TOLERANCE
                for candidate in index.get((ix, iz), ()):
                    alignment = sum(a * b for a, b in zip(surface.normal, candidate.normal))
                    if alignment < 0.999:
                        continue
                    other_weights = candidate.weights(x, z)
                    if other_weights is None:
                        continue
                    distance = abs(y - candidate.height(other_weights)) * candidate.normal[1]
                    if distance <= best_distance and (best is None or distance < best_distance):
                        best = candidate, other_weights
                        best_distance = distance
                if best is None:
                    unmatched += 1
                    continue
                candidate, other_weights = best
                before = surface.colour(weights)
                after = candidate.colour(other_weights)
                delta = tuple(actual - expected for actual, expected in zip(after, before))
                deltas.append(delta)
                if observe is not None:
                    observe((x, y, z), surface, candidate, before, after, luminance(delta))

    shifts = list(map(luminance, deltas))
    absolute = sorted(map(abs, shifts))
    return {
        "compared": len(deltas),
        "unmatched": unmatched,
        "median": median(absolute) if absolute else None,
        "p95": absolute[ceil(0.95 * len(absolute)) - 1] if absolute else None,
        "signed": mean(shifts) if shifts else None,
        "rgb": tuple(map(mean, zip(*deltas))) if deltas else None,
    }


def luminance(rgb):
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def compare(shipped, rebuilt, spacing=SPACING):
    return compare_surfaces(read_surfaces(shipped), read_surfaces(rebuilt), spacing)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("shipped")
    args.add_argument("rebuilt")
    paths = args.parse_args()
    try:
        result = compare(paths.shipped, paths.rebuilt)
    except (OSError, ValueError, struct.error) as error:
        print(f"INFO lightmap_compare unavailable ({error})")
        return
    counts = f"compared={result['compared']} unmatched={result['unmatched']}"
    if result["compared"] == 0:
        print(f"INFO lightmap_compare {counts} luminance=n/a RGB=n/a")
        return
    rgb = ",".join(f"{value:+.2f}" for value in result["rgb"])
    print(f"INFO lightmap_compare {counts} median_abs={result['median']:.2f} "
          f"p95_abs={result['p95']:.2f} mean_signed={result['signed']:+.2f} mean_RGB=({rgb})")


if __name__ == "__main__":
    main()
