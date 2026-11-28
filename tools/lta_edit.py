"""Edit brush geometry and texture projections without reserializing an LTA."""
from copy import copy
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path, PureWindowsPath
import os
import re
from struct import unpack
from stat import FILE_ATTRIBUTE_REPARSE_POINT
from math import cos, sin, radians, isfinite, hypot, tau
from statistics import median

from guard import project_path
from handover_source import NUMBER, TOKEN, field, unquote

PROJECT_ROOT = Path(__file__).resolve().parents[1]

Vec3 = tuple[float, float, float]
DEDIT_POINTLIST = re.compile(rb"\(\s+pointlist(?=\s|\()")


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _unit(axis):
    length = hypot(*axis)
    if not length:
        raise ValueError("Degenerate texture projection or face")
    return tuple(x / length for x in axis)


def _projection_axes(normal):
    dominant = max(range(3), key=lambda i: abs(normal[i]))
    return ((2, 1), (0, 2), (0, 1))[dominant]


def _projection_density(doc):
    lengths = [hypot(*(v.value for v in axis))
               for _, geometry in doc._brushes.values()
               for _, mapping in geometry.mappings if mapping
               for axis in mapping[1:]]
    return median(length for length in lengths if length > 0) if any(lengths) else 1


def _aligned_projection(vertices, mapping, action, value, size):
    origin, u, v = mapping
    if action == "scale":
        return origin, tuple(x / value for x in u), tuple(x / value for x in v)
    if action == "flip_u":
        return origin, tuple(-x for x in u), v
    if action == "flip_v":
        return origin, u, tuple(-x for x in v)

    if len(vertices) < 3:
        raise ValueError("Degenerate texture projection or face")
    anchor = vertices[0]
    edges = [tuple(x - y for x, y in zip(point, anchor)) for point in vertices[1:]]
    crosses = (_cross(a, b) for a, b in zip(edges, edges[1:]))
    normal = _unit(max(crosses, key=lambda axis: hypot(*axis)))
    if action == "reset":
        p, q = _projection_axes(normal)
        return (0, 0, 0), tuple(value if i == p else 0 for i in range(3)), tuple(
            value if i == q else 0 for i in range(3))
    if action == "rotate":
        angle = radians(value % 360)
        sine, cosine = sin(angle), cos(angle)
        if value % 90 == 0:
            sine, cosine = round(sine), round(cosine)

        def rotate(axis):
            along_normal = _dot(axis, normal) * (1 - cosine)
            return tuple(a * cosine + b * sine + n * along_normal
                         for a, b, n in zip(axis, _cross(normal, axis), normal))
        return origin, rotate(u), rotate(v)

    if action in {"shift_u", "shift_v"}:
        axis, other = (u, v) if action == "shift_u" else (v, u)
        direction = _unit(_cross(other, normal))
        signed_step = value if _dot(direction, axis) >= 0 else -value
        return tuple(x + signed_step * d for x, d in zip(origin, direction)), u, v

    # Solve for the origin in the face plane so both projected minima map to zero.
    u_dir, v_dir = _cross(v, normal), _cross(normal, u)
    determinant = _dot(u, u_dir)
    if abs(determinant) <= 1e-12 * hypot(*u) * hypot(*v):
        raise ValueError("Degenerate texture projection or face")
    offsets = []
    axes = []
    for axis, direction, pixels in zip((u, v), (u_dir, v_dir), size):
        values = [0, *(_dot(edge, axis) for edge in edges)]
        low, high = min(values), max(values)
        if high <= low:
            raise ValueError("Degenerate texture projection or face")
        offsets.append(tuple(x * (low / determinant) for x in direction))
        axes.append(tuple(x * pixels / (high - low) for x in axis))
    return tuple(sum(coords) for coords in zip(anchor, *offsets)), *axes


@dataclass
class BrushRef:
    id: int
    name: str
    triangles: list[tuple[Vec3, Vec3, Vec3]]
    edges: list[tuple[Vec3, Vec3]]
    triangle_faces: list[int]


@dataclass(frozen=True, slots=True)
class ObjectProperty:
    kind: str
    flags: tuple
    value: object


@dataclass(frozen=True, slots=True)
class ObjectRef:
    id: int
    class_name: str
    properties: dict[str, ObjectProperty]

    @property
    def name(self):
        return self.properties.get("Name", ObjectProperty("", (), "")).value

    @property
    def position(self):
        prop = self.properties.get("Pos")
        return prop.value if prop else None

    @property
    def rotation(self):
        prop = self.properties.get("Rotation")
        return prop.value if prop else None


    @property
    def model_reference(self):
        for key in ("Filename", "Model", "ModelFilename", "ModelFile"):
            prop = self.properties.get(key)
            if prop and prop.kind == "string" and prop.value:
                return prop.value
        return ""

VECTOR_TAGS = {"vector": "vector", "rotation": "eulerangles", "color": "vector"}


def object_property(entry):
    kind, _, flags = entry[:3]
    data = field(entry, "data")
    value = data
    if kind in VECTOR_TAGS and len(data) == 1 and isinstance(data[0], tuple):
        value = data[0][1] if len(data[0]) == 2 else data
    elif kind == "string" and (not data or isinstance(data[0], str)):
        value = unquote(data[0]) if data else ""
    elif len(data) == 1 and isinstance(data[0], float):
        value = data[0]
    return ObjectProperty(kind, flags, value)


def property_tokens(kind, value):
    if kind == "string" and isinstance(value, str) and not any(c in value for c in '\"\r\n\0'):
        try:
            return [b'"' + value.encode("latin1") + b'"']
        except UnicodeEncodeError:
            pass
    if kind == "bool" and type(value) is bool:
        return [b"1" if value else b"0"]
    if kind in {"long", "longint"} and type(value) is int and -(2 ** 31) <= value < 2 ** 31:
        return [str(value).encode("ascii")]
    if kind == "real":
        values = (value,)
    elif kind in VECTOR_TAGS and isinstance(value, (list, tuple)) and len(value) == 3:
        values = value
    else:
        raise ValueError(f"Invalid value for {kind} property")
    if all(type(v) in {float, int} and abs(v) <= 3.4028234663852886e38 for v in values):
        return [format(v, ".17g").encode("ascii") for v in values]
    raise ValueError(f"Invalid value for {kind} property")


