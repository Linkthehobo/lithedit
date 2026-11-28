"""Reconstruct an editable DEdit world from a local FoM:R v85 snapshot."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import chain, combinations, pairwise
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
from guard import guard_path
from gen_stub_classes import WORLD_MODEL_CLASSES

ROOT = Path(__file__).resolve().parents[1]
PARSER = Path("C:/Tools/lithtech/blender-dat-import/blender-lithtech-dat-import")
OUTPUT = ROOT / "dedit_project/Worlds/fomr"
ASSETS = ROOT / "run/assets"
CONVERTER_VERSION = 2
PROPERTY_FLAGS = {
    0: "hidden", 1: "radius", 2: "dims", 3: "fieldofview", 4: "localdims",
    5: "groupowner", 12: "fovradius", 13: "objectlink", 14: "filename",
    15: "bezierprevtangent", 16: "beziernexttangent", 17: "staticlist",
    18: "dynamiclist", 19: "compositetype", 20: "distance", 21: "model",
    22: "orthofrustum", 23: "notifychange", 24: "event", 25: "textureeffect",
}


def sub(a, b):
    return tuple(x-y for x, y in zip(a, b, strict=True))


def dot(a, b):
    return sum(x*y for x, y in zip(a, b, strict=True))


def cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def unit(v):
    length = math.sqrt(dot(v, v))
    if not math.isfinite(length) or length <= 1e-12:
        raise ValueError("degenerate polygon")
    return tuple(x/length for x in v)


def xyz(v):
    return v.x, v.y, v.z


def polygon_normal(points):
    origin = points[0]
    vectors = [sub(p, origin) for p in points[1:]]
    parts = [cross(a, b) for a, b in pairwise(vectors)]
    return unit(tuple(map(sum, zip(*parts))))


def derive_uv(points, uvs, size):
    """Solve Jupiter's O/P/Q texel mapping from three render samples."""
    if not all(math.isfinite(value) for uv in uvs for value in uv):
        raise ValueError("nonfinite UV samples")
    a, b, c = points
    ab, ac = sub(b, a), sub(c, a)
    normal = unit(cross(ab, ac))
    first = cross(ac, normal)
    second = cross(normal, ab)
    area = dot(first, ab)
    p, q = (
        tuple((x * (uvs[1][i]-uvs[0][i]) + y * (uvs[2][i]-uvs[0][i])) * size[i] / area
              for x,y in zip(first, second))
        for i in range(2)
    )
    basis = cross(p, q)
    determinant = dot(basis, basis)
    if not math.isfinite(determinant):
        raise ValueError("nonfinite UV mapping")
    if determinant <= 1e-20 or min(dot(p, p), dot(q, q)) < 1e-8:
        # A normal component does not change UVs on the triangle, but gives
        # the origin a degree of freedom for a constant or dependent axis.
        if max(dot(p, p), dot(q, q)) <= 1e-20:
            tangent = unit(ab)
            magnitude = min(0.001, 0.01 / max(math.dist(a, b), math.dist(a, c)))
            p = add(p, add(normal, tuple(magnitude * v for v in tangent)))
            q = add(q, normal)
        elif dot(p, p) < dot(q, q):
            p = add(p, normal)
        else:
            q = add(q, normal)
        basis = cross(p, q)
        determinant = dot(basis, basis)
    u, v = (math.remainder(value, 1) * dim for value, dim in zip(uvs[0], size))
    dual_p, dual_q = cross(q, basis), cross(basis, p)
    origin = tuple(x - (u * y + v * z) / determinant
                   for x, y, z in zip(a, dual_p, dual_q))
    return origin, p, q


def mapping_error(mapping, points, uvs, size):
    """Measure scale and phase error, allowing one whole-tile offset per axis."""
    origin, p, q = mapping
    worst = 0.0
    for axis, (direction, dimension) in enumerate(zip((p, q), size)):
        errors = [dot(sub(point, origin), direction) - uv[axis] * dimension
                  for point, uv in zip(points, uvs)]
        wrap = round(errors[0] / dimension) * dimension
        worst = max(worst, *(abs(error - wrap) for error in errors))
    return worst


