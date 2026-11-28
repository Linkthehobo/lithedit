"""Independent v85 server loaders. C++ references are relative to runtime/."""
from dataclasses import dataclass
from math import dist, isfinite, prod
from struct import Struct, error
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jupiter_render_gate


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Reader:
    def __init__(self, data, start, end):
        self.data, self.pos, self.end = data, start, end

    def take(self, size):
        start = self.pos
        self.pos += size
        require(self.pos <= self.end, f"section overrun at {start:#x}")
        return self.data[start:self.pos]

    def read(self, fmt):
        codec = Struct("<" + fmt)
        values = codec.unpack(self.take(codec.size))
        return values[0] if len(values) == 1 else values

    def string(self):
        return self.take(self.read("H"))

    def floats(self, n):
        values = self.read(f"{n}f")
        if n == 1:
            values = (values,)
        require(all(map(isfinite, values)), "nonfinite geometry")
        return values

    def finish(self):
        require(self.pos == self.end, f"{self.end - self.pos} trailing bytes")


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def sub(a, b):
    return tuple(x-y for x, y in zip(a, b))


def cross(a, b):
    x, y, z = a
    u, v, w = b
    return y*w-z*v, z*u-x*w, x*v-y*u


def check_plane(plane, warnings):
    deviation = abs(dot(plane[:3], plane[:3]) - 1)
    if deviation >= .002:
        warnings['nonunit planes'] += 1


def face(points, plane, warnings):
    normal = plane[:3]
    deviation = max(abs(dot(p, normal) - plane[3]) for p in points)
    if deviation > .25:
        warnings["off-plane polygons"] += 1
        warnings["max plane deviation"] = max(warnings["max plane deviation"], deviation)
    turns = [dot(cross(sub(b, a), sub(c, b)), normal)
             for a, b, c in zip(points[-1:] + points[:-1], points, points[1:] + points[:1])]
    # Scale the turn tolerance by edge length to accommodate snapped split vertices.
    tolerance = .05 * max(dist(a, b) for a, b in zip(points, points[1:] + points[:1]))
    if min(turns) < -tolerance and max(turns) > tolerance:
        warnings['nonconvex polygons'] += 1
    return abs(sum(dot(cross(sub(a, points[0]), sub(b, points[0])), normal)
                   for a, b in zip(points[1:], points[2:]))) / 2


def bounds(r):
    lo, hi = r.floats(3), r.floats(3)
    require(all(a <= b for a, b in zip(lo, hi)), "inverted bounds")
    return lo, hi


def contains(box, point, tolerance=.25):
    return all(a-tolerance <= p <= b+tolerance for a, p, b in zip(box[0], point, box[1]))


def world_tree(r):
    # world/src/world_tree.cpp: WorldTree::LoadLayout, WorldTreeNode::LoadLayout.
    box = bounds(r)
    count, _terrain_depth = r.read("2I")
    pending = 1
    for i in range(count):
        require(pending > 0, "extra tree nodes")
        if i % 8 == 0:
            bits = r.read("B")
        pending += 3 if bits & (1 << (i % 8)) else -1
    require(pending == 0, "incomplete tree")
    return box


@dataclass
class BSP:
    name: bytes
    flags: int
    box: tuple
    planes: list
    nodes: list
    root: int
    count: int
    area: float
    node_faces: tuple = ()
    polygons: tuple = ()
    textures: frozenset = frozenset()