def property_spans(source, start, end):
    stack = []
    records = {}
    for match in TOKEN.finditer(source[start:end].decode("latin1")):
        token = match[0]
        if token == "(":
            stack.append([start + match.start(), [], []])
        elif token == ")":
            opening, atoms, children = stack.pop()
            closing = start + match.end()
            if len(stack) == 2:
                kind, name = [word for word, _, _ in atoms[:2]]
                payload = next((child for child in children if child[2] and
                                child[2][0][0] == "data"), None)
                records[unquote(name)] = (kind, closing - 1, payload)
            if stack:
                stack[-1][2].append((opening, closing, atoms, children))
        else:
            stack[-1][1].append((token, start + match.start(), start + match.end()))
    return records


@dataclass(frozen=True, slots=True)
class Coordinate:
    value: float
    start: int
    end: int


class TextToken(str):
    def __new__(cls, value, start, end):
        token = super().__new__(cls, value)
        token.start, token.end = start, end
        return token


@dataclass(slots=True)
class Geometry:
    points: list[Vec3]
    coordinates: list[tuple[Coordinate, Coordinate, Coordinate]]
    faces: list[tuple[int, ...]]
    mappings: list
    labels: list
    texture_vectors: list
    planes: list
    fixed: bool
    textures: tuple[str, ...]


def polyhedron_geometry(node, fixed):
    fields = node[1]
    points = field(fields, "pointlist")
    (polygons,) = field(fields, "polylist")
    coordinates = [point[:3] for point in points]
    textures = set()
    faces = []
    mappings = []
    labels = []
    texture_vectors = []
    planes = []
    for polygon in polygons:
        faces.append(tuple(int(index.value) for index in field(polygon, "f")))
        layer = field(polygon, "textureinfo")
        label = field(layer, "name")
        labels.append(label[0] if label else None)
        mappings.append((unquote(label[0]) if label else "default",
                         tuple(vector[:3] for vector in layer[:3]) if len(layer) >= 3 else None))
        normal, distance = field(polygon, "n"), field(polygon, "dist")
        if faces[-1] and len(normal) == 3 and len(distance) == 1:
            planes.append((normal, distance[0], faces[-1][0]))
        layers = [layer]
        for entries in field(polygon, "textures"):
            layers.extend(layer[1:] for _, layer in entries)
        for slot, layer in enumerate(layers):
            if layer:
                coordinates.append(layer[0][:3])
                texture_vectors.extend(layer[1:3])
                label = field(layer, "name")
                if slot and label and unquote(label[0]).lower() != "default":
                    textures.add(unquote(label[0]))
    return Geometry([tuple(axis.value for axis in point[:3]) for point in points],
                    coordinates, faces, mappings, labels, texture_vectors, planes, fixed, tuple(sorted(textures)))


# Bytes up to the end of the last parsed polyhedronlist, its fixed-point flag, and the
# parser stack there. Object edits leave that ~80% of a map untouched, so it is reused.
_parsed_geometry = None


def parse_with_geometry(source):
    global _parsed_geometry
    stack = [[]]
    position = 0
    fixed = DEDIT_POINTLIST.search(source) is not None
    kept = _parsed_geometry
    if kept and kept[1] == fixed and len(source) > len(kept[0]) and source.startswith(kept[0]):
        # Geometry is never changed after parsing, so the closed nodes can be shared.
        position = len(kept[0])
        stack = [list(level) for level in kept[2]]
    # Latin-1 gives a one-to-one mapping from regex string offsets to byte offsets.
    # Compact each polyhedron as soon as it closes to release its token objects.
    for match in TOKEN.finditer(source.decode("latin1"), position):
        token = match[0]
        if token == "(":
            stack.append([])
        elif token == ")":
            if len(stack) == 1:
                raise ValueError("Unexpected closing parenthesis in LTA")
            node = tuple(stack.pop())
            if len(stack) == 4 and node[:1] == ("polyhedron",):
                node = polyhedron_geometry(node, fixed)
            stack[-1].append(node)
            if len(stack) == 2 and node[:1] == ("polyhedronlist",):
                _parsed_geometry = (source[:match.end()], fixed, [list(level) for level in stack])
        elif NUMBER.fullmatch(token):
            value = float(token)
            if len(stack) > 4 and stack[2][:1] == ["polyhedronlist"]:
                value = Coordinate(value, *match.span())
            stack[-1].append(value)
        else:
            if token.startswith('"') and len(stack) > 4 and stack[2][:1] == ["polyhedronlist"]:
                token = TextToken(token, *match.span())
            stack[-1].append(token)
    if len(stack) != 1 or len(stack[0]) != 1 or stack[0][0][:1] != ("world",):
        raise ValueError("Expected a complete DEdit world")
    return stack[0][0][1:]


def splice(source, replacements):
    chunks = []
    cursor = 0
    for start, end, value in sorted(replacements):
        chunks.extend((source[cursor:start], value))
        cursor = end
    chunks.append(source[cursor:])
    return b"".join(chunks)


_spanned_geometry = None  # Like _parsed_geometry, for structural_spans.


def _span_stack(stack):
    return [[start, kind, {key: list(value) if isinstance(value, list) else value
                           for key, value in fields.items()}] for start, kind, fields in stack]


