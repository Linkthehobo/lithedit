from bisect import bisect_left, bisect_right
from copy import copy
import json
from math import ceil, copysign, floor, hypot, isfinite
from pathlib import PureWindowsPath

from lta_edit import LtaDocument, Vec3, structural_edit
from edit_protocol import MAX_SELECTED_FACES, decimal_line, object_token


GRID_STEPS = (1, 2, 4, 8, 16, 32, 64, 128, 256)


def cross(a, b):
    x, y, z = a
    u, v, w = b
    return y * w - z * v, z * u - x * w, x * v - y * u


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def subtract(a, b):
    return tuple(x - y for x, y in zip(a, b))


def triangle_hit(origin, direction, triangle):
    a, b, c = triangle
    ab, ac = subtract(b, a), subtract(c, a)
    p = cross(direction, ac)
    determinant = dot(ab, p)
    if abs(determinant) < 1e-9:
        return None
    offset = subtract(origin, a)
    u = dot(offset, p) / determinant
    if not 0 <= u <= 1:
        return None
    q = cross(offset, ab)
    v = dot(direction, q) / determinant
    if v < 0 or u + v > 1:
        return None
    distance = dot(ac, q) / determinant
    return distance if distance >= 0 else None


def pick(doc: LtaDocument, origin: Vec3, direction: Vec3, *, face=False, point=False, hidden=()):
    length = hypot(*direction)
    if not length:
        return None
    direction = tuple(value / length for value in direction)
    nearest = float("inf")
    selected = None
    for brush in doc.brushes():
        if brush.id in hidden:
            continue
        for triangle, face_index in zip(brush.triangles, brush.triangle_faces):
            distance = triangle_hit(origin, direction, triangle)
            if distance is not None and distance < nearest:
                nearest, selected = distance, (brush.id, face_index) if face else brush.id
    if point and selected is not None:
        return selected, [start + nearest * axis for start, axis in zip(origin, direction)]
    return selected


class BrushEditFailure(list):
    def __init__(self, message):
        self.message = message
        super().__init__([f"status {message}"])