def bsp(r, warnings):
    # world/src/de_mainworld.cpp: WorldBsp::Load and w_NodeForIndex.
    flags = r.read("I")
    name = r.string()
    require(flags < 65536 and 0 < len(name) <= 64, "invalid BSP flags/name")
    np, nplane, ns, portals, nf, nl, nv, _, _, nn = r.read("10I")
    require(portals == 0, "legacy user portals")
    box = bounds(r)
    r.floats(3)  # world translation
    size, nt = r.read("2I")
    names = r.take(size)
    require(names.count(b"\0") == nt and (not size or names.endswith(b"\0")), "texture table size")
    sizes = r.take(nf)
    require(sum(sizes) == nv and all(n >= 3 for n in sizes), "polygon vertex counts")
    for _ in range(nl):
        lists = r.read("H")
        if lists == 65535:
            require(r.read("H") < nl, "leaf alias out of range")
        else:
            for _ in range(lists):
                _, size = r.read("2H")
                r.take(size)  # legacy visibility bytes, skipped by the runtime
    planes = [r.floats(4) for _ in range(nplane)]
    for plane in planes:
        check_plane(plane, warnings)
    materials = []
    for _ in range(ns):
        _, texture, _ = r.read("IHH")
        require(texture < nt or texture == 65535, "surface texture index")
        materials.append(texture)
    faces = []
    used_textures = set()
    names = names.split(b"\0")
    for n in sizes:
        surface, plane = r.read("2I")
        require(surface < ns and plane < nplane, "polygon surface or plane index")
        verts = tuple(r.read(f"{n}I"))
        require(max(verts) < np, "polygon point index")
        faces.append((plane, verts))
        if materials[surface] != 65535:
            used_textures.add(names[materials[surface]])
    nodes = []
    polygon_indices = []
    for _ in range(nn):
        poly, leaf, back, front = r.read("IH2i")
        require(poly < nf and -2 <= front < nn and -2 <= back < nn, "node index")
        require(leaf == 65535 or leaf < nl or nl == 0, "node leaf index")
        nodes.append((faces[poly][0], front, back))
        polygon_indices.append(poly)
    points = [r.floats(3) for _ in range(np)]
    require(all(contains(box, p) for p in points), "BSP extents exclude points")
    vertices = [tuple(points[i] for i in verts) for _, verts in faces]
    area = sum(face(v, planes[p], warnings) for (p, _), v in zip(faces, vertices))
    root, sections = r.read("iI")
    require(-2 <= root < nn and sections == 0, "invalid root or legacy BSP section")
    seen = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node < 0:
            continue
        require(node not in seen, "cyclic or shared BSP node")
        seen.add(node)
        stack.extend(nodes[node][1:])
    require(len(seen) == nn, "unreachable BSP nodes")
    return BSP(name, flags, box, planes, nodes, root, nf, area,
               tuple(vertices[i] for i in polygon_indices),
               tuple((planes[p], v) for (p, _), v in zip(faces, vertices)), frozenset(used_textures - {b""}))


def objects(r):
    # server/src/s_object.cpp: LoadObjects, and CWorldSharedBSP::AddStaticLights.
    records = Counter()
    names = set()
    for _ in range(r.read("I")):
        payload = r.take(r.read("H"))
        obj = Reader(payload, 0, len(payload))
        cls = obj.string()
        require(bool(cls), "empty object class")
        props = []
        for _ in range(obj.read("I")):
            name = obj.string()
            kind, flags, length = obj.read("BIH")
            raw = obj.take(length)
            prop = Reader(raw, 0, length)
            if kind == 0:
                value = prop.string()
                prop.finish()
                if name.lower() == b"name":
                    names.add(value.lower())
            elif kind in (1, 2, 3, 7):
                prop.floats({1: 3, 2: 3, 3: 1, 7: 4}[kind])
                prop.finish()
            elif kind in (5, 6):
                require(length == {5: 1, 6: 4}[kind], "object property width")
            props.append((name, kind, flags, raw))
        obj.finish()
        records[cls, tuple(sorted(props))] += 1
    return records, names


def blind(r):
    # world/src/world_blind_object_data.cpp: CWorldBlindObjectData::Load.
    for _ in range(r.read("I")):
        size, _ = r.read("2I")
        r.take(size)