def cluster_uv(samples):
    clusters = []
    for sample in samples:
        texture, points, uvs = sample
        if not all(math.isfinite(value) for uv in uvs for value in uv):
            raise ValueError("nonfinite UV samples")
        size = texture_size(texture)
        for mapping, members in clusters:
            if (members[0][0].lower() == texture.lower()
                    and mapping_error(mapping, points, uvs, size) <= 0.5):
                members.append(sample)
                break
        else:
            clusters.append((derive_uv(points, uvs, size), [sample]))
    return clusters


def polygon_area(points, normal):
    edges = [sub(point, points[0]) for point in points[1:]]
    return abs(sum(dot(cross(a, b), normal) for a, b in pairwise(edges))) * 0.5


def covers_face(points, normal, samples):
    """Check area agreement and reject triangles extending beyond the BSP face."""
    area = polygon_area(points, normal)
    render_area = sum(polygon_area(vertices, normal) for _, vertices, _ in samples)
    if abs(render_area - area) > area * 0.001:
        return False
    edges = polygon_edges(points, normal)
    triangles = [vertices for _, vertices, _ in samples]
    return (all(inside_face(edges, p) for triangle in triangles for p in triangle)
            and not any(triangles_overlap(a, b, normal) for a, b in combinations(triangles, 2)))


def triangles_overlap(a, b, normal):
    # Coplanar convex triangles overlap when no edge axis separates them.
    for triangle in (a, b):
        for start, end in pairwise((*triangle, triangle[0])):
            axis = cross(normal, sub(end, start))
            left = [dot(axis, p) for p in a]
            right = [dot(axis, p) for p in b]
            intersection = min(max(left), max(right)) - max(min(left), min(right))
            if intersection <= 0.001 * math.sqrt(dot(axis, axis)):
                return False
    return True


def polygon_edges(points, normal):
    edges = []
    for a, b in pairwise((*points, points[0])):
        inward = cross(normal, sub(b, a))
        edges.append((inward, dot(inward, a) - math.sqrt(dot(inward, inward)) * 0.05))
    return edges


def inside_face(edges, point):
    return all(dot(inward, point) >= minimum for inward, minimum in edges)


def merge_polygons(a, b, normal):
    """Join two consistently wound faces along exactly one shared edge."""
    edges = list(pairwise((*a, a[0]))) + list(pairwise((*b, b[0])))
    boundary = set(edges)
    if len(boundary) != len(edges):
        return None
    shared = [(p,q) for p,q in boundary if (q,p) in boundary]
    if len(shared) != 2 or any(abs(dot(normal, sub(p, a[0]))) > 0.005 for p in b):
        return None
    boundary.difference_update(shared)
    next_point = dict(boundary)
    if len(next_point) != len(boundary) or len(next_point) > 32:
        return None
    result = [min(next_point)]
    for _ in range(len(next_point)-1):
        following = next_point.get(result[-1])
        if following is None or following in result:
            return None
        result.append(following)
    if next_point.get(result[-1]) != result[0]:
        return None
    for a,b,c in zip(result, result[1:]+result[:1], result[2:]+result[:2]):
        if dot(cross(sub(b,a),sub(c,b)), normal) < -1e-5:
            return None
    return tuple(result)


def quote(value):
    if '"' in value or "\0" in value:
        raise ValueError("LTA quoted atom contains a quote or NUL")
    return '"' + value + '"'


def numbers(values):
    if not all(math.isfinite(x) for x in values):
        raise ValueError("nonfinite numeric value")
    return " ".join(format(x, ".9g") for x in values)


def add(a, b):
    return tuple(x+y for x, y in zip(a, b, strict=True))


def object_property(prop, offset=(0, 0, 0)):
    kind = ("string", "vector", "color", "real", "flags", "bool", "longint", "rotation")[prop.type]
    # Jupiter stores real, flags and longint properties as native float32.
    if kind in {"flags", "longint"}:
        value = struct.unpack("<f", prop.raw)[0]
    else:
        value = prop.value
    if kind == "vector" and prop.name.lower() == "pos":
        value = [component + shift if shift else component
                 for component, shift in zip(value, offset, strict=True)]
    if kind == "string":
        data = quote(value)
    elif kind in {"vector", "color", "rotation"}:
        tag = "eulerangles" if kind == "rotation" else "vector"
        data = f"({tag} ({numbers(value[:3])}))"
    elif kind == "bool":
        data = str(int(value))
    else:
        data = numbers((value,))
    flags = [name for bit, name in PROPERTY_FLAGS.items() if prop.flags & (1 << bit)]
    group = (prop.flags >> 6) & 63
    if group:
        flags.append(f"group{group}")
    return f"({kind} {quote(prop.name)} ({' '.join(flags)}) (data {data}))"


