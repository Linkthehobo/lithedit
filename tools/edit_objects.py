from base64 import b64encode
from copy import copy
import json
from math import floor, hypot, isfinite, radians
from pathlib import PureWindowsPath
import re
import zlib

import edit_config
from editor_models import model_bottom
from guard import guard_path, project_path
from lta_edit import LtaDocument
from source_gates import object_properties, object_property_problems
from edit_brushes import BrushEditFailure, pick, triangle_hit
from edit_protocol import decimal_line, object_token
from edit_save import _SourceBytes

SURFACE_REACH = 256.0  # How far above a dragged object's origin Surface Snapping looks for a top.


class ObjectEdits:
    def _object_details(self, object_id):
        actor = self.doc.object(object_id)
        surface = "-"
        texture = "-"
        if actor.position is not None:
            hit = pick(self.doc, actor.position, (0, -1, 0), face=True)
            if hit is not None:
                brush, face = hit
                surface = f"{brush}/{face}"
                texture = object_token(self.doc.face_texture(brush, face) or "")
        lines = [f"object-details-start {object_id} {surface} {texture}"]
        for key, prop in actor.properties.items():
            value = prop.value if isinstance(prop.value, str) else json.dumps(prop.value)
            record = f"{prop.kind} {object_token(key)} {object_token(value)}"
            for start in range(0, len(record), 4000):
                tag = "object-property-part" if start + 4000 < len(record) else "object-property"
                lines.append(f"{tag} {record[start:start + 4000]}")
        return lines + ["object-details-end"]

    @staticmethod
    def _model_reference(actor):
        return next((prop.value for key, prop in actor.properties.items()
                     if prop.kind == "string" and prop.value
                     and ("model" in key.lower() or key == "Filename")), "")

    def _object_list(self):
        actors = self.doc.objects()
        lines = [f"object-list {len(actors)}"]
        for actor in actors:
            label = str(actor.name).encode("utf-8").hex() or "-"
            actor_class = actor.class_name.encode("utf-8").hex() or "-"
            position = " ".join(map(str, actor.position)) if actor.position is not None else "-"
            lines.append(f"object-row {actor.id} {label} {actor_class} {position}")
            model = self._model_reference(actor)
            subtype = actor.properties.get("Type")
            if subtype and subtype.kind == "string" and subtype.value:
                lines.append(f"object-subtype {actor.id} {object_token(subtype.value[:400])}")
            if PureWindowsPath(model).suffix.lower() in {".abc", ".ltb"}:
                lines.append(f"object-model {actor.id} {object_token(model[:400])}")
            if actor.rotation is not None:
                xyz = " ".join(map(str, actor.rotation))
                lines.append(f"object-rotation {actor.id} {xyz}")
            scale = actor.properties.get("Scale")
            if scale and scale.kind in {"real", "vector"}:
                lines.append(f"object-scale-capability {actor.id}")
            if self.viewport_models and actor.position is not None:
                asset = self.viewport_models.resolve(actor)
                if asset is not None:
                    mesh, skins, styles = asset
                    fields = [*map(str, self._viewport_scale(actor)), object_token(mesh),
                              *map(object_token, skins), "|", *map(object_token, styles)]
                    lines.append(f"object-viewport-model {actor.id} " + " ".join(fields))
        lines.append("object-list-end")
        if self._fallback_templates is not None:
            lines.extend(self._placement_catalog())
        return lines

    def _viewport_scale(self, actor):
        scale = actor.properties.get("Scale")
        axes = (scale.value,) * 3 if scale and scale.kind == "real" else (
            scale.value if scale and scale.kind == "vector" else (1, 1, 1))
        multiplier = self.viewport_models.scale(actor) if self.viewport_models else 1.0
        return tuple(axis * multiplier for axis in axes)

    def _object_poses(self, ids):
        lines = ["object-poses"]
        for object_id in ids:
            actor = self.doc.object(object_id)
            if actor.position is not None:
                values = (*actor.position, *(actor.rotation or (0, 0, 0)), *self._viewport_scale(actor))
                lines.append(f"object-pose {object_id} " + " ".join(map(str, values)))
        return [*lines, "object-poses-end"]

    def _live_transform(self, actor, updated, key):
        kinds = {"Pos": "position", "Rotation": "rotation"}
        if key not in kinds or actor.position is None:
            return None
        if actor.class_name in {"Light", "DirLight", "LightGroup"}:
            return "object-status Lighting bakes on save"
        try:
            baked = self._baked_document.object(actor.id)
        except KeyError:
            return None
        if (actor.class_name, actor.name) != (baked.class_name, baked.name):
            return None
        old = " ".join(map(str, actor.position))
        new = " ".join(map(str, updated.properties[key].value))
        label = str(actor.name).encode("utf-8").hex() or "-"
        cls = actor.class_name.encode("utf-8").hex()
        return f"object-live {actor.id} {cls} {label} {old} {kinds[key]} {new}"

    @staticmethod
    def _placeable(actor):
        return all(actor.properties.get(key) and actor.properties[key].kind == kind
                   for key, kind in (("Name", "string"), ("Pos", "vector"),
                                     ("Rotation", "rotation")))

    @staticmethod
    def _preset_model(actor):
        return actor.model_reference

    def _external_template(self, name):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError("Invalid converted template map")
        path = edit_config.ROOT / "dedit_project/Worlds/fomr" / f"{name}.lta"
        guard_path(path)
        if path.resolve() != path:
            raise ValueError("Refusing redirected template map")
        source = path.read_bytes()
        # Converted maps write nodehierarchy and globalproplist after geometry.
        # The browser needs only those sections and never edits the converted map.
        start = source.find(b"\n(nodehierarchy ")
        if start == -1:
            raise ValueError("Missing converted world hierarchy")
        return LtaDocument(b"(world (polyhedronlist ())" + source[start:],
                           objects_only=True)

    def _placement_catalog(self):
        local = {}
        for actor in self.doc.objects():
            entries = local.setdefault(actor.class_name.casefold(), [])
            if self._placeable(actor):
                entries.append((None, actor))
        if self._fallback_templates is None:
            self._fallback_templates = {}
            worlds = edit_config.ROOT / "dedit_project/Worlds/fomr"
            for path in sorted(worlds.glob("*.lta"), key=lambda path: path.name.casefold()):
                try:
                    for actor in self._external_template(path.stem).objects():
                        if self._placeable(actor):
                            key = actor.class_name.casefold()
                            refs = self._fallback_templates.setdefault(key, [])
                            if not refs or (key == "proptype" and refs[0][0] == path.stem):
                                refs.append((path.stem, actor))
                except (OSError, ValueError, IndexError):
                    continue

        lines = ["placement-list"]
        self._placement_templates.clear()
        self._preview_models.clear()
        for key, entries in sorted((self._fallback_templates | local).items()):
            models = set()
            for source, actor in entries:
                model = self._preset_model(actor) if key == "proptype" else ""
                identity = model.replace("/", chr(92)).casefold()
                if self.viewport_models and key in {"proptype", "plant"}:
                    subtype = actor.properties.get("Type")
                    preset = self.viewport_models.presets.get(subtype.value) if subtype else None
                    if preset:
                        identity = subtype.value.casefold()
                        model = preset["models"][0]
                if identity in models:
                    continue
                models.add(identity)
                slot = self._placement_slots.setdefault((key, identity), len(self._placement_slots) + 1)
                self._placement_templates[slot] = source, actor.id
                lines.append(f"placement-row {slot} {object_token(actor.class_name)} "
                             f"{object_token(model)} {object_token(source or '')}")
        return lines + ["placement-list-end"]

    def _placement_point(self, ray):
        """Snapped surface point for a placement ray, or a status message string."""
        numbers = tuple(map(float, ray))
        if len(numbers) != 6 or not all(isfinite(value) and abs(value) <= 1e7 for value in numbers):
            raise ValueError("Expected a finite placement ray")
        origin, direction = numbers[:3], numbers[3:]
        length = sum(value * value for value in direction) ** 0.5
        if not length:
            raise ValueError("Expected a nonzero placement ray")
        direction = tuple(value / length for value in direction)
        triangles = [triangle for brush in self._visible_brushes() for triangle in brush.triangles]
        distance = self._nearest_surface(triangles, origin, direction)
        if distance is None:
            return "Aim the viewport at a placement surface"
        hit_x, y, hit_z = (start + distance * delta for start, delta in zip(origin, direction))
        x, z = self._snap(hit_x), self._snap(hit_z)
        floor = self._surface_near(triangles, x, y, z)
        if floor is not None:
            y = floor
        elif hypot(x - hit_x, z - hit_z) > 1e-6:
            return "No placement surface at the snapped point"
        return x, y, z

    @staticmethod
    def _nearest_surface(triangles, origin, direction=(0, -1, 0)):
        hits = (triangle_hit(origin, direction, triangle) for triangle in triangles)
        return min((hit for hit in hits if hit is not None), default=None)

    def _surface_near(self, triangles, x, y, z):
        # Resolve contact again near the original hit, at the final X/Z.
        distance = self._nearest_surface(triangles, (x, y + self.step, z))
        if distance is not None and distance <= 2 * self.step:
            return y + (self.step - distance)

    def _placement_template(self, slot):
        source, object_id = self._placement_templates[slot]
        template = self.doc if source is None else self._external_template(source)
        return template.object(object_id)

    def _preview_model(self, slot):
        """(asset, scale, rotation) for a Content Browser entry, or None without a model."""
        if slot not in self._preview_models:
            actor = self._placement_template(slot)
            asset = self.viewport_models.resolve(actor) if self.viewport_models else None
            self._preview_models[slot] = None if not asset or not asset[0] else (
                asset, self._viewport_scale(actor), actor.rotation or (0, 0, 0))
        return self._preview_models[slot]

    def _placement_bottom(self, actor, rotation):
        asset = self.viewport_models.resolve(actor) if self.viewport_models else None
        if not asset and not self._preset_model(actor):
            return None, None
        mesh = asset[0] if asset else ""
        bounds = self.viewport_models.bounds(mesh) if mesh else None
        if bounds is None:
            return None, mesh or self._preset_model(actor) or actor.class_name
        return model_bottom(bounds, rotation, self._viewport_scale(actor)), None

    def _placement_notice(self, model):
        if model is None or model in self._unknown_bounds:
            return []
        self._unknown_bounds.add(model)
        return ["status Model bounds unavailable; snapped by origin"]

    def _placement_model(self, slot):
        """Model, skins and styles for a Content Browser thumbnail (no edit)."""
        try:
            preview = self._preview_model(int(slot))
        except (KeyError, ValueError, TypeError, OSError):
            preview = None
        if preview is None:
            return [f"placement-model-none {slot}"]
        mesh, skins, styles = preview[0]
        fields = [object_token(mesh), *map(object_token, skins), "|", *map(object_token, styles)]
        return [f"placement-model {slot} " + " ".join(fields)]

    def _placement_preview(self, arguments):
        """Ghost model for a Content Browser entry at the placement point (no edit)."""
        try:
            slot, *ray = arguments.split()
            preview = self._preview_model(int(slot))
            point = self._placement_point(ray) if preview else None
            if preview is None or isinstance(point, str):
                return ["placement-ghost-none"]
            (mesh, skins, styles), scale, rotation = preview
            bounds = self.viewport_models.bounds(mesh)
            bottom = model_bottom(bounds, rotation, scale) if bounds is not None else 0
            point = (point[0], point[1] - bottom, point[2])
            fields = [*map(str, (*point, *rotation, *scale)), object_token(mesh),
                      *map(object_token, skins), "|", *map(object_token, styles)]
            return [f"placement-ghost {slot} " + " ".join(fields)]
        except (KeyError, ValueError, TypeError, OSError, OverflowError):
            return ["placement-ghost-none"]

    def _place_from_ray(self, arguments):
        try:
            slot, *ray = arguments.split()
            template_ref = self._placement_templates[int(slot)]
            point = self._placement_point(ray)
            if isinstance(point, str):
                return [f"status {point}"]
            actor = self._placement_template(int(slot))
            bottom, unknown = self._placement_bottom(actor, actor.rotation)
            point = (point[0], point[1] - (bottom or 0), point[2])
            new_id = self.place_object(template_ref, point, actor.rotation)
            return [*self._select(None), *self._placement_replies(new_id, slot),
                    *self._placement_notice(unknown)]
        except (KeyError, ValueError, TypeError, OSError, OverflowError) as error:
            return [f"status Cannot place object: {error}"]

    def _placement_replies(self, node, slot):
        actor = self.doc.object(node)
        lighting = actor.class_name in {"Light", "DirLight", "ObjectLight", "LightGroup"}
        message = "Lighting bakes on save" if lighting else "Object appears on save"
        return [*self._object_list(), f"object-placed {node} {slot}",
                f"object-status {message}", *self._live_placement(actor)]

    def _live_placement(self, actor):
        if actor.class_name != "GameStartPoint":
            return []
        if self._baked_document is not None:
            try:
                self._baked_document.object(actor.id)
                return []
            except KeyError:
                pass
        coordinates = (*actor.position, *actor.rotation)
        return [decimal_line(f"placement-spawn {actor.id} {object_token(actor.name)}", coordinates)]

    def place_object(self, template_ref, position, rotation):
        """Place a source object and return its new node ID."""
        vectors = tuple(tuple(vector) for vector in (position, rotation))
        if any(len(vector) != 3 or not all(isfinite(value) for value in vector)
               for vector in vectors):
            raise ValueError("Expected finite position and rotation vectors")
        template_map, object_id = template_ref
        before = self.doc.to_bytes()
        if before != self._verified_object_source:
            issues = object_property_problems(
                _SourceBytes(self._verified_object_source), _SourceBytes(before))
            if issues:
                raise ValueError(issues[0])
        template = self.doc if template_map is None else self._external_template(template_map)
        after, new_id = self.doc.place_object(template, object_id, *vectors, self._next_node_id)
        original = object_properties(_SourceBytes(template.to_bytes()))[object_id]
        issues = object_property_problems(
            _SourceBytes(before), _SourceBytes(after),
            added=(new_id,), templates={new_id: original},
            allowed={new_id: {"Name", "Pos", "Rotation"}})
        if issues:
            raise ValueError(issues[0])
        self._replace_document(after)
        self._verified_object_source = after
        self._next_node_id = new_id + 1
        self._undo.append(("objects", *(b64encode(zlib.compress(data, level=1)).decode("ascii")
                                       for data in (before, after)), None, new_id))
        self._redo.clear()
        return new_id

    def _actor_property(self, edited, actor, command, arguments):
        if command == "object-set":
            key, value = json.loads(arguments)
            if not isinstance(key, str):
                raise ValueError("Expected a property name")
        elif command in {"object-move", "object-rotate"}:
            vector = tuple(map(float, arguments.split()))
            if len(vector) != 3 or not all(isfinite(v) for v in vector):
                raise ValueError("Expected three finite coordinates")
            if command == "object-move":
                key = "Pos"
                value = tuple(a + self._snap(b) for a, b in zip(actor.position, vector))
            else:
                key = "Rotation"
                value = tuple(a + radians(b) for a, b in zip(actor.rotation, vector))
        elif command == "object-snap-floor" and not arguments:
            x, y, z = actor.position
            distances = (triangle_hit(actor.position, (0, -1, 0), triangle)
                         for brush in edited.brushes() for triangle in brush.triangles)
            distance = min((d for d in distances if d is not None), default=None)
            if distance is None:
                raise ValueError("No floor below object")
            key, value = "Pos", (x, y - distance, z)
        elif command == "object-scale":
            axis, factor_text = arguments.split()
            factor = float(factor_text)
            prop = actor.properties.get("Scale")
            if not prop or prop.kind not in {"vector", "real"}:
                raise ValueError("This object has no editable scale")
            if not isfinite(factor) or factor <= 0:
                raise ValueError("Invalid scale factor")
            key = "Scale"
            value = (tuple(v * factor if axis in ("uniform", name) else v
                           for name, v in zip(("X", "Y", "Z"), prop.value))
                     if prop.kind == "vector" else prop.value * factor)
        else:
            raise ValueError("Invalid object edit")
        if key == "Pos" and (not isinstance(value, (list, tuple)) or len(value) != 3 or
                             any(not isfinite(v) or abs(v) > 1e7 for v in value)):
            raise ValueError("Object position exceeds world bounds")
        if key.casefold() in {"filename", "model", "modelfilename", "modelfile", "skin", "texture"} and value:
            path = PureWindowsPath(value)
            if path.anchor or ".." in path.parts or not path.parts:
                raise ValueError("Invalid asset path")
            project = edit_config.ROOT / "dedit_project"
            project_path(edit_config.ROOT, project.joinpath(*path.parts))
        return key, value

    def _edit_object(self, command, payload, *, refresh=True):
        try:
            id_text, _, arguments = payload.partition(" ")
            if not re.fullmatch(r"[0-9]{1,10}", id_text):
                raise ValueError("Invalid object ID")
            object_id = int(id_text)
            before = self.doc.to_bytes()
            if before != self._verified_object_source:
                issues = object_property_problems(
                    _SourceBytes(self._verified_object_source), _SourceBytes(before))
                if issues:
                    return [f"status {issue}" for issue in issues]
            edited = LtaDocument(before, texture_root=self.doc._texture_root)
            actor = edited.object(object_id)
            allowed = {}
            added = removed = ()
            if command == "object-delete" and not arguments:
                after = edited.delete_object(object_id)
                removed = (object_id,)
            elif command == "object-duplicate" and not arguments:
                after, new_id = edited.duplicate_object(object_id, self._next_node_id)
                added = (new_id,)
            else:
                key, value = self._actor_property(edited, actor, command, arguments)
                edited.set_object_property(object_id, key, value)
                allowed = {object_id: {key}}
                after = edited.to_bytes()
            if after == before:
                return ["status Object unchanged"]
            issues = object_property_problems(_SourceBytes(before), _SourceBytes(after),
                                              allowed=allowed, added=added, removed=removed)
            if issues:
                return [f"status {issue}" for issue in issues]
            self._replace_document(after)
            self._verified_object_source = after
            if added:
                self._next_node_id = new_id + 1
            self._undo.append(("objects", *(b64encode(zlib.compress(data, level=1)).decode("ascii")
                                          for data in (before, after)),
                               (object_id, key) if allowed else None,
                               *((object_id,) if removed and actor.class_name == "GameStartPoint" else ())))
            self._redo.clear()
            replies = self._object_list() if refresh else []
            live = self._live_transform(actor, self.doc.object(object_id), key) if allowed else None
            if removed and actor.class_name == "GameStartPoint":
                replies.insert(0, f"placement-remove {object_id}")
            if added:
                return [f"object-copy {object_id} {new_id}", "object-status Object edit applies on save", *replies]
            return [live or "object-status Object edit applies on save", *replies]
        except (OSError, KeyError, ValueError, TypeError, OverflowError) as error:
            return [f"status {error}"]

    def _edit_actor_selection(self, values, *, include_brushes=True):
        try:
            ids, action, *arguments = values
            ids = tuple(dict.fromkeys(int(value) for value in ids.split(",")))
            object_command = {"translate": "object-move", "rotate": "object-rotate",
                              "scale": "object-scale", "delete": "object-delete",
                              "duplicate": "object-duplicate", "snap-floor": "object-snap-floor"}[action]
            snap_surface = bool(arguments and arguments[-1] == "surface-snap")
            if snap_surface:
                arguments.pop()
            if action == "duplicate" and arguments:
                # Validate the displacement before editing either brushes or actors.
                if len(arguments) != 3:
                    raise ValueError("Invalid duplicate displacement")
                displacement = [float(value) for value in arguments]
                if not all(isfinite(value) and abs(value) <= 1e9 for value in displacement):
                    raise ValueError("Invalid duplicate displacement")
            if action == "rotate":
                axis, degrees = arguments
                angle = float(degrees)
                if not isfinite(angle) or abs(angle) > 1e9:
                    raise ValueError("Invalid rotation")
                degrees = str(self._snap_to(angle, self.rotation_snap))
                object_arguments = [degrees if item == axis else "0" for item in ("X", "Y", "Z")]
            else:
                object_arguments = arguments
            if action == "scale":
                axis, brush_size, factor = arguments
                arguments = [axis, brush_size]
                object_arguments = [axis, factor]
        except (ValueError, KeyError):
            return ["status invalid actor selection edit"]
        before = self.doc.to_bytes()
        if before != self._verified_object_source:
            issues = object_property_problems(_SourceBytes(self._verified_object_source), _SourceBytes(before))
            if issues:
                return [f"status {issue}" for issue in issues]

        self._remember_document(self.doc)  # The working copy replaces its own document, not this one.
        working = copy(self)
        # Brush edits need a fully separate document; object-only edits just need
        # their own property state, which avoids reparsing the whole map.
        objects_only = not include_brushes or (self.selected is None and not self.group)
        working.doc = (self.doc.object_edit_copy() if objects_only
                       else LtaDocument(before, texture_root=self.doc._texture_root))
        if working._saved_source is None:
            working._saved_source = self.doc._source
        working._undo = []
        working._redo = []
        working._transformed = self._transformed.copy()
        replies = []
        if include_brushes and working.selected is not None:
            brush_reply = working.handle(" ".join((action, *arguments)))
            if isinstance(brush_reply, BrushEditFailure):
                names = ", ".join(self.doc.brush(node).name for node in self.group or (self.selected,))
                return [f"status {names}: {brush_reply.message}"]
            replies.extend(brush_reply)
        brush_source = working.doc.to_bytes()
        solids = [brush.triangles for brush in working._visible_brushes()] if snap_surface else []
        missed = 0

        def surface_position(position):
            # Each brush's top along a vertical line, up to SURFACE_REACH above the origin, so a
            # prop dragged uphill (origin now inside the hill) lands on the hill, not below it.
            # The top nearest the dragged height wins; on a tie, the lower one.
            nonlocal missed
            if not snap_surface:
                return position
            x, y, z = position
            start = (x, y + SURFACE_REACH, z)
            tops = []
            for triangles in solids:
                distance = self._nearest_surface(triangles, start)
                if distance is not None:
                    tops.append(start[1] - distance)
            if not tops:
                missed += 1
                return position
            return x, min(tops, key=lambda height: (abs(height - y), height > y)), z

        allowed = {}
        copies = []
        removed = []
        member = ""
        installed = None
        try:
            for actor_id in ids:
                member = f"object {actor_id}"
                actor = working.doc.object(actor_id)
                if actor.name:
                    member += f" ({actor.name})"
                if action == "delete":
                    removed.append(actor)
                elif action == "duplicate":
                    copies.append(actor)
                else:
                    key, value = self._actor_property(working.doc, actor, object_command,
                                                      " ".join(object_arguments))
                    working.doc.set_object_property(actor_id, key, surface_position(value) if snap_surface else value)
                    allowed[actor_id] = {key}
            if copies or removed:
                member = ""
                after, added = working.doc.edit_objects(ids, working._next_node_id,
                                                        duplicate=bool(copies))
                # Structural changes need one parse; the drag offset then rides on it.
                installed = LtaDocument(after, texture_root=self.doc._texture_root)
                installed.inherit_validation_cache(working.doc)
                if added and arguments:
                    for new_id in added:
                        actor = installed.object(new_id)
                        key, value = self._actor_property(installed, actor, "object-move", " ".join(arguments))
                        installed.set_object_property(new_id, key, surface_position(value))
                    after = installed.to_bytes()
            else:
                after, added = working.doc.to_bytes(), ()
                if objects_only:
                    installed = working.doc
        except (ValueError, KeyError, TypeError, OverflowError) as error:
            prefix = f"{member}: " if member else ""
            return [f"status {prefix}{error}"]
        issues = object_property_problems(_SourceBytes(before), _SourceBytes(after), allowed=allowed,
                                          added=added, removed=[actor.id for actor in removed])
        if issues:
            return [f"status {issue}" for issue in issues]

        live_keys = ()
        if after != brush_source:
            live_keys = tuple((actor_id, next(iter(keys))) for actor_id, keys in allowed.items())
            placements = tuple(actor.id for actor in removed if actor.class_name == "GameStartPoint")
            working._replace_document(after, installed)
            working._undo.append(("actor-batch", *(b64encode(zlib.compress(data, level=1)).decode("ascii")
                                                   for data in (brush_source, after)), live_keys, placements))
            for actor_id, key in live_keys:
                live = working._live_transform(self.doc.object(actor_id), working.doc.object(actor_id), key)
                replies.append(live or "object-status Object edit applies on save")
            replies.extend(f"placement-remove {actor_id}" for actor_id in placements)
            replies.extend(f"object-copy {actor.id} {new_id}" for actor, new_id in zip(copies, added))
            if added:
                working._next_node_id = added[-1] + 1
        if missed:
            replies.append(f"status No surface below {missed} moved object(s)")
        if not working._undo:
            # The viewer keeps the move tool locked until a reply arrives.
            return replies or ["status Nothing moved (Surface Snapping kept it in place)" if snap_surface
                               else "status Nothing changed"]
        working._verified_object_source = after
        entries = working._undo
        working._undo = [*self._undo, entries[0] if len(entries) == 1 else ("combined", entries)]
        if live_keys:
            replies.extend(working._object_poses(actor_id for actor_id, _ in live_keys))
        elif copies or removed:
            replies.extend(working._object_list())
        self.__dict__.update(working.__dict__)
        return replies