def light(r):
    # world/src/light_table.cpp: CLightTable::Load and Load_RLE_DeCompress.
    r.floats(3)
    spacing = r.floats(3)
    dims = r.read("3I")
    # PCWorldPacker.cpp: SaveFastLight_LightGrid omits the payload size
    # when the terrain profile writes an empty light table.
    if r.pos == r.end and dims == (0, 0, 0):
        return
    compressed = r.take(r.read("I"))
    expected = prod(dims)
    if not expected:
        require(not compressed, "empty grid has compressed samples")
        return
    require(min(spacing) > 0 and expected <= 0xffffffff // 3, "invalid grid dimensions")
    stream = Reader(compressed, 0, len(compressed))
    while expected > 0:
        tag = stream.read("B")
        run = (tag & 127) + 1
        stream.take(3 if tag & 128 else 3 * run)
        expected -= run
    require(expected == 0, "RLE spills beyond grid")
    stream.finish()


def blockers(r, warnings):
    # world/src/world_blocker_data.cpp: CWorldBlockerData::Load and operator>>.
    # world/src/world_particle_blocker_data.cpp: CWorldParticleBlockerData::Load.
    polygons = []
    for _ in range(r.read("I")):
        plane = r.floats(4)
        check_plane(plane, warnings)
        n = r.read("I")
        require(n >= 3, "blocker vertex count")
        vertices = tuple(r.floats(3) for _ in range(n))
        face(vertices, plane, warnings)
        polygons.append((plane, vertices))
    r.read("I")  # reserved
    return polygons


def inspect(path):
    data = Path(path).read_bytes()
    status, result = {}, {"geometry": {}}

    def section(name, operation):
        try:
            result[name] = operation()
            status[name] = ""
        except (ValueError, error, AssertionError) as exc:
            status[name] = str(exc) or "invalid data"

    def header():
        version, *offsets = Struct("<7I").unpack_from(data)
        require(version == 85, f"version {version}, expected 85")
        require(all(a < b for a, b in zip([60, *offsets], [*offsets, len(data)])),
                "invalid section offsets")
        return offsets

    section("header", header)
    if status["header"]:
        return status, result
    obj, bd, lg, co, pa, re = result["header"]
    reader = Reader(data, 60, obj)

    def tree():
        reader.take(reader.read("I"))
        box = bounds(reader)
        offset = reader.floats(3)
        return box, offset, world_tree(reader)

    def diagnostic(name):
        return result["geometry"].setdefault(name, Counter())

    def models():
        parsed = []
        for _ in range(reader.read("I")):
            reader.read("I")
            parsed.append(bsp(reader, diagnostic("world models/BSP")))
        reader.finish()
        require(len({m.name.lower() for m in parsed}) == len(parsed), "duplicate BSP names")
        physics = [m for m in parsed if m.flags & 16]
        require(len(physics) == 1, "expected one physics BSP")
        return parsed, physics[0]

    section("world tree", tree)
    if status["world tree"]:
        status["world models/BSP"] = "world tree parse failed"
    else:
        section("world models/BSP", models)

    for name, fn, start, end in (
        ("objects", objects, obj, bd), ("blind objects", blind, bd, lg),
        ("light grid", light, lg, co), ("collision blockers", blockers, co, pa),
        ("particle blockers", blockers, pa, re),
    ):
        def parse():
            stream = Reader(data, start, end)
            value = fn(stream, diagnostic(name)) if fn is blockers else fn(stream)
            stream.finish()
            return value
        section(name, parse)

    result["object bytes"] = data[obj:bd]

    def render():
        render_names = []
        textures = set()
        message = jupiter_render_gate.check(path, render_names, textures)
        require(message.startswith("ok"), message)
        result["render textures"] = textures
        if "world models/BSP" in result:
            models, _ = result["world models/BSP"]
            bsp_names = {m.name.lower() for m in models}
            names = [n.lower() for n in render_names]
            require(len(names) == len(set(names)) and set(names) <= bsp_names,
                    "render world model name does not resolve")

    section("render", render)
    return status, result



def intervals(model, start, end):
    """Ordered solid spans. NF_OUT is solid (runtime/shared/src/impl_common.cpp)."""
    stack = [(model.root, 0., 1.)]
    span = None
    direction = sub(end, start)
    while stack:
        index, lo, hi = stack.pop()
        if index == -2:
            if span is not None and abs(span[1] - lo) <= 1e-9:
                span = span[0], hi
            else:
                if span is not None:
                    yield span
                span = lo, hi
        elif index >= 0:
            plane_index, front, back = model.nodes[index]
            plane = model.planes[plane_index]
            normal = plane[:3]
            origin = dot(normal, start) - plane[3]
            slope = dot(normal, direction)
            a, b = origin + slope * lo, origin + slope * hi
            if min(a, b) >= 0:
                stack.append((front, lo, hi))
            elif max(a, b) <= 0:
                stack.append((back, lo, hi))
            else:
                middle = -origin / slope
                near, far = (front, back) if a > 0 else (back, front)
                stack.extend(((far, middle, hi), (near, lo, middle)))
    if span is not None:
        yield span


def polygon_hit(model, start, end):
    """First front-facing BSP polygon hit, using clipped segment traversal."""
    stack = [(model.root, 0., 1.)]
    direction = sub(end, start)
    while stack:
        index, lo, hi = stack.pop()
        if index is None:
            return lo
        if index < 0:
            continue
        plane_index, front, back = model.nodes[index]
        plane = model.planes[plane_index]
        normal = plane[:3]
        origin = dot(normal, start) - plane[3]
        slope = dot(normal, direction)
        a, b = origin + slope * lo, origin + slope * hi
        if min(a, b) >= 0:
            stack.append((front, lo, hi))
        elif max(a, b) <= 0:
            stack.append((back, lo, hi))
        else:
            hit = -origin / slope
            near, far = (front, back) if a > 0 else (back, front)
            stack.append((far, hit, hi))
            if a > 0:
                point = tuple(x + dx*hit for x, dx in zip(start, direction))
                vertices = model.node_faces[index]
                signs = []
                for x, y in zip(vertices, (*vertices[1:], vertices[0])):
                    edge = sub(y, x)
                    value = dot(normal, cross(edge, sub(point, x)))
                    epsilon = .01 * dot(edge, edge)**.5
                    if abs(value) > epsilon:
                        signs.append(value > 0)
                if signs and (all(signs) or not any(signs)):
                    stack.append((None, hit, hit))
            stack.append((near, lo, hit))
    return None


def compare(reference, candidate, grid=24, tolerance=4, polygon_rays=False):
    a_models, a = reference["world models/BSP"]
    b_models, b = candidate["world models/BSP"]
    # The packer stores source coordinates minus the centering offset.
    a_offset = reference["world tree"][1]
    b_offset = candidate["world tree"][1]
    delta = sub(a_offset, b_offset)

    low, high = a.box
    length = sub(high, low)
    agree = informative = informative_agree = 0
    volumes = [[], []]
    polygon_agree = polygon_total = 0
    for axis in (0, 1, 2):
        u, v = [i for i in range(3) if i != axis]
        totals = [0., 0.]
        for i in range(grid):
            for j in range(grid):
                start = list(low)
                start[u] += length[u] * (i + .5) / grid
                start[v] += length[v] * (j + .5) / grid
                end = start.copy()
                end[axis] = high[axis]
                shifted_start = tuple(x+d for x, d in zip(start, delta))
                shifted_end = tuple(x+d for x, d in zip(end, delta))
                both = [list(intervals(a, start, end)), list(intervals(b, shifted_start, shifted_end))]
                if polygon_rays:
                    for x, y in (
                        (polygon_hit(a, start, end), polygon_hit(b, shifted_start, shifted_end)),
                        (polygon_hit(a, end, start), polygon_hit(b, shifted_end, shifted_start)),
                    ):
                        if x is not None or y is not None:
                            polygon_total += 1
                            polygon_agree += (x is not None and y is not None
                                              and abs(x-y)*length[axis] <= tolerance)
                for k, spans in enumerate(both):
                    totals[k] += sum(y-x for x, y in spans)
                # The reference bounds often start in solid. Ignore the
                # boundary span and look for the first entry after free space.
                for hits in ((next((x for x, _ in spans if x > 1e-9), None) for spans in both),
                             (next((1-y for _, y in reversed(spans) if y < 1-1e-9), None)
                              for spans in both)):
                    x, y = hits
                    matched = (x is None and y is None) or (
                        x is not None and y is not None and abs(x-y)*length[axis] <= tolerance)
                    agree += matched
                    if (x, y) != (None, None):
                        informative += 1
                        informative_agree += matched
        for estimates, total in zip(volumes, totals):
            estimates.append(total * prod(length) / grid**2)
    model_bounds = [{m.name.lower().decode("latin1"): tuple(
                        tuple(x+d for x, d in zip(corner, offset)) for corner in m.box) for m in models if not m.flags & 48}
                    for models, offset in ((a_models, a_offset), (b_models, b_offset))]
    left, right = model_bounds
    common = left.keys() & right.keys()
    ax, _ = reference["objects"]
    bx, _ = candidate["objects"]
    return {
        "polygons": [a.count, b.count],
        "area": [a.area, b.area],
        "solid_volume_estimate": [sum(v)/3 for v in volumes],
        "volume_estimates_by_axis": volumes,
        "rays": [agree, 6*grid**2],
        "hit_rays": [informative_agree, informative],
        **({"polygon_hit_rays": [polygon_agree, polygon_total]} if polygon_rays else {}),
        "models_removed": sorted(left.keys()-right.keys()),
        "models_added": sorted(right.keys()-left.keys()),
        "model_bounds_changed": {
            name: [left[name], right[name]] for name in sorted(common)
            if max(dist(x, y) for x, y in zip(left[name], right[name])) > tolerance
        },
        "objects_removed": sum((ax-bx).values()),
        "objects_added": sum((bx-ax).values()),
        "object_bytes_equal": reference["object bytes"] == candidate["object bytes"],
    }


def main():
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dat", type=Path)
    parser.add_argument("--against", type=Path)
    parser.add_argument("--polygon-rays", action="store_true",
                        help="Also compare first front-facing BSP polygon hits")
    args = parser.parse_args()
    failed = False
    results = []
    for path in [p for p in (args.dat, args.against) if p is not None]:
        print(path)
        try:
            status, result = inspect(path)
        except OSError as exc:
            print(f"FAIL input: {exc}")
            return 1
        results.append(result)
        failed |= any(status.values())
        for name, problem in status.items():
            print(f"  {'FAIL' if problem else 'PASS'} {name}" + (f": {problem}" if problem else ""))
        for name, details in result.get("geometry", {}).items():
            if details:
                print(f"  WARN {name}: {dict(details)}")
    if args.against and not failed:
        print(json.dumps(compare(results[1], results[0], polygon_rays=args.polygon_rays), indent=2))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