@lru_cache(maxsize=None)
def texture_dimensions(name):
    relative = Path(name.replace("\\", "/"))
    if relative.anchor or ".." in relative.parts or ":" in name:
        raise ValueError(f"invalid texture path {name!r}")
    path = ASSETS / relative
    guard_path(path)
    try:
        with path.open("rb") as stream:
            size = struct.unpack_from("<HH", stream.read(12), 8)
            return (size if all(size) else (256, 256)), False
    except FileNotFoundError:
        return (256, 256), True
    except struct.error:
        return (256, 256), False


def texture_size(name):
    return texture_dimensions(name)[0]


@dataclass(frozen=True)
class Face:
    points: tuple
    normal: tuple
    texture: str
    mapping: tuple
    brush_type: str
    lighting: str
    clip_light: bool = True


def render_faces(nodes):
    for node in nodes:
        start = 0
        for section in getattr(node, "sections", ()):
            end = start + section.triangle_count
            if section.shader_code == 2:
                # This pass contains atlas UVs. The texturing pass supplies material UVs.
                start = end
                continue
            texture = getattr(section.texture_name[0], "data", "")
            for tri in node.triangles[start:end]:
                vertices = [node.vertices[i] for i in tri.t]
                points = tuple(xyz(v.v_pos) for v in vertices)
                uvs = tuple((v.uv0.x, v.uv0.y) for v in vertices)
                yield tri.poly_index, texture, points, uvs
            start = end


def make_face(points, texture, uvs, brush_type, lighting):
    normal = polygon_normal(points)
    if uvs and texture:
        mapping = derive_uv(points, uvs, texture_size(texture))
    else:
        tangent = unit(cross(normal, min(((1,0,0),(0,1,0),(0,0,1)), key=lambda v: abs(dot(v, normal)))))
        mapping = (points[0], tangent, cross(normal, tangent))
    return Face(points, normal, texture, mapping, brush_type, lighting)


# Surface bits from tools/shared/engine/de_world.h.
SURF_SOLID = 1 << 0
SURF_NONEXISTENT = 1 << 1
SURF_INVISIBLE = 1 << 2
SURF_SKY = 1 << 4
SURF_FLATSHADE = 1 << 6
SURF_LIGHTMAP = 1 << 7
SURF_PARTICLEBLOCKER = 1 << 10
SURF_PHYSICSBLOCKER = 1 << 17
SURF_VISBLOCKER = 1 << 21
SURF_CLIPLIGHT = 1 << 30


def surface_type(flags):
    for mask, kind in (
        (SURF_PHYSICSBLOCKER, "Blocker"),
        (SURF_PARTICLEBLOCKER, "ParticleBlocker"),
        (SURF_VISBLOCKER, "Occluder"),
        (SURF_SKY, "SkyPortal"),
        (SURF_NONEXISTENT, "RenderOnly"),
        (SURF_SOLID, "Normal"),
    ):
        if flags & mask:
            return kind
    return "NonSolid"


def blocker_faces(stream):
    """Restore faces that the packer serialized outside the physics BSP."""
    stream.seek(16)
    collision, particle, render = struct.unpack("<3I", stream.read(12))
    for start, end, kind in ((collision, particle, "Blocker"),
                              (particle, render, "ParticleBlocker")):
        if start >= end or end - start < 8:
            raise ValueError(f"Invalid {kind} section bounds")
        stream.seek(start)
        count, = struct.unpack("<I", stream.read(4))
        for _ in range(count):
            if stream.tell() + 20 > end - 4:
                raise ValueError(f"Truncated {kind} polygon")
            x, y, z, _, size = struct.unpack("<4fI", stream.read(20))
            if size < 3 or stream.tell() + size*12 > end - 4:
                raise ValueError(f"Invalid {kind} polygon size")
            points = tuple(struct.iter_unpack("<3f", stream.read(size*12)))
            if dot(polygon_normal(points), (x, y, z)) < 0:
                points = tuple(reversed(points))
            yield make_face(points, "", None, kind, "Gouraud")
        if stream.tell() != end - 4:
            raise ValueError(f"Unexpected bytes in {kind} section")


