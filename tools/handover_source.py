"""Compare the editable object and brush sections of two DEdit LTAs."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
import re
import struct


TOKEN = re.compile(r'"[^"]*"|[()]|[^\s()"]+')
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def parse(path):
    tag, sections = _parse_text(path.read_text(encoding="latin1"))
    if tag != "world":
        raise ValueError(f"Expected a DEdit world in {path}")
    return list(sections)


# The editor re-checks each edit's "before" text, which is the previous edit's "after".
@lru_cache(maxsize=2)
def _parse_text(text):
    stack = [[]]
    for match in TOKEN.finditer(text):
        token = match[0]
        if token == "(":
            stack.append([])
        elif token == ")":
            node = tuple(stack.pop())
            stack[-1].append(node)
        else:
            stack[-1].append(float(token) if NUMBER.fullmatch(token) else token)
    ((tag, *sections),), = stack
    return tag, tuple(sections)


def field(fields, tag):
    return next((item[1:] for item in fields if isinstance(item, tuple) and item[:1] == (tag,)), ())


def unquote(value):
    return value.strip('"')


def single_precision(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def property_value(value):
    if isinstance(value, tuple):
        return tuple(map(property_value, value))
    return single_precision(value) if isinstance(value, float) else value


def coordinate(value):
    # DEdit loads single-precision points and saves them with six decimal places.
    return round(single_precision(value), 6) or 0.0


def matched(before, after):
    """Cancel identical entries before pairing changed entries in source order."""
    remaining = list(after)
    unmatched = []
    for item in before:
        if item in remaining:
            remaining.remove(item)
        else:
            unmatched.append(item)
    count = min(len(unmatched), len(remaining))
    return remaining[count:], unmatched[count:], zip(unmatched[:count], remaining[:count])


@dataclass
class Brush:
    bounds: tuple
    faces: Counter
    textures: Counter
    assignments: Counter
    parent: str


def read_world(path):
    sections = parse(path)
    (polyhedra,) = field(sections, "polyhedronlist")
    (proplists,) = field(sections, "globalproplist")
    objects, brushes = defaultdict(list), defaultdict(list)

    def visit(node, parent=""):
        fields = node[1:]
        (kind,) = field(fields, "type")
        if kind in {"object", "brush"}:
            props = field(fields, "properties")
            (pid,) = field(props, "propid")
            (entries,) = proplists[int(pid)][1:]
            values = {unquote(prop[1]): prop for prop in entries}
            name = field(values.get("Name", ()), "data")
            name = unquote(name[0]) if name else ""
            if kind == "object":
                (cls,) = field(props, "name")
                properties = {
                    key: (prop[0], frozenset(prop[2]), property_value(
                        field(prop, "data") or (('""',) if prop[0] == "string" else ())
                    ))
                    for key, prop in values.items()
                }
                parent = f"{name or '(unnamed)'} ({unquote(cls)})"
                objects[parent].append(properties)
            else:
                (index,) = field(fields, "brushindex")
                points = [tuple(map(coordinate, point[:3]))
                          for point in field(polyhedra[int(index)][1], "pointlist")]
                (polygons,) = field(polyhedra[int(index)][1], "polylist")
                faces, textures, assignments = Counter(), Counter(), Counter()
                for polygon in polygons:
                    vertices = tuple(sorted(points[int(i)] for i in field(polygon, "f")))
                    layers = {0: field(polygon, "textureinfo")}
                    for extra in field(polygon, "textures"):
                        layers.update((int(slot), layer[1:]) for slot, layer in extra)
                    names = []
                    for slot, layer in sorted(layers.items()):
                        label = field(layer, "name")
                        texture = unquote(label[0]).lower().replace("/", "\\") if label else ""
                        if texture and texture != "default":
                            names.append((slot, texture))
                    names = tuple(names)
                    faces[vertices] += 1
                    textures.update(names)
                    assignments[vertices, names] += 1
                axes = list(zip(*points))
                bounds = (tuple(map(min, axes)), tuple(map(max, axes))) if axes else ()
                (node_id,) = field(fields, "nodeid")
                brushes[name or f"Brush #{int(node_id)}"].append(Brush(bounds, faces, textures, assignments, parent))
        children = field(fields, "childlist")
        if children:
            for child in children[0]:
                visit(child, parent)

    (root,) = field(sections, "nodehierarchy")
    visit(root)
    return objects, brushes


def bounds(brush):
    return f"{brush.bounds[0]} to {brush.bounds[1]}" if brush.bounds else "none"


def describe(brush):
    def xyz(values):
        return "(" + ", ".join(f"{value:g}" for value in values) + ")"

    placement = "no vertices"
    if brush.bounds:
        low, high = brush.bounds
        centre = xyz((a + b) / 2 for a, b in zip(low, high))
        size = xyz(b - a for a, b in zip(low, high))
        placement = f"centre {centre}, size {size}"
    primary = sorted((-count, texture) for (slot, texture), count in brush.textures.items() if slot == 0)
    texture = primary[0][1] if primary else "none"
    parent = f", parent {brush.parent}" if brush.parent else ""
    return f"{placement}, main texture {texture}{parent}"


def texture_delta(counts):
    return ", ".join(f"{count} x {name}" + (f" (layer {slot})" if slot else "")
                     for (slot, name), count in sorted(counts.items())) or "none"


def source_changes(before, after):
    if before.read_bytes() == after.read_bytes():
        return []
    (old_objects, old_brushes), (new_objects, new_brushes) = map(read_world, (before, after))
    rows = []
    for label in sorted(old_objects.keys() | new_objects.keys()):
        added, removed, pairs = matched(old_objects[label], new_objects[label])
        rows.extend(f"Object added: {label}" for _ in added)
        rows.extend(f"Object removed: {label}" for _ in removed)
        for a, b in pairs:
            props = sorted(key for key in a.keys() | b.keys() if a.get(key) != b.get(key))
            rows.append(f"Object properties changed: {label}: {', '.join(props)}")
    for label in sorted(old_brushes.keys() | new_brushes.keys()):
        added, removed, pairs = matched(old_brushes[label], new_brushes[label])
        rows.extend(f"Brush added: {describe(brush)}, bounds {bounds(brush)}" for brush in added)
        rows.extend(f"Brush removed: {describe(brush)}, bounds {bounds(brush)}" for brush in removed)
        for a, b in pairs:
            if a.faces != b.faces:
                rows.append(f"Brush geometry moved or changed: {describe(a)}, bounds {bounds(a)} -> {bounds(b)}")
            if a.textures != b.textures:
                rows.append(f"Brush textures changed: {describe(a)}, bounds {bounds(b)}. "
                            f"{texture_delta(a.textures - b.textures)} -> {texture_delta(b.textures - a.textures)}")
            elif a.faces == b.faces and a.assignments != b.assignments:
                rows.append(f"Brush texture assignments changed: {describe(a)}, bounds {bounds(b)}")
    return rows