def structural_spans(source):
    """Locate editable records without formatting any surrounding source."""
    global _spanned_geometry
    stack = []
    position = 0
    nodes, geometry, properties, references = {}, [], [], set()
    kept = _spanned_geometry
    if kept and len(source) > len(kept[0]) and source.startswith(kept[0]):
        position = len(kept[0])
        stack = _span_stack(kept[1])
        nodes, geometry, properties, references = dict(kept[2]), list(kept[3]), list(kept[4]), set(kept[5])
    for token in TOKEN.finditer(source.decode("latin1"), position):
        word = token[0]
        if word == "(":
            stack.append([token.start(), "", {}])
        elif word == ")":
            start, kind, fields = stack.pop()
            end = token.end()
            if kind == "worldnode":
                if "nodeid" in fields:
                    node_id = int(fields["nodeid"][0])
                    if node_id in nodes:
                        raise ValueError("Duplicate node IDs in source")
                    nodes[node_id] = (start, end, fields)
            elif kind == "polyhedron" and len(stack) == 3:
                geometry.append((start, end))
            elif kind == "proplist" and len(stack) == 3:
                properties.append((start, end))
            elif kind in {"type", "brushindex", "nodeid", "propid", "litheditorder"} and "value" in fields:
                parent = stack[-1]
                if kind == "propid" and parent[1] == "properties":
                    parent = stack[-2]
                if parent[1] == "worldnode":
                    parent[2][kind] = fields["value"]
                elif kind == "nodeid":
                    references.add(int(fields["value"][0]))
            elif kind == "childlist" and stack[-1][1] == "worldnode":
                last = end - 1  # The last non-space byte before the closing parenthesis.
                while last and source[last - 1] in b" \t\n\r\x0b\x0c":
                    last -= 1
                stack[-1][2]["childlist"] = last - 1
                stack[-1][2]["childlist_span"] = (start, end)
            elif "ref" in kind or kind.endswith("id"):
                references.update(fields.get("ids", ()))
            if kind == "polyhedronlist" and len(stack) == 1:
                _spanned_geometry = (source[:end], _span_stack(stack), dict(nodes), list(geometry),
                                     list(properties), set(references))
        elif not stack[-1][1]:
            stack[-1][1] = word
        elif stack[-1][1] in {"type", "brushindex", "nodeid", "propid", "litheditorder"}:
            stack[-1][2].setdefault("value", (word, *token.span()))
        elif word.lstrip("+-").isdigit() and (
            "ref" in stack[-1][1] or stack[-1][1].endswith("id")
        ):
            stack[-1][2].setdefault("ids", []).append(int(word))
    return nodes, geometry, properties, references


def structural_edit(doc, brush, displacement, minimum_id, *, box=None, shape="box", sides=8, direction="+x", brush_name="Box"):
    source = doc.to_bytes()
    nodes, geometry, properties, references = structural_spans(source)
    start, end, fields = nodes[brush]
    index = int(fields["brushindex"][0])
    poly_start, poly_end = geometry[index]
    if box is None and "childlist" in fields:
        raise ValueError("Brush has child nodes")
    if box is None and displacement is None:
        if brush in references:
            raise ValueError("Brush is referenced by node ID")
        replacements = [(start, end, b""), (poly_start, poly_end, b"")]
        for other_id, (_, _, other) in nodes.items():
            if other_id == brush or "brushindex" not in other:
                continue
            value, left, right = other["brushindex"]
            if int(value) == index:
                raise ValueError("Brush geometry is shared by another node")
            if int(value) > index:
                replacements.append((left, right, str(int(value) - 1).encode("ascii")))
        return splice(source, replacements), None

    new_id = max(max(nodes) + 1, minimum_id)
    if new_id > 0xffffffff:
        raise ValueError("No higher node ID available")
    name = brush_name if box is not None else doc.brush(brush).name + "_copy"
    used = {row[1].casefold() for row in doc.outliner()}
    stem = name
    suffix = 2
    while name.casefold() in used:
        name = f"{stem}{suffix}"
        suffix += 1
    prop_start, prop_end = properties[int(fields["propid"][0])]
    prop = source[prop_start:prop_end]
    name_field = re.compile(rb'(\(\s*string\s+"Name"\s+\([^()]*\)\s+\(\s*data\s+)"[^"]*"')
    quoted = b'"' + name.encode("latin1") + b'"'
    prop, count = name_field.subn(lambda match: match[1] + quoted, prop, count=1)
    if not count:
        opening = re.match(rb'\(\s*proplist\s+\(', prop).end()
        prop = prop[:opening] + b'(string "Name" () (data ' + quoted + b')) ' + prop[opening:]

    if box is None:
        node = splice(source[start:end], [
            (left - start, right - start, str(value).encode("ascii"))
            for key, value in (("nodeid", new_id), ("brushindex", len(geometry)), ("propid", len(properties)))
            for _, left, right in (fields[key],)
        ])
        node_position = end
        polyhedron = source[poly_start:poly_end]
    else:
        group, lower, upper, texture = box
        node = (f'(worldnode (type brush) (brushindex {len(geometry)}) (nodeid {new_id}) '
                f'(flags ()) (properties (name "Brush") (propid {len(properties)})))').encode("ascii")
        if group is None:
            root = min(nodes.values(), key=lambda record: record[0])
            node_position = root[2]["childlist"]
        else:
            node_position = nodes[group][1]
        polyhedron = box_geometry(doc, lower, upper, texture, shape, sides, direction)
    source = splice(source, [
        (node_position, node_position, b"\n" + node),
        (geometry[-1][1], geometry[-1][1], b"\n" + polyhedron),
        (properties[-1][1], properties[-1][1], b"\n" + prop),
    ])
    if box is not None:
        return source, new_id
    copy = LtaDocument(source, texture_root=doc._texture_root)
    copy.translate_brush(new_id, displacement)
    return copy.to_bytes(), new_id