def reconstruct(model, nodes, stats, observe=None):
    # The stored polygon index can refer to a differently sorted lighting pass.
    # Validate it against geometry and recover from a shared vertex when possible.
    vertices = defaultdict(list)
    polygons = []
    for index, polygon in enumerate(model.polygons):
        points = tuple(xyz(model.points[i]) for i in polygon.vertices_indices)
        plane = model.planes[polygon.plane_index]
        normal = xyz(plane.normal)
        surface = model.surfaces[polygon.surface_index]
        texture = model.texture_names[surface.texture_index] if surface.texture_index < len(model.texture_names) else ""
        lower, upper = (tuple(fn(axis) for axis in zip(*points)) for fn in (min, max))
        try:
            edges = polygon_edges(points, polygon_normal(points))
        except ValueError:
            edges = []
        polygons.append((normal, plane.dist, texture.lower(), lower, upper, edges, surface.flags))
        for point in points:
            vertices[point].append(index)

    def match(index, texture, points, anchor):
        if not 0 <= index < len(polygons):
            return False
        normal, distance, material, lower, upper, edges, flags = polygons[index]
        return (material == texture and edges and not flags & SURF_INVISIBLE
                and all(lower[i]-.05 <= anchor[i] <= upper[i]+.05 for i in range(3))
                and all(abs(dot(normal, point)-distance) <= .05 for point in points)
                and inside_face(edges, anchor))

    samples = defaultdict(list)
    unmatched = []
    for index, texture, points, uv in render_faces(nodes):
        material = texture.lower()
        anchor = tuple(map(lambda axis: sum(axis)/3, zip(*points)))
        indexed_match = match(index, material, points, anchor)
        if not indexed_match or not all(inside_face(polygons[index][5], p) for p in points):
            nearby = {candidate for point in points for candidate in vertices.get(point, ())}
            index = next((candidate for candidate in sorted(nearby)
                          if match(candidate, material, points, anchor)
                          and all(inside_face(polygons[candidate][5], p) for p in points)),
                         index if indexed_match else None)
        if index is None:
            unmatched.append((texture, points, uv))
        else:
            samples[index].append((texture, points, uv))
    for index, polygon in enumerate(model.polygons):
        points = tuple(xyz(model.points[i]) for i in polygon.vertices_indices)
        surface = model.surfaces[polygon.surface_index]
        flags = surface.flags
        texture = model.texture_names[surface.texture_index] if surface.texture_index < len(model.texture_names) else ""
        brush_type = surface_type(flags)
        lighting = "Lightmap" if flags & SURF_LIGHTMAP else "Flat" if flags & SURF_FLATSHADE else "Gouraud"
        if flags & SURF_INVISIBLE:
            texture = r"Tex\invisible.dtx"
            lighting = "Gouraud"
        candidates = samples.pop(index, ())
        if candidates and not flags & SURF_INVISIBLE:
            try:
                ordered = sorted(candidates, key=lambda t: -math.dist(t[1][0], t[1][1])
                                 * math.dist(t[1][1], t[1][2]))
                tex = ordered[0][0]
                normal = polygon_normal(points)
                if any(abs(dot(normal, sub(p, points[0]))) > 0.05
                       for _, ps, _ in ordered for p in ps):
                    raise ValueError("render polygons disagree with BSP face")
                if tex:
                    clusters = cluster_uv(ordered)
                else:
                    mapping = make_face(points, "", None, brush_type, lighting).mapping
                    clusters = [(mapping, ordered)]
            except ValueError:
                if brush_type in {"Normal", "NonSolid", "RenderOnly"}:
                    stats["bsp_hidden_for_render"] += 1
                    unmatched.extend(candidates)
                    if brush_type == "RenderOnly":
                        continue
                    texture = r"Tex\invisible.dtx"
                    lighting = "Gouraud"
                else:
                    stats["bsp_special_uv_fallback"] += 1
            else:
                mapping = clusters[0][0]
                if (len(clusters) == 1 or brush_type not in {"Normal", "NonSolid", "RenderOnly"}
                        or not covers_face(points, normal, ordered)):
                    if len(clusters) > 1:
                        stats["uv_coverage_fallback"] += 1
                    if observe and tex:
                        for sample in ordered:
                            observe(mapping, sample)
                    stats["bsp_textured"] += 1
                    yield Face(points, normal, tex or texture, mapping, brush_type, lighting)
                    continue
                stats["uv_split_faces"] += 1
                if brush_type != "RenderOnly":
                    stats["bsp_hidden_for_render"] += 1
                    yield make_face(points, r"Tex\invisible.dtx", None, brush_type, "Gouraud")
                for mapping, members in clusters:
                    for sample in members:
                        material, verts, _ = sample
                        if dot(polygon_normal(verts), normal) < 0:
                            verts = tuple(reversed(verts))
                        if observe:
                            observe(mapping, sample)
                        yield Face(verts, normal, material, mapping, "RenderOnly", lighting)
                continue
        try:
            face = make_face(points, texture, None, brush_type, lighting)
        except ValueError:
            stats["degenerate"] += 1
            continue
        stats["bsp_without_uv"] += 1
        # An invisible collision face need not also occlude baked lights.
        if flags & SURF_INVISIBLE and not flags & SURF_CLIPLIGHT and brush_type in {"Normal", "NonSolid"}:
            face = replace(face, clip_light=False)
        yield face
    for texture, points, uv in unmatched:
        try:
            face = make_face(tuple(reversed(points)), texture, tuple(reversed(uv)), "RenderOnly", "Gouraud")
        except ValueError:
            try:
                face = make_face(tuple(reversed(points)), texture, None, "RenderOnly", "Gouraud")
            except ValueError:
                stats["degenerate"] += 1
                continue
        stats["render_fallback"] += 1
        if observe and texture:
            observe(face.mapping, (texture, points, uv))
        yield face