class BrushEdits:
    def _selection(self):
        if self.selected is None:
            return None
        return self.doc.brush(self.selected)

    def _outline(self, brush):
        edges = ([edge for node, face in self.selected_faces
                  for edge in self.doc.face_edges(node, face)]
                 if self.selected_faces else brush.edges)
        coordinates = (axis for edge in edges for point in edge for axis in point)
        return decimal_line(f"outline {len(edges)}", coordinates)

    def _select(self, brush_id, face=None, *, faces=()):
        if brush_id is not None and brush_id in self.hidden_ids():
            brush_id = face = None
        self.group = ()
        self.selected = brush_id
        self.selected_face = face
        self.selected_faces = (faces or ((brush_id, face),)) if face is not None else ()
        brush = self._selection()
        if brush is None:
            return ["select none"]
        name = " ".join(brush.name.splitlines())
        return [f"select {brush.id} {name}", self._outline(brush),
                *([f"selected-faces {len(self.selected_faces)}"] if self.selected_faces else [])]

    def _select_many(self, selection):
        if not isinstance(selection, (tuple, list)):
            return self._select(selection)
        if self.hidden:
            hidden = self.hidden_ids()
            selection = tuple(node for node in selection if node not in hidden)
        if len(selection) <= 1:
            return self._select(selection[0] if selection else None)
        self.group = tuple(selection)
        self.selected = selection[-1]
        self.selected_face = None
        self.selected_faces = ()
        edges = [edge for brush in selection for edge in self.doc.brush(brush).edges]
        return [f"select {self.selected} {len(selection)} brushes",
                "selection-group " + " ".join(map(str, selection)),
                decimal_line(f"outline {len(edges)}",
                             (axis for edge in edges for point in edge for axis in point))]

    def _toggle_face(self, hit):
        faces = self.selected_faces
        if hit in faces:
            faces = tuple(face for face in faces if face != hit)
        elif len(faces) == MAX_SELECTED_FACES:
            return [f"status Select up to {MAX_SELECTED_FACES} faces"]
        else:
            faces = (*faces, hit)
        return self._select(*faces[-1], faces=faces) if faces else self._select(None)

    def _toggle_brush(self, brush):
        if not self.doc.has_brush(brush):
            return ["status unknown brush"]
        previous = self.group or ((self.selected,) if self.selected is not None else ())
        selection = tuple(value for value in previous if value != brush) if brush in previous else (*previous, brush)
        return self._select_many(selection)

    def _group_bounds(self):
        boxes = [self.doc.bounds(brush) for brush in self.group]
        if not all(boxes):
            raise ValueError("Selected brush has no geometry")
        return tuple((min(axis[0] for axis in axes), max(axis[1] for axis in axes))
                     for axes in zip(*boxes))

    def _group_edit(self, command, values):
        before = self.doc.to_bytes()
        working = LtaDocument(before, texture_root=self.doc._texture_root)
        selected = self.group
        next_id = self._next_node_id
        brush = None
        try:
            if command in {"set-centre", "rotate", "scale"}:
                bounds = self._group_bounds()
                centre = tuple((low + high) / 2 for low, high in bounds)
            if command in {"translate", "set-centre", "duplicate", "move"}:
                if command == "move":
                    delta = (0, self.step * int(values[0]), 0)
                else:
                    numbers = tuple(map(float, values or (self.step, 0, 0)))
                    if len(numbers) != 3 or not all(isfinite(n) and abs(n) <= 1e9 for n in numbers):
                        raise ValueError("Invalid translation")
                    delta = tuple(self._snap(n) for n in numbers)
                    if command == "set-centre":
                        delta = tuple(a - b for a, b in zip(delta, centre))
            if command in {"rotate", "scale"}:
                axis, raw = values
                index = {"X": 0, "Y": 1, "Z": 2, "uniform": None}[axis]
                value = float(raw)
                if not isfinite(value) or abs(value) > 1e9:
                    raise ValueError("Invalid transform")
                if command == "rotate":
                    if index is None:
                        raise ValueError("Invalid rotation axis")
                    degrees = self._snap_to(value, self.rotation_snap)
                    if degrees % 360 == 0:
                        return []
                else:
                    sizes = tuple(high - low for low, high in bounds)
                    size = max(sizes) if index is None else sizes[index]
                    minimum = min(sizes) if index is None else size
                    if minimum <= 0 or value <= 0:
                        raise ValueError("Invalid scale")
                    increment = self.scale_snap * size / 100 or self.step
                    change = self._snap_to(value - size, increment)
                    if not change:
                        return []
                    change = max(change, ceil((self.step * size / minimum - size) / increment) * increment)
                    factor = (size + change) / size
            if command == "set-texture":
                mode, payload = values
                texture = json.loads(payload)
                if mode != "brush" or not isinstance(texture, str):
                    raise ValueError("Select one brush to edit an individual face")
            if command == "snap-floor":
                triangles = [triangle for other in self.doc.brushes() if other.id not in selected
                             for triangle in other.triangles]
            copies = []
            for brush in selected:
                if command in {"duplicate", "delete"}:
                    data, copy = structural_edit(working, brush, delta if command == "duplicate" else None, next_id)
                    working = LtaDocument(data, texture_root=working._texture_root)
                    if copy is not None:
                        next_id = copy + 1
                        copies.append(copy)
                elif command == "rotate":
                    working.rotate_brush(brush, axis, degrees, centre)
                elif command == "scale":
                    working.scale_brush(brush, axis, factor, centre)
                elif command == "set-texture":
                    working.set_texture(brush, None, texture)
                elif command == "snap-floor":
                    bounds = self.doc.bounds(brush)
                    if not bounds:
                        raise ValueError("Brush has no geometry")
                    (left, right), (bottom, _), (front, back) = bounds
                    samples = ((left, front), (left, back), (right, front), (right, back),
                               ((left + right) / 2, (front + back) / 2))
                    hits = (triangle_hit((x, bottom, z), (0, -1, 0), triangle)
                            for x, z in samples for triangle in triangles)
                    distance = min((hit for hit in hits if hit is not None), default=None)
                    if distance is None:
                        raise ValueError("No floor below brush")
                    working.translate_brush(brush, (0, -distance, 0))
                else:
                    working.translate_brush(brush, delta)
        except (ValueError, KeyError, IndexError) as error:
            name = self.doc.brush(brush).name + ": " if brush is not None else ""
            return BrushEditFailure(f"{name}{error}")
        after = working.to_bytes()
        if after == before:
            return []
        selection = tuple(copies) if command in {"duplicate", "delete"} else selected
        self._replace_document(after)
        self._next_node_id = next_id
        return self._record_structure(before, after, selection)

    def _update_outline(self):
        brush = self._selection()
        return [self._outline(brush)] if brush else []

    def _group_preview(self, brushes, include_baked):
        limit = 8192
        triangles = []
        try:
            for brush in brushes:
                triangles.extend(self.doc.preview(brush, limit - len(triangles), axes=True))
            if len(triangles) > limit:
                raise ValueError("Preview triangle limit exceeded")
            if not include_baked and not self.dirty:
                return ["preview none"]
            changed = any(
                not self._baked_document.has_brush(brush)
                or self.doc.preview(brush, limit, axes=True) != self._baked_document.preview(brush, limit, axes=True)
                for brush in brushes
            ) if self._baked_document is not None else any(
                self.doc.offset(brush) != self._baked_offsets.get(brush, (0, 0, 0))
                or brush in self._transformed or brush in self._material_edits
                for brush in brushes
            )
            replies = [f"preview {len(triangles)} 0 0 0" + (" material" if changed else "")]
            for texture, *data in triangles:
                values = [value for vector in data for value in vector]
                if (len(texture.encode("utf-8")) > 260 or any(ord(c) < 32 for c in texture)
                        or not all(isfinite(value) and abs(value) <= 1e12 for value in values)):
                    raise ValueError("Preview triangle exceeds protocol limits")
                replies.append(f"preview-triangle {json.dumps(texture, ensure_ascii=False)} "
                               + " ".join(format(value, ".9g") for value in values))
            return replies
        except ValueError:
            return ["preview none", "status Selection exceeds textured preview limits; showing outlines"]

    def _preview(self, include_baked=False):
        brushes = self.group or tuple(dict.fromkeys(node for node, _ in self.selected_faces))
        if len(brushes) > 1:
            return self._group_preview(brushes, include_baked)
        brush = self.selected
        if brush is None:
            return ["preview none"]
        structural = self._baked_document is not None
        baked_brush = structural and self._baked_document.has_brush(brush)
        current = self.doc.offset(brush)
        baked = self._baked_offsets.get(brush, (0, 0, 0))
        delta = tuple(a - b for a, b in zip(current, baked))
        explicit = structural or brush in self._transformed
        material = (brush in self._baked_textures
                    and self.doc.primary_textures(brush) != self._baked_textures[brush])
        if structural:
            material = (not baked_brush or self.doc.primary_textures(brush)
                        != self._baked_document.primary_textures(brush))
        if brush in self._baked_projections and (not structural or baked_brush):
            baked_mapping = (self._baked_document.texture_projections(brush) if structural
                             else self._baked_projections[brush])
            material |= self.doc.texture_projections(brush) != baked_mapping
        if not include_baked and not explicit and not any(delta) and not material:
            return ["preview none"]
        try:
            triangles = self.doc.preview(brush, 2048, axes=include_baked)
            baked_triangles = self._baked_triangles.get(brush)
            if baked_brush:
                original = self._baked_document.preview(brush, 2048)
                baked_triangles = [tuple(v[:3] for v in t[1:4]) for t in original]
            if not structural and explicit and baked_triangles is None:
                original = self.doc.preview(brush, 2048, original=True)
                baked_triangles = [tuple(tuple(v[i] + baked[i] for i in range(3)) for v in t[1:])
                                   for t in original]
            positions = [tuple(v[:3] for v in t[1:4]) for t in triangles]
            changed = explicit and baked_triangles is not None and positions != baked_triangles
            if not include_baked and not changed and not material and not any(delta):
                return ["preview none"]
            replies = [decimal_line(f"preview {len(triangles)}", (0, 0, 0) if explicit else delta)
                       + (" ghost" if changed else "") + (" material" if material else "")]
            for index, (texture, *data) in enumerate(triangles):
                values = [value for vertex in data[:3] for value in vertex]
                if changed:
                    values.extend(value for vertex in baked_triangles[index] for value in vertex)
                values.extend(value for axis in data[3:] for value in axis)
                if (len(texture.encode("utf-8")) > 260 or any(ord(c) < 32 for c in texture)
                        or not all(isfinite(value) and abs(value) <= 1e12 for value in values)):
                    raise ValueError("Brush exceeds textured preview limits")
                replies.append(f"preview-triangle {json.dumps(texture, ensure_ascii=False)} "
                               + " ".join(format(value, ".9g") for value in values))
            return replies
        except ValueError as error:
            return ["preview none", f"status {error}"]

    def _focus(self):
        brush = self._selection()
        if not brush or not brush.edges:
            return ["status nothing to focus on"]
        bounds = self._group_bounds() if self.group else self.doc.bounds(brush.id)
        centre = [(low + high) / 2 for low, high in bounds]
        radius = hypot(*((high - low) / 2 for low, high in bounds))
        return [decimal_line("focus", (*centre, radius))]

    def _cycle_step(self, direction):
        if direction == "+":
            i = min(len(GRID_STEPS) - 1, bisect_right(GRID_STEPS, self.step))
        else:
            i = max(0, bisect_left(GRID_STEPS, self.step) - 1)
        self.step = GRID_STEPS[i]
        return [f"step {self.step}"]

    def _rename_brush(self, brush, payload):
        if not self.doc.has_brush(brush):
            return ["status unknown brush"]
        try:
            name = json.loads(payload)
            before = self.doc.to_bytes()
            after = self.doc.renamed_brush_source(brush, name)
            if before == after:
                return []
            self._replace_document(after)
        except (ValueError, KeyError) as error:
            return [f"status {error}"]
        selection = self.group or ((self.selected,) if self.selected is not None else ())
        replies = self._record_structure(before, after, selection)
        return [*self._brush_list(), *replies] if self.group else replies

    def _structural_edit(self, values):
        if self.selected is None:
            return BrushEditFailure("nothing selected")
        try:
            displacement = None
            if values is not None:
                coordinates = tuple(map(float, values))
                if not all(isfinite(value) and abs(value) <= 1e9 for value in coordinates):
                    raise ValueError("Invalid duplicate displacement")
                displacement = tuple(self._snap(value) for value in coordinates)
            before = self.doc.to_bytes()
            after, selection = structural_edit(self.doc, self.selected, displacement,
                                               self._next_node_id)
            self._replace_document(after)
        except (ValueError, KeyError, IndexError) as error:
            return BrushEditFailure(f"{error}")

        return self._record_structure(before, after, selection)

    def _add_box(self, values, texture, *, exact=False, shape="box", parameter="8", direction="+x"):
        try:
            if shape not in {"box", "wedge", "cylinder", "stairs"}:
                raise ValueError("Unknown brush shape")
            if direction not in {"+x", "-x", "+z", "-z"}:
                raise ValueError("Invalid brush direction")
            count = int(parameter)
            if shape == "cylinder" and not 6 <= count <= 32:
                raise ValueError("Cylinder requires 6 to 32 sides")
            if shape == "stairs" and not 2 <= count <= 64:
                raise ValueError("Stairs require 2 to 64 steps")
            numbers = tuple(map(float, values))
            if not all(isfinite(value) and abs(value) <= 1e7 for value in numbers):
                raise ValueError("Invalid box placement")
            if exact:
                lower, upper = numbers[:3], numbers[3:]
                if any(lo >= hi for lo, hi in zip(lower, upper)):
                    raise ValueError("Box requires positive dimensions")
            else:
                origin, ray, size = numbers[:3], numbers[3:6], numbers[6:]
                magnitude = sum(value * value for value in ray) ** 0.5
                if not magnitude or any(value <= 0 for value in size):
                    raise ValueError("Box requires a ray and positive dimensions")
                ray = tuple(value / magnitude for value in ray)
                size = tuple(max(self.step, self._snap(value)) for value in size)
            template = next((brush for brush, props in self.doc._properties.items()
                             if props.get("Type") == "Normal"
                             and props.get("Lighting") in {"Lightmap", "Gouraud"}
                             and props.get("Visible") not in (0, "0", "false")
                             and props.get("ReceiveLight") not in (0, "0", "false")), None)
            if template is None:
                raise ValueError("No visible, lit normal brush to use as a template")
            catalog = {name.casefold(): name for name in self.doc.texture_paths()}
            if texture:
                requested = json.loads(texture)
                if not isinstance(requested, str):
                    raise ValueError("Expected a box texture path")
                name = catalog.get(requested.casefold())
            else:
                name = next((catalog[path.casefold()] for path in self.doc.primary_textures(template)
                             if path.casefold() in catalog), next(iter(catalog.values()), None))
            if name is None:
                raise ValueError("No matching box texture in the catalog")
            self.doc.texture_file(name)
            if not exact:
                hits = (triangle_hit(origin, ray, triangle)
                        for brush in self._visible_brushes() for triangle in brush.triangles)
                distance = min((hit for hit in hits if hit is not None), default=None)
                ray_distance = 512 if distance is None else distance
                point = tuple(start + ray_distance * delta for start, delta in zip(origin, ray))
                lower = (self._snap(point[0] - size[0] / 2),
                         self._snap(point[1]) if distance is None else point[1],
                         self._snap(point[2] - size[2] / 2))
                upper = tuple(a + b for a, b in zip(lower, size))
            before = self.doc.to_bytes()
            group = self.selected
            if shape == "stairs":
                axis = 0 if direction.endswith("x") else 2
                length = upper[axis] - lower[axis]
                rise = upper[1] - lower[1]
                working = self.doc
                ids = []
                for i in range(count):
                    index = i if direction.startswith("+") else count - i - 1
                    lo, hi = list(lower), list(upper)
                    lo[axis] = lower[axis] + length * index / count
                    hi[axis] = lower[axis] + length * (index + 1) / count
                    hi[1] = lower[1] + rise * (i + 1) / count
                    after, node = structural_edit(
                        working, template, None, self._next_node_id,
                        box=(group, lo, hi, name), brush_name=f"Stairs_{i + 1}")
                    ids.append(node)
                    working = LtaDocument(after, texture_root=self.doc._texture_root)
                selection = tuple(ids)
            else:
                after, selection = structural_edit(
                    self.doc, template, None, self._next_node_id,
                    box=(group, lower, upper, name), shape=shape, sides=count,
                    direction=direction, brush_name=shape.title())
            self._replace_document(after)
        except (ValueError, KeyError, IndexError) as error:
            return [f"status {error}"]
        if isinstance(selection, tuple):
            self._next_node_id = selection[-1] + 1
        return self._record_structure(before, after, selection)

    def _snap_floor(self):
        if self.selected is None:
            return BrushEditFailure("nothing selected")
        bounds = self.doc.bounds(self.selected)
        if not bounds:
            return BrushEditFailure("selected brush has no geometry")
        (left, right), (bottom, _), (front, back) = bounds
        samples = ((left, front), (left, back), (right, front), (right, back),
                   ((left + right) / 2, (front + back) / 2))
        triangles = [triangle for brush in self.doc.brushes() if brush.id != self.selected
                     for triangle in brush.triangles]
        hits = (triangle_hit((x, bottom, z), (0, -1, 0), triangle)
                for x, z in samples for triangle in triangles)
        distance = min((hit for hit in hits if hit is not None), default=None)
        if distance is None:
            return BrushEditFailure("no floor below selected brush")
        return self._translate((0, -distance, 0))

    def _translate(self, delta):
        if any(delta):
            brush = self.selected
            before = self.doc.brush_state(brush)
            self.doc.translate_brush(brush, delta)
            self._undo.append((brush, before, self.doc.brush_state(brush), delta))
            self._redo.clear()
        return self._update_outline()

    def _transform(self, command, axis, value):
        brush = self.selected
        if brush is None:
            return BrushEditFailure("nothing selected")
        try:
            value = float(value)
            if not isfinite(value) or abs(value) > 1e9:
                raise ValueError
            index = {"X": 0, "Y": 1, "Z": 2, "uniform": None}[axis]
            bounds = self.doc.bounds(brush)
            pivot = tuple((low + high) / 2 for low, high in bounds)
            before = self.doc.brush_state(brush)
            if command == "rotate" and index is not None:
                degrees = self._snap_to(value, self.rotation_snap)
                if degrees % 360 == 0:
                    return self._update_outline()
                self.doc.rotate_brush(brush, axis, degrees, pivot)
            elif command == "scale":
                sizes = tuple(high - low for low, high in bounds)
                size = max(sizes) if index is None else sizes[index]
                minimum = min(sizes) if index is None else size
                if minimum <= 0 or value <= 0:
                    raise ValueError
                # Snap the size change. Uniform scale uses the longest dimension.
                increment = self.scale_snap * size / 100 or self.step
                change = self._snap_to(value - size, increment)
                if not change:
                    return self._update_outline()
                lowest = self.step * size / minimum
                change = max(change, ceil((lowest - size) / increment) * increment)
                if not change:
                    return self._update_outline()
                self.doc.scale_brush(brush, axis, (size + change) / size, pivot)
            else:
                raise ValueError
        except (KeyError, ValueError):
            return BrushEditFailure(f"invalid {command}")
        self._undo.append((brush, before, self.doc.brush_state(brush)))
        self._redo.clear()
        self._transformed.add(brush)
        return self._update_outline()

    def _details(self):
        if self.selected is None:
            return ["details none"]
        try:
            bounds = self._group_bounds() if self.group else self.doc.bounds(self.selected)
        except ValueError:
            return ["details none"]
        if not bounds:
            return ["details none"]
        centre = [(low + high) / 2 for low, high in bounds]
        size = [high - low for low, high in bounds]
        properties, textures = self.doc.details(self.selected)
        if self.group:
            members = [self.doc.details(brush) for brush in self.group]
            properties = {key: value if all(props.get(key) == value for props, _ in members) else "Mixed"
                          for key, value in properties.items()}
            textures = sorted(set(textures).intersection(*(set(names) for _, names in members)))

        def quoted(text):
            return json.dumps(" ".join(text.splitlines()), ensure_ascii=False)

        return [decimal_line("details", (*centre, *size)),
                *(f"{key.lower()} {quoted(properties.get(key, ''))}" for key in ("Type", "Lighting")),
                *(f"texture {quoted(texture)}" for texture in textures),
                *([f"face-texture {quoted(self.doc.face_texture(self.selected, self.selected_face))}"]
                  if self.selected_face is not None else [])]

    @staticmethod
    def _snap_to(value, increment):
        return copysign(floor(abs(value) / increment + 0.5) * increment, value)

    def _snap(self, value):
        return self._snap_to(value, self.step)

    def _translate_vector(self, values):
        if self.selected is None:
            return BrushEditFailure("nothing selected")
        try:
            coordinates = tuple(map(float, values))
        except ValueError:
            return BrushEditFailure("invalid translation")
        if not all(isfinite(value) and abs(value) <= 1e9 for value in coordinates):
            return BrushEditFailure("invalid translation")
        delta = tuple(self._snap(value) for value in coordinates)
        return self._translate(delta) if any(delta) else []

    def _set_centre(self, values):
        if self.selected is None:
            return ["status nothing selected"]
        try:
            coordinates = tuple(map(float, values))
        except ValueError:
            return ["status invalid brush centre"]
        if not all(isfinite(value) and abs(value) <= 1e9 for value in coordinates):
            return ["status invalid brush centre"]
        bounds = self.doc.bounds(self.selected)
        if not bounds:
            return ["status nothing to move"]
        snapped = [self._snap(value) for value in coordinates]
        return self._translate(tuple(value - (low + high) / 2
                                     for value, (low, high) in zip(snapped, bounds)))

    def _brush_list(self):
        def encoded(value):
            return value.encode("utf-8").hex() or "-"

        rows = self.doc.outliner()
        lines = [f"brush-list {len(rows)}"]
        groups = set()

        def append(record):
            for start in range(0, len(record), 4000):
                prefix = "brush-part" if start + 4000 < len(record) else "brush-row"
                lines.append(f"{prefix} {record[start:start + 4000]}")

        for brush_id, name, hint, path in rows:
            parent = "-"
            for group_id, label in path:
                if group_id not in groups:
                    append(f"g g{group_id} {parent} {encoded(label)} -")
                    groups.add(group_id)
                parent = f"g{group_id}"
            append(f"b {brush_id} {parent} {encoded(name)} {encoded(hint)}")
        lines.append("brush-list-end")
        return lines

    def _set_texture(self, mode, payload):
        if self.selected is None or (mode == "face" and self.selected_face is None):
            return ["status select a brush or face first"]
        targets = self.selected_faces if mode == "face" else ((self.selected, None),)
        return self._edit_texture(targets, payload)

    def _edit_single_texture(self, brush, face, payload, *, align=False):
        if not self.doc.has_brush(brush):
            return ["status Unknown brush"]
        before = self.doc.brush_state(brush)
        try:
            if align:
                action, *values = payload.split()
                value = float(values[0]) if values else None
                baked = self.doc.texture_projections(brush)
                if not self.doc.align_texture(brush, face, action, value):
                    return ["status texture alignment unchanged"]
                self._baked_projections.setdefault(brush, baked)
            else:
                name = json.loads(payload)
                if not isinstance(name, str):
                    raise ValueError("Expected a texture path")
                baked = self.doc.primary_textures(brush)
                if not self.doc.set_texture(brush, face, name):
                    return ["status texture already assigned"]
                self._baked_textures.setdefault(brush, baked)
        except (OSError, ValueError) as error:
            return [f"status {error}"]
        self._material_edits.add(brush)
        self._undo.append((brush, before, self.doc.brush_state(brush)))
        self._redo.clear()
        return []

    def _edit_texture(self, targets, payload, *, align=False):
        targets = tuple(dict.fromkeys(targets))
        for brush, face in targets:
            if not self.doc.has_brush(brush):
                return ["status Unknown brush"]
            if face is not None and not 0 <= face < len(self.doc.primary_textures(brush)):
                return ["status Unknown face"]
        start = len(self._undo)
        redo = self._redo[:]
        baked_textures = self._baked_textures.copy()
        baked_projections = self._baked_projections.copy()
        material = self._material_edits.copy()
        unchanged = "status texture alignment unchanged" if align else "status texture already assigned"
        for brush, face in targets:
            replies = self._edit_single_texture(brush, face, payload, align=align)
            if replies and replies[0].startswith("status ") and replies[0] != unchanged:
                for node, before, _ in reversed(self._undo[start:]):
                    self.doc.restore_brush(node, before)
                del self._undo[start:]
                self._redo[:] = redo
                self._baked_textures = baked_textures
                self._baked_projections = baked_projections
                self._material_edits = material
                return replies
        entries = self._undo[start:]
        if len(entries) > 1:
            self._undo[start:] = [("combined", entries)]
        return self._update_outline() if entries else [unchanged]

    def _replace_texture(self, payload, *, preview):
        try:
            scope, args = payload.split(maxsplit=1)
            # Decode the two quoted paths independently, preserving spaces.
            decoder = json.JSONDecoder()
            source, end = decoder.raw_decode(args)
            target = json.loads(args[end:])
            if not isinstance(source, str) or not isinstance(target, str):
                raise ValueError("Expected two texture paths")
            source_key = str(PureWindowsPath(source)).casefold()
            if source_key == str(PureWindowsPath(target)).casefold():
                raise ValueError("Choose two different textures")
            self.doc.texture_file(target)
            if scope == "selection" and self.selected_faces:
                candidates = self.selected_faces
            else:
                brushes = (brush.id for brush in self.doc.brushes()) if scope == "map" else (
                    self.group or ((self.selected,) if self.selected is not None else ()))
                candidates = ((brush, face) for brush in brushes
                              for face in range(len(self.doc.primary_textures(brush))))
            matches = [(brush, face) for brush, face in candidates
                       if str(PureWindowsPath(self.doc.face_texture(brush, face))).casefold() == source_key]
        except (ValueError, OSError) as error:
            return [f"status {error}"]
        if preview:
            return [f"replace-preview {len(matches)} {payload}"]
        if matches:
            replies = self._edit_texture(matches, json.dumps(target))
            if any(reply.startswith("status ") for reply in replies):
                return replies
        else:
            replies = []
        return [*replies, f"replace-count {len(matches)}"]

    def _texture_list(self):
        paths = self.doc.texture_paths()
        return [f"texture-list {len(paths)}", *(f"texture-row {json.dumps(path)}" for path in paths),
                "texture-list-end"]