def box_geometry(doc, lower, upper, texture, shape="box", sides=8, direction="+x"):
    x, y, z = lower
    X, Y, Z = upper
    points = ((x, y, z), (X, y, z), (X, Y, z), (x, Y, z),
              (x, y, Z), (X, y, Z), (X, Y, Z), (x, Y, Z))
    density = _projection_density(doc)
    fixed = DEDIT_POINTLIST.search(doc._source) is not None

    def vector(values):
        return " ".join(format(value, ".6f" if fixed else ".15g") for value in values)

    faces = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 4, 7, 3),
             (5, 1, 2, 6), (0, 1, 5, 4), (7, 6, 2, 3)]
    if shape == "wedge":
        low_edges = {"+x": {3: 0, 7: 4}, "-x": {2: 1, 6: 5},
                     "+z": {2: 1, 3: 0}, "-z": {6: 5, 7: 4}}
        collapsed = low_edges[direction]
        remaining = [i for i in range(8) if i not in collapsed]
        points = tuple(points[i] for i in remaining)
        faces = [tuple(dict.fromkeys(remaining.index(collapsed.get(i, i)) for i in face))
                 for face in faces]
        faces = [face for face in faces if len(face) >= 3]
    elif shape == "cylinder":
        ring = [(x + (X - x) * (1 + cos(tau * i / sides)) / 2,
                 z + (Z - z) * (1 + sin(tau * i / sides)) / 2)
                for i in range(sides)]
        points = tuple((px, py, pz) for py in (y, Y) for px, pz in ring)
        faces = [tuple(range(sides)), tuple(reversed(range(sides, 2 * sides)))]
        for i in range(sides):
            j = (i + 1) % sides
            faces.append((j, i, i + sides, j + sides))

    points = tuple(tuple(float(value) for value in vector(point).split()) for point in points)
    pointlist = " ".join(f"({vector(point)} 255 255 255 255)" for point in points)
    planes = []
    for face in faces:
        if _degenerate_face(points, face):
            raise ValueError("Degenerate brush face")
        a, b, c = (points[i] for i in face[:3])
        normal = _unit(_cross(tuple(v - u for u, v in zip(a, b)),
                              tuple(v - u for u, v in zip(a, c))))
        planes.append((" ".join(map(str, face)), normal, _dot(normal, a)))
    axes = [vector(density if i == j else 0 for i in range(3)) for j in range(3)]
    polygons = " ".join(
        f'(editpoly (f {indices}) (n {vector(normal)}) (dist {vector((distance,))}) '
        f'(textureinfo (0 0 0) ({axes[p]}) ({axes[q]}) (sticktopoly 1) (name "{texture}")) '
        '(flags) (shade 0 0 0) (physicsmaterial "Default") (surfacekey "") (textures ()))'
        for indices, normal, distance in planes
        for p, q in (_projection_axes(normal),)
    )
    tag = " pointlist" if fixed else "pointlist"
    return (f"(polyhedron ((color 128 128 128) ({tag} {pointlist}) "
            f"(polylist ({polygons}))))").encode("ascii")


def property_value_changes(span, encoded):
    kind, closing, payload = span
    if payload is None and kind == "string":
        changes = [(closing, closing, b" (data " + encoded[0] + b")")]
    elif payload is not None:
        _, _, atoms, children = payload
        if kind in VECTOR_TAGS and len(children) == 1 and len(children[0][3]) == 1:
            atoms = children[0][3][0][2]
        else:
            atoms = atoms[1:]
        if len(atoms) != len(encoded):
            raise ValueError("Unsupported object property layout")
        changes = [(left, right, new) for (old, left, right), new in zip(atoms, encoded)
                   if old.encode("latin1") != new and
                   not (NUMBER.fullmatch(old) and NUMBER.fullmatch(new.decode("latin1"))
                        and float(old) == float(new))]
    else:
        raise ValueError("Missing object property data")
    return changes


def _degenerate_face(points, face):
    vertices = tuple(dict.fromkeys(points[i] for i in face))
    if len(vertices) < 3:
        return True
    (ax, ay, az), (bx, by, bz) = vertices[:2]
    ux, uy, uz = bx - ax, by - ay, bz - az
    for cx, cy, cz in vertices[2:]:
        vx, vy, vz = cx - ax, cy - ay, cz - az
        if max(abs(uy * vz - uz * vy), abs(uz * vx - ux * vz),
               abs(ux * vy - uy * vx)) > 1e-8:
            return False
    return True