def brush_lta(faces):
    points = {}
    polygons = []
    for face in faces:
        ids = " ".join(str(points.setdefault(point, len(points))) for point in face.points)
        o,p,q = (f"({numbers(vector)})" for vector in face.mapping)
        polygons.append(
            f"(editpoly (f {ids}) (n {numbers(face.normal)}) (dist {dot(face.normal,face.points[0]):.9g}) "
            f"(textureinfo {o} {p} {q} (sticktopoly 1) (name {quote(face.texture)})) "
            '(flags) (shade 0 0 0) (physicsmaterial "Default") (surfacekey "") (textures ()))'
        )
    vertices = "\n".join(f"({numbers(p)} 255 255 255 255)" for p in points)
    return "(polyhedron ((color 128 128 128) (pointlist\n" + vertices + ")\n(polylist (\n" + "\n".join(polygons) + "))))\n"


def compact(faces, stats):
    """Try one disjoint merge per face, preserving material and UV mapping."""
    edges = {}
    result = []
    for face in faces:
        key = (face.texture, face.brush_type, face.lighting, face.mapping, face.clip_light)
        for p,q in pairwise((*face.points, face.points[0])):
            index = edges.get((key, q, p))
            if index is None or result[index] is None:
                continue
            other = result[index]
            if dot(face.normal, other.normal) < 0.99999:
                continue
            merged = merge_polygons(other.points, face.points, other.normal)
            if merged is not None:
                result[index] = None
                result.append(replace(face, points=merged, normal=other.normal))
                stats["merged"] += 1
                break
        else:
            for p,q in pairwise((*face.points, face.points[0])):
                edges[(key,p,q)] = len(result)
            result.append(face)
    return (face for face in result if face is not None)


def model_children(name, is_main, owners, roots):
    if is_main:
        return roots
    matches = owners.get(name.lower(), ())
    if len(matches) != 1:
        raise ValueError(f"Expected one world-model owner for {name!r}, found {len(matches)}")
    return matches[0]


def converter_stamp():
    commit = subprocess.check_output(
        ["git", "log", "-1", "--format=%h", "--abbrev=12", "--", "tools/convert_fomr_world.py"],
        cwd=ROOT, text=True,
    ).strip()
    if not commit:
        raise ValueError("The converter has no committed revision")
    return f"{CONVERTER_VERSION}+{commit}"


def area_groups(label, brushes):
    size = 2048
    while True:
        cells = defaultdict(list)
        for x, z, brush in brushes:
            cells[math.floor(x / size), math.floor(z / size)].append(brush)
        if size <= 256 or max(map(len, cells.values()), default=0) <= 300:
            break
        size //= 2
    for (x, z), members in sorted(cells.items()):
        area = f"{label} X{x:+d} Z{z:+d} (center {x*size + size//2},{z*size + size//2})"
        for start in range(0, len(members), 300):
            suffix = f" part {start//300 + 1}" if len(members) > 300 else ""
            yield area + suffix, members[start:start+300]


def convert(source, output, LithtechDat, World):
    world = World.load(source)
    with source.open("rb") as source_stream:
        data = LithtechDat.from_io(source_stream)
        render = {entry.name.data.lower(): getattr(entry, "render_nodes", ())
                  for entry in getattr(data.render_data, "world_model_render_nodes", ())}
        models = data.world_tree.world_models
        main = next(model for model in models if model.world_info_flag & 16)
        info = getattr(data.world.world_info_string, "data", "")
        offset = xyz(data.world.world_offset)
        props = ["(proplist ())"]
        object_nodes = []
        parents = defaultdict(list)
        stats = Counter()
        textures = set()
        bounds = [[math.inf]*3, [-math.inf]*3]
        next_id = 2

        def node(kind, cls, properties, extra=""):
            nonlocal next_id
            props.append("(proplist (" + " ".join(properties) + "))")
            header = (f'(worldnode (type {kind}) {extra} (nodeid {next_id}) (litheditorder {next_id}) '
                      f'(flags ()) (properties (name {quote(cls)}) (propid {len(props)-1}))')
            next_id += 1
            return header

        def container(label, children):
            nonlocal next_id
            header = f'(worldnode (type null) (label {quote(label)}) (nodeid {next_id}) (flags ()) (properties (propid 0))'
            next_id += 1
            return header + ' (childlist (\n' + '\n'.join(children) + ')))'

        for obj in world.objects:
            properties = [object_property(p, offset) for p in obj.props]
            children = []
            object_nodes.append((obj.cls, node("object", obj.cls, properties), children))
            name = obj.get("Name")
            if name and obj.cls in WORLD_MODEL_CLASSES and obj.get("Pos") is not None:
                parents[name.lower()].append(children)

        temporary = output.with_suffix(".lta.tmp")
        with temporary.open("w", encoding="latin1", newline="\n") as stream:
            stream.write(f"(world (header ((versioncode 2) (comment \"LithEdit converter {converter_stamp()}\") (infostring {quote(info)})))\n(polyhedronlist (\n")
            roots = []
            terrain, detail, blockers = [], [], []
            for model in models:
                name = model.world_name.data
                nodes = data.render_data.render_nodes if model is main else render.get(name.lower(), ())
                children = model_children(name, model is main, parents, roots)
                grouped = defaultdict(list)
                faces = compact(reconstruct(model, nodes, stats), stats)
                if model is main:
                    faces = chain(faces, tuple(blocker_faces(source_stream)))
                for face in faces:
                    if any(offset):
                        origin, p, q = face.mapping
                        face = replace(face, points=tuple(add(point, offset) for point in face.points),
                                       mapping=(add(origin, offset), p, q))
                    grouped[(face.brush_type, face.lighting, face.clip_light)].append(face)
                    if face.texture:
                        textures.add(face.texture.lower())
                    for point in face.points:
                        for i,value in enumerate(point):
                            bounds[0][i] = min(bounds[0][i], value)
                            bounds[1][i] = max(bounds[1][i], value)
                for (kind, lighting, clip_light), faces in grouped.items():
                    for start in range(0, len(faces), 32):
                        batch = faces[start:start+32]
                        index = stats["brushes"]
                        stream.write(brush_lta(batch))
                        brush = node("brush", "Brush", [
                            f'(string "Name" () (data "DAT_{index}"))',
                            f'(string "Type" () (data "{kind}"))',
                            f'(string "Lighting" () (data "{lighting}"))',
                        ] + ([] if clip_light else ['(bool "ClipLight" () (data 0))']), f"(brushindex {index})") + ")"
                        if model is not main:
                            children.append(brush)
                        elif kind in {"Blocker", "ParticleBlocker", "Occluder", "SkyPortal"} or all(
                            face.texture.lower() == r"tex\invisible.dtx" for face in batch
                        ):
                            blockers.append(brush)
                        else:
                            points = [point for face in batch for point in face.points]
                            x, z = (
                                (min(point[axis] for point in points) + max(point[axis] for point in points)) / 2
                                for axis in (0, 2)
                            )
                            (detail if kind == "RenderOnly" else terrain).append((x, z, brush))
                        stats["brushes"] += 1
                        stats["polygons"] += len(batch)
            stream.write('))\n(nodehierarchy (worldnode (type null) (label "FoM:R-derived") '
                         '(nodeid 1) (flags (worldroot expanded)) (properties (propid 0)) (childlist (\n')
            models, classes = [], defaultdict(list)
            for cls, header, children in object_nodes:
                if children:
                    models.append(header + " (childlist (\n" + "\n".join(children) + ")))")
                else:
                    classes[cls].append(header + ")")
            groups = [container(label, [container(area, brushes) for area, brushes in area_groups(label, grouped)])
                      for label, grouped in (("Terrain", terrain), ("Render-only detail", detail))]
            groups.extend((container("Blockers/invisible", blockers), container("World models", models),
                           container("Objects", [container(cls, classes[cls]) for cls in sorted(classes)])))
            stream.write("\n".join(groups) + "))))\n(globalproplist (\n" + "\n".join(props) + ")))\n")
        temporary.replace(output)
    missing_dtx = sorted(texture for texture in textures
                         if texture.endswith(".dtx") and texture_dimensions(texture)[1])
    return dict(stats, objects=len(world.objects), bounds=bounds, source_offset=offset,
                textures=sorted(textures), missing_dtx_count=len(missing_dtx), missing_dtx=missing_dtx)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("maps", nargs="*", help="World names, defaults to all v85 snapshot maps")
    parser.add_argument("--replace", action="store_true", help="Regenerate existing LTA files")
    parser.add_argument("--stamp", action="store_true", help="Print the current converter stamp")
    args = parser.parse_args()
    if args.stamp:
        print(converter_stamp())
        return 0
    sys.path.insert(0, str(PARSER))
    sys.path.insert(0, str(ROOT.parent / "mapedit"))
    from kaitai_lithtech_dat_struct import LithtechDat
    from fomworld import World

    for path in (ASSETS, OUTPUT):
        guard_path(path)
    if OUTPUT.resolve() != ROOT.resolve() / "dedit_project/Worlds/fomr":
        parser.error(f"Output path must be local to LithEdit: {OUTPUT}")
    OUTPUT.mkdir(exist_ok=True)
    marker = OUTPUT / "DirTypeWorlds"
    if marker.resolve() != marker:
        parser.error(f"Marker must be a local file: {marker}")
    marker.touch(exist_ok=True)
    available = {p.stem.lower(): p for p in (ASSETS / "Worlds").glob("*.dat")}
    missing = [name for name in args.maps if name.lower() not in available]
    if missing:
        parser.error("Unknown snapshot worlds: " + ", ".join(missing))
    candidates = [available[name.lower()] for name in args.maps] if args.maps else sorted(available.values())
    out = ROOT / "build/fomr-converter"
    out.mkdir(parents=True, exist_ok=True)
    failed = False
    for source in candidates:
        with source.open("rb") as stream:
            if stream.read(4) != b"\x55\0\0\0":
                continue
        output = OUTPUT / (source.stem + ".lta")
        output_data = out / (source.stem + ".json")
        if output.exists() and not args.replace:
            print(f"{source.stem}: existing LTA kept (use --replace to regenerate)", flush=True)
            continue
        guard_path(source)
        for path in (output, output_data, output.with_suffix(".lta.tmp")):
            guard_path(path)
            if path.resolve() != path:
                parser.error(f"Output must be a local file: {path}")
        try:
            result = convert(source, output, LithtechDat, World)
        except (ValueError, OSError, IndexError, EOFError, struct.error) as error:
            result = {"error": str(error)}
            failed = True
        output_data.write_text(json.dumps(result, indent=2))
        print(source.stem, {key: value for key,value in result.items() if key != "textures"}, flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