class LtaDocument:
    def __init__(self, source: bytes, *, texture_root=None, objects_only=False):
        self._source = source
        self._texture_root = texture_root
        self._texture_paths = None
        self._texture_overrides = {}
        sections = parse_with_geometry(source)
        (polyhedra,) = field(sections, "polyhedronlist")
        (proplists,) = field(sections, "globalproplist")
        (root,) = field(sections, "nodehierarchy")
        self._brushes: dict[int, tuple[str, Geometry]] = {}
        self._offsets: dict[int, tuple[Decimal, ...]] = {}
        self._properties: dict[int, dict[str, str | float]] = {}
        self._overrides = {}
        self._raw_overrides = {}
        self._refs: dict[int, BrushRef] = {}
        self._validation_geometry = {}
        self._validation_textures = {}
        self._group_paths = {}
        self._visibility_groups = {}
        self._objects = {}
        self._object_prop_ids = {}
        self._prop_users = {}
        self._object_values = {}
        self._property_replacements = {}
        self._object_spans = None
        self.max_node_id = 0
        pending = [(root, (), True)]
        while pending:
            raw_node, path, is_root = pending.pop()
            node = raw_node[1:]
            children = field(node, "childlist")
            node_ids = field(node, "nodeid")
            node_type = field(node, "type")
            if node_ids:
                self.max_node_id = max(self.max_node_id, int(node_ids[0]))
            if children:
                child_path = path
                if not is_root and node_ids:
                    group_id = int(node_ids[0])
                    self._visibility_groups.setdefault(group_id, set())
                    for parent_id, _ in path:
                        self._visibility_groups[parent_id].add(group_id)
                    label = field(node, "label")
                    group_name = unquote(label[0]) if label else ""
                    child_path = (*path, (group_id, group_name or f"Node #{group_id}"))
                pending.extend((child, child_path, False) for child in reversed(children[0]))
            if node_ids and node_type in {("object",), ("brush",)}:
                for group_id, _ in path:
                    self._visibility_groups[group_id].add(int(node_ids[0]))
            props = field(node, "properties")
            prop_ids = field(props, "propid")
            if prop_ids:
                prop_id = int(prop_ids[0])
                self._prop_users[prop_id] = self._prop_users.get(prop_id, 0) + 1
            if node_type == ("object",):
                object_id = int(node_ids[0])
                class_name, = field(props, "name")
                entries = proplists[prop_id][1]
                self._objects[object_id] = ObjectRef(object_id, unquote(class_name), {
                    unquote(entry[1]): object_property(entry) for entry in entries
                })
                self._object_prop_ids[object_id] = prop_id
            if objects_only or node_type != ("brush",):
                continue
            (node_id,) = field(node, "nodeid")
            (index,) = field(node, "brushindex")
            (prop_id,) = field(field(node, "properties"), "propid")
            properties = proplists[int(prop_id)][1]
            name = next((unquote(field(prop, "data")[0]) for prop in properties
                         if prop[1] == '"Name"' and field(prop, "data")), "")
            brush_id = int(node_id)
            self._properties[brush_id] = {
                unquote(prop[1]): unquote(value) if isinstance(value, str) else value
                for prop in properties
                if prop[1] in ('"Type"', '"Lighting"', '"Visible"', '"ReceiveLight"')
                for value in field(prop, "data")[:1]
            }
            self._group_paths[brush_id] = path
            self._brushes[brush_id] = (name or f"Brush #{brush_id}", polyhedra[int(index)])

    @classmethod
    def load(cls, path: Path, **options) -> "LtaDocument":
        return cls(path.read_bytes(), **options)

    @property
    def changed(self) -> bool:
        return bool(self._offsets or self._overrides or self._texture_overrides
                    or self._property_replacements)

    def object(self, object_id):
        actor = self._objects[object_id]
        values = self._object_values.get(object_id)
        return replace(actor, properties=actor.properties | values) if values else actor

    def objects(self):
        return [self.object(object_id) for object_id in self._objects]

    def renamed_brush_source(self, brush_id, name):
        encoded = property_tokens("string", name)
        if not name.strip():
            raise ValueError("Brush name cannot be empty")
        if any(node != brush_id and label.casefold() == name.casefold()
               for node, label, *_ in self.outliner()):
            raise ValueError("Brush name is already in use")
        source = self.to_bytes()
        nodes, _, properties, _ = structural_spans(source)
        _, _, fields = nodes[brush_id]
        value, left, right = fields["propid"]
        start, end = properties[int(value)]
        spans = property_spans(source, start, end)
        if "Name" in spans:
            changes = property_value_changes(spans["Name"], encoded)
        else:
            opening = start + re.match(rb"\(\s*proplist\s+\(", source[start:end]).end()
            changes = [(opening, opening, b'(string "Name" () (data ' + encoded[0] + b')) ')]
        if self._prop_users[int(value)] == 1:
            return splice(source, changes)
        renamed = splice(source[start:end], [(a - start, b - start, data) for a, b, data in changes])
        return splice(source, [(left, right, str(len(properties)).encode("ascii")),
                               (properties[-1][1], properties[-1][1], b"\n" + renamed)])

    def set_object_property(self, object_id, name, value):
        actor = self._objects[object_id]
        original = actor.properties[name]
        encoded = property_tokens(original.kind, value)
        prop_id = self._object_prop_ids[object_id]
        if self._prop_users[prop_id] != 1:
            raise ValueError("Object property list is shared")
        if self._object_spans is None:
            self._object_spans = structural_spans(self._source)[2]
        span = property_spans(self._source, *self._object_spans[prop_id])[name]
        key = (object_id, name)
        if value == original.value:
            self._property_replacements.pop(key, None)
            self._object_values.get(object_id, {}).pop(name, None)
            return
        self._property_replacements[key] = property_value_changes(span, encoded)
        if isinstance(value, list):
            value = tuple(value)
        self._object_values.setdefault(object_id, {})[name] = replace(original, value=value)

    def object_edit_copy(self):
        """Copy that may take set_object_property calls without touching this document."""
        clone = copy(self)
        clone._property_replacements = dict(self._property_replacements)
        clone._object_values = {key: dict(values) for key, values in self._object_values.items()}
        return clone

    def validation_brushes(self):
        for node, (name, geometry) in self._brushes.items():
            points = self._points(node)
            cached = self._validation_geometry.get(node)
            if cached is None or cached[0] != points:
                cached = self._validation_geometry[node] = (
                    points, tuple((min(axis), max(axis)) for axis in zip(*points)),
                    tuple(index for index, face in enumerate(geometry.faces)
                          if _degenerate_face(points, face)),
                )
            overrides = self._texture_overrides.get(node, {})
            labels = self._validation_textures.get(node)
            if labels is None or labels[0] != overrides:
                labels = self._validation_textures[node] = (
                    overrides.copy(), frozenset(self.primary_textures(node)).union(geometry.textures))
            yield node, name, cached[1], labels[1], cached[2]

    def inherit_validation_cache(self, previous):
        for node, (_, geometry) in self._brushes.items():
            if node not in previous._brushes:
                continue
            old_geometry = previous._brushes[node][1]
            cached = previous._validation_geometry.get(node)
            if cached and cached[0] == geometry.points and old_geometry.faces == geometry.faces:
                self._validation_geometry[node] = cached
            labels = previous._validation_textures.get(node)
            if (labels and not labels[0] and old_geometry.labels == geometry.labels
                    and old_geometry.textures == geometry.textures):
                self._validation_textures[node] = labels

    def outliner(self):
        return [(brush_id, name, self._properties[brush_id].get("Type", ""),
                 self._group_paths[brush_id])
                for brush_id, (name, _) in self._brushes.items()]

    def delete_object(self, object_id):
        return self.edit_objects((object_id,))[0]

    def duplicate_object(self, object_id, minimum_id=0):
        source, (new_id,) = self.edit_objects((object_id,), minimum_id, duplicate=True)
        return source, new_id

    def edit_objects(self, ids, minimum_id=0, *, duplicate=False):
        source = self.to_bytes()
        nodes, _, properties, references = structural_spans(source)
        changes = []
        copies = []
        copy_properties = []
        names = {actor.name.casefold() for actor in self.objects()} if duplicate else set()
        next_id = max(self.max_node_id + 1, minimum_id)
        for object_id in ids:
            actor = self.object(object_id)
            start, end, fields = nodes[object_id]
            label = f"object {object_id} ({actor.name})"
            if not duplicate:
                if "childlist" in fields or object_id in references:
                    raise ValueError(f"{label}: Object has children or is referenced by node ID")
                changes.append((start, end, b""))
                continue
            if "childlist" in fields:
                raise ValueError(f"{label}: Object has child nodes")
            if next_id > 0xffffffff:
                raise ValueError(f"{label}: No higher node ID available")
            name_property = actor.properties.get("Name")
            if name_property is None or name_property.kind != "string":
                raise ValueError(f"{label}: Object has no string Name property")
            stem = (actor.name or actor.class_name) + "_copy"
            name = stem
            suffix = 2
            while name.casefold() in names:
                name = f"{stem}{suffix}"
                suffix += 1
            names.add(name.casefold())
            prop_start, prop_end = properties[int(fields["propid"][0])]
            prop = source[prop_start:prop_end]
            _, closing, payload = property_spans(prop, 0, len(prop))["Name"]
            (quoted,) = property_tokens("string", name)
            if payload is None:
                name_change = (closing, closing, b" (data " + quoted + b")")
            else:
                _, left, right = payload[2][1]
                name_change = (left, right, quoted)
            prop = splice(prop, [name_change])
            node = splice(source[start:end], [
                (left - start, right - start, str(value).encode("ascii"))
                for key, value in (("nodeid", next_id), ("propid", len(properties) + len(copies)))
                for _, left, right in (fields[key],)
            ])
            changes.append((end, end, b"\n" + node))
            copy_properties.append(b"\n" + prop)
            copies.append(next_id)
            next_id += 1
        if copy_properties:
            last_property = properties[-1][1]
            changes.append((last_property, last_property, b"".join(copy_properties)))
        return splice(source, changes), tuple(copies)

    def place_object(self, template, object_id, position, rotation, minimum_id=0):
        source = self.to_bytes()
        nodes, _, properties, _ = structural_spans(source)
        template_source = source if template is self else template.to_bytes()
        if template is self:
            template_nodes, template_properties = nodes, properties
        else:
            template_nodes, _, template_properties, _ = structural_spans(template_source)
        actor = template.object(object_id)
        _, _, fields = template_nodes[object_id]
        start, end = template_properties[int(fields["propid"][0])]
        prop = template_source[start:end]

        new_id = max(self.max_node_id + 1, minimum_id)
        if new_id > 0xffffffff:
            raise ValueError("No higher node ID available")
        names = {obj.name.casefold() for obj in self.objects()}
        stem = actor.name or actor.class_name
        suffix = 1
        while f"{stem}_{suffix:02d}".casefold() in names:
            suffix += 1
        name = f"{stem}_{suffix:02d}"
        class_token, = property_tokens("string", actor.class_name)
        node = (f'(worldnode (type object) (nodeid {new_id}) (flags ()) '
                f'(properties (name {class_token.decode("latin1")}) '
                f'(propid {len(properties)})))').encode("latin1")
        _, root_end, root = min(nodes.values(), key=lambda record: record[0])
        insertion = root.get("childlist", root_end - 1)
        if "childlist" not in root:
            node = b"(childlist (" + node + b"))"
        last_property = properties[-1][1]
        spans = property_spans(prop, 0, len(prop))
        changes = []
        for key, value in (("Name", name), ("Pos", position), ("Rotation", rotation)):
            changes.extend(property_value_changes(spans[key], property_tokens(actor.properties[key].kind, value)))
        return splice(source, [(insertion, insertion, b"\n" + node),
                               (last_property, last_property, b"\n" + splice(prop, changes))]), new_id

    def has_brush(self, brush_id):
        return brush_id in self._brushes

    def brushes(self) -> list[BrushRef]:
        return [self.brush(brush_id) for brush_id in self._brushes]

    def brush(self, brush_id: int) -> BrushRef:
        cached = self._refs.get(brush_id)
        if cached is not None:
            return cached
        name, geometry = self._brushes[brush_id]
        points = self._points(brush_id)
        triangles = []
        edges = {}
        triangle_faces = []
        for face_index, face in enumerate(geometry.faces):
            if len(face) < 3:
                continue
            for i in range(1, len(face) - 1):
                triangle_faces.append(face_index)
                triangles.append((points[face[0]], points[face[i]], points[face[i + 1]]))
            for a, b in zip(face, (*face[1:], face[0])):
                edges.setdefault((min(a, b), max(a, b)), (points[a], points[b]))
        brush = BrushRef(brush_id, name, triangles, list(edges.values()), triangle_faces)
        self._refs[brush_id] = brush
        return brush

    def _points(self, brush_id: int) -> list[Vec3]:
        _, geometry = self._brushes[brush_id]
        if brush_id not in self._overrides and brush_id not in self._offsets:
            return geometry.points
        return [self._vector(brush_id, point, position=True)
                for point in geometry.coordinates[:len(geometry.points)]]

    def _vector(self, brush, coordinates, *, position=False):
        values = tuple(self._overrides.get(brush, {}).get(c.start, c.value) for c in coordinates)
        if not position or brush not in self._offsets:
            return values
        return tuple(float(Decimal(str(value)) + delta)
                     for value, delta in zip(values, self.offset(brush)))

    def _slots(self, brush):
        geometry = self._brushes[brush][1]
        yield from (c for vector in geometry.coordinates + geometry.texture_vectors for c in vector)
        for normal, distance, vertex in geometry.planes:
            yield from normal
            yield distance

    def brush_state(self, brush):
        replacements = self._replacements(brush)
        return tuple(replacements.get(c.start, self._source[c.start:c.end]).decode("latin1")
                     for c in self._slots(brush)) + tuple(
            self._texture_overrides.get(brush, {}).get(label.start, str(label))
            for label in self._labels(brush))

    def restore_brush(self, brush, state):
        self._offsets.pop(brush, None)
        self._refs.pop(brush, None)
        slots = tuple(self._slots(brush))
        overrides = {label.start: value for label, value in
                     zip(self._labels(brush), state[len(slots):], strict=True) if value != label}
        if overrides:
            self._texture_overrides[brush] = overrides
        else:
            self._texture_overrides.pop(brush, None)
        raw = {c.start: value.encode("ascii") for c, value in zip(slots, state[:len(slots)], strict=True)
               if value.encode("ascii") != self._source[c.start:c.end]}
        values = {start: float(value) for start, value in raw.items()}
        if raw:
            self._raw_overrides[brush] = raw
        else:
            self._raw_overrides.pop(brush, None)
        if values:
            self._overrides[brush] = values
        else:
            self._overrides.pop(brush, None)

    def _transform(self, brush, point_transform, texture_origin, texture_axis, normal_transform):
        geometry = self._brushes[brush][1]
        overrides = {}
        def record(coordinates, values):
            for c, value in zip(coordinates, values):
                if not isfinite(value):
                    raise ValueError("Brush transform must be finite")
                if value != c.value:
                    overrides[c.start] = value

        points = len(geometry.points)
        for index, coordinates in enumerate(geometry.coordinates):
            transform = point_transform if index < points else texture_origin
            record(coordinates, transform(self._vector(brush, coordinates, position=True)))
        for coordinates in geometry.texture_vectors:
            record(coordinates, texture_axis(self._vector(brush, coordinates)))
        for normal, distance, vertex in geometry.planes:
            n = self._vector(brush, normal)
            if not any(n):
                continue
            point = point_transform(self._vector(brush, geometry.coordinates[vertex], position=True))
            new_normal = normal_transform(n)
            record(normal, new_normal)
            record((distance,), (sum(a * b for a, b in zip(new_normal, point)),))
        self._offsets.pop(brush, None)
        self._refs.pop(brush, None)
        self._raw_overrides.pop(brush, None)
        if overrides:
            self._overrides[brush] = overrides
        else:
            self._overrides.pop(brush, None)

    def rotate_brush(self, brush_id, axis, degrees, pivot):
        index = {"X": 0, "Y": 1, "Z": 2}[axis]
        a, b = (index + 1) % 3, (index + 2) % 3
        angle = radians(degrees % 360)
        sine, cosine = sin(angle), cos(angle)
        if degrees % 90 == 0:
            sine, cosine = round(sine), round(cosine)

        def rotate(vector):
            result = list(vector)
            result[a] = vector[a] * cosine - vector[b] * sine
            result[b] = vector[a] * sine + vector[b] * cosine
            return tuple(result)

        def point(vector):
            return tuple(value + centre for value, centre in
                         zip(rotate(tuple(value - centre for value, centre in zip(vector, pivot))), pivot))

        self._transform(brush_id, point, point, rotate, rotate)

    def scale_brush(self, brush_id, axis_or_uniform, factor, pivot):
        if not isfinite(factor) or factor <= 0:
            raise ValueError("Brush scale must be positive and finite")
        index = {"X": 0, "Y": 1, "Z": 2, "uniform": None}[axis_or_uniform]
        factors = tuple(factor if index is None or i == index else 1 for i in range(3))
        def point(vector):
            return tuple(centre + (value - centre) * scale
                         for value, centre, scale in zip(vector, pivot, factors))

        def normal(vector):
            transformed = tuple(value / scale for value, scale in zip(vector, factors))
            length = hypot(*transformed)
            return tuple(value / length for value in transformed)

        centre = tuple((low + high) / 2 for low, high in self.bounds(brush_id))
        shift = tuple(after - before for after, before in zip(point(centre), centre))

        def origin(vector):
            return tuple(value + delta for value, delta in zip(vector, shift))

        self._transform(brush_id, point, origin, lambda vector: vector, normal)

    def _plane_distance(self, brush, normal, coordinate):
        distance = self._overrides.get(brush, {}).get(coordinate.start, coordinate.value)
        return distance + sum(a * float(b) for a, b in zip(normal, self.offset(brush)))

    def translation_snapshot(self):
        return self._offsets.copy()

    def offset(self, brush_id: int):
        return self._offsets.get(brush_id, (Decimal(0),) * 3)

    def preview(self, brush_id: int, limit: int, *, original=False, axes=False):
        _, geometry = self._brushes[brush_id]
        count = sum(max(0, len(face) - 2) for face in geometry.faces)
        if count > limit:
            raise ValueError("Brush is too large for textured preview")
        points = geometry.points if original else self._points(brush_id)
        triangles = []
        for index, (face, (texture, mapping)) in enumerate(zip(geometry.faces, geometry.mappings)):
            if not original:
                texture = self.face_texture(brush_id, index)
            if len(face) < 3:
                continue
            vertices = []
            p = q = (0, 0, 0)
            if mapping and not original:
                origin = self._vector(brush_id, mapping[0], position=True)
                p, q = (self._vector(brush_id, vector) for vector in mapping[1:])
            for index in face:
                u = v = 0
                if mapping and not original:
                    relative = tuple(x - o for x, o in zip(points[index], origin))
                    u = sum(x * axis for x, axis in zip(relative, p))
                    v = sum(x * axis for x, axis in zip(relative, q))
                vertices.append((*points[index], u, v))
            triangles.extend((texture, vertices[0], vertices[i], vertices[i + 1], *((p, q) if axes else ()))
                             for i in range(1, len(vertices) - 1))
        return triangles

    def bounds(self, brush_id: int):
        return [(min(axis), max(axis)) for axis in zip(*self._points(brush_id))]

    def details(self, brush_id: int):
        geometry = self._brushes[brush_id][1]
        textures = set(geometry.textures)
        textures.update(self.face_texture(brush_id, i) for i in range(len(geometry.faces)))
        return self._properties[brush_id], tuple(sorted(t for t in textures if t.lower() != "default"))

    def face_edges(self, brush_id, index):
        points = self._points(brush_id)
        face = self._brushes[brush_id][1].faces[index]
        return [(points[a], points[b]) for a, b in zip(face, (*face[1:], face[0]))]

    def primary_textures(self, brush_id):
        return tuple(self.face_texture(brush_id, index)
                     for index in range(len(self._brushes[brush_id][1].faces)))

    def _labels(self, brush_id):
        return (label for label in self._brushes[brush_id][1].labels if label is not None)

    def face_texture(self, brush_id, index):
        label = self._brushes[brush_id][1].labels[index]
        if label is None:
            return "default"
        return unquote(self._texture_overrides.get(brush_id, {}).get(label.start, label))

    def texture_paths(self):
        if self._texture_paths is None:
            self._texture_paths = {}
            if self._texture_root is not None:
                try:
                    root = self._texture_path(self._texture_root / "Tex")
                except (OSError, ValueError):
                    return self._texture_paths.values()
                pending = [root] if root.is_dir() else []
                names = []
                while pending:
                    with os.scandir(self._texture_path(Path(pending.pop()))) as entries:
                        for entry in entries:
                            if entry.is_dir(follow_symlinks=False):
                                if not getattr(entry.stat(follow_symlinks=False),
                                               "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                                    pending.append(entry.path)
                            elif entry.name.lower().endswith(".dtx") and entry.is_file(follow_symlinks=False):
                                path = Path(entry.path).relative_to(self._texture_root)
                                name = str(PureWindowsPath(path))
                                if len(name) <= 260 and all(32 <= ord(c) < 127 and c != '"' for c in name):
                                    names.append(name)
                for name in sorted(names, key=str.lower):
                    self._texture_paths.setdefault(name.lower(), name)
        return self._texture_paths.values()

    def _texture_path(self, path):
        root = PROJECT_ROOT if self._texture_root.is_relative_to(PROJECT_ROOT) else self._texture_root
        return project_path(root, path)

    def texture_file(self, name):
        path = PureWindowsPath(name)
        self.texture_paths()
        canonical = self._texture_paths.get(str(path).lower())
        if canonical is None:
            raise ValueError("Unknown texture")
        current = self._texture_path(self._texture_root.joinpath(*PureWindowsPath(canonical).parts))
        if not current.is_file():
            raise ValueError("Unknown texture")
        return current

    def set_texture(self, brush_id, face_index, texture_path):
        path = PureWindowsPath(texture_path)
        if path.drive or path.root or ".." in path.parts:
            raise ValueError("Invalid texture path")
        self.texture_paths()
        name = self._texture_paths.get(str(path).lower())
        if name is None:
            raise ValueError("Unknown texture")
        self.texture_file(name)
        labels = self._brushes[brush_id][1].labels
        if face_index is not None:
            if not 0 <= face_index < len(labels):
                raise ValueError("Unknown face")
            labels = [labels[face_index]]
        if any(label is None for label in labels):
            raise ValueError("Face has no primary texture projection")
        updated = self._texture_overrides.get(brush_id, {}).copy()
        for label in labels:
            if name.lower() == unquote(label).lower():
                updated.pop(label.start, None)
            else:
                updated[label.start] = f'"{name}"'
        if updated == self._texture_overrides.get(brush_id, {}):
            return False
        if updated:
            self._texture_overrides[brush_id] = updated
        else:
            self._texture_overrides.pop(brush_id, None)
        return True

    def texture_projections(self, brush):
        return tuple(tuple(self._vector(brush, vector, position=i == 0)
                           for i, vector in enumerate(mapping)) if mapping else None
                     for _, mapping in self._brushes[brush][1].mappings)

    def align_texture(self, brush, face, action, value):
        geometry = self._brushes[brush][1]
        if face is not None and not 0 <= face < len(geometry.faces):
            raise ValueError("Unknown face")
        points = self._points(brush)
        projections = self.texture_projections(brush)
        overrides = self._overrides.get(brush, {}).copy()
        raw = self._raw_overrides.get(brush, {}).copy()
        indices = range(len(geometry.faces)) if face is None else (face,)
        if action == "reset":
            value = _projection_density(self)
        for index in indices:
            mapping = geometry.mappings[index][1]
            if mapping is None:
                raise ValueError("Face has no primary texture projection")
            vertices = [points[i] for i in geometry.faces[index]]
            size = None
            if action == "fit":
                with self.texture_file(self.face_texture(brush, index)).open("rb") as stream:
                    header = stream.read(12)
                if len(header) != 12 or not all(size := unpack("<HH", header[8:])):
                    raise ValueError("Texture has invalid dimensions")
            vectors = _aligned_projection(vertices, projections[index], action, value, size)
            for slot, (coordinates, vector) in enumerate(zip(mapping, vectors)):
                for axis, (coordinate, result) in enumerate(zip(coordinates, vector)):
                    if not isfinite(result) or abs(result) > 1e12:
                        raise ValueError("Texture projection exceeds preview limits")
                    if result == projections[index][slot][axis]:
                        continue
                    if slot == 0:
                        result = float(Decimal(str(result)) - self.offset(brush)[axis])
                    if geometry.fixed:
                        result = round(result, 6)
                    if result == coordinate.value:
                        overrides.pop(coordinate.start, None)
                    else:
                        overrides[coordinate.start] = result
                    raw.pop(coordinate.start, None)
        if overrides == self._overrides.get(brush, {}):
            return False
        for target, updated in ((self._overrides, overrides), (self._raw_overrides, raw)):
            if updated:
                target[brush] = updated
            else:
                target.pop(brush, None)
        return True

    def move_brush(self, brush_id: int, dy: float) -> None:
        self.translate_brush(brush_id, (0, dy, 0))

    def translate_brush(self, brush_id: int, displacement: Vec3) -> None:
        if brush_id not in self._brushes:
            raise KeyError(brush_id)
        delta = tuple(Decimal(str(value)) for value in displacement)
        if not all(value.is_finite() for value in delta):
            raise ValueError("Brush displacement must be finite")
        previous = self._offsets.get(brush_id, (Decimal(0),) * 3)
        offset = tuple(value + shift for value, shift in zip(previous, delta))
        self._refs.pop(brush_id, None)
        if any(offset):
            self._offsets[brush_id] = offset
        else:
            self._offsets.pop(brush_id, None)

    def _replacements(self, brush_id):
        geometry = self._brushes[brush_id][1]
        values = self._overrides.get(brush_id, {}).copy()
        if brush_id in self._offsets:
            for point in geometry.coordinates:
                for coordinate, delta in zip(point, self.offset(brush_id)):
                    if delta:
                        value = values.get(coordinate.start, coordinate.value)
                        values[coordinate.start] = float(Decimal(str(value)) + delta)
            if brush_id in self._overrides:
                for normal, distance, vertex in geometry.planes:
                    values[distance.start] = self._plane_distance(
                        brush_id, self._vector(brush_id, normal), distance)
        raw = self._raw_overrides.get(brush_id, {})
        original = self._overrides.get(brush_id, {})
        return {start: raw[start] if start in raw and value == original[start]
                else (f"{value:.6f}" if geometry.fixed else repr(value).removesuffix(".0")).encode("ascii")
                for start, value in values.items()}

    def to_bytes(self) -> bytes:
        if not self.changed:
            return self._source
        replacements = []
        for brush_id in self._offsets.keys() | self._overrides.keys():
            values = self._replacements(brush_id)
            replacements.extend((c.start, c.end, values[c.start])
                                for c in self._slots(brush_id) if c.start in values)
        for brush_id, values in self._texture_overrides.items():
            replacements.extend((label.start, label.end, values[label.start].encode("ascii"))
                                for label in self._labels(brush_id) if label.start in values)
        for changes in self._property_replacements.values():
            replacements.extend(changes)
        return splice(self._source, replacements)
