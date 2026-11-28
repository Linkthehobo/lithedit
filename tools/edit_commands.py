from math import isfinite
import re

import edit_config
import edit_save
from edit_brushes import GRID_STEPS, pick
from edit_protocol import PROTOCOL_LINE_LIMIT, decimal_line, parse_editor_command
from surface_classify import classify, load_tags


class EditorCommands:
    surfaces_on = False
    _surface_cache = None
    _surface_sent = None

    def surface_report(self, *, reload_tags=False):
        doc = self.doc
        base = self.base or self.target
        # Object edits reuse parsed polyhedra. In-place brush edits use overrides.
        version = (
            tuple((node, name, id(geometry), doc._properties[node].get("Type"))
                  for node, (name, geometry) in doc._brushes.items()),
            tuple(doc._offsets.items()),
            tuple((node, tuple(sorted(values.items()))) for node, values in doc._overrides.items()),
            tuple((node, tuple(sorted(values.items()))) for node, values in doc._texture_overrides.items()),
        )
        cached = self._surface_cache
        if reload_tags or cached is None or cached[0] != base:
            tags, state = load_tags(base)
        else:
            tags, state = cached[2:4]
        if cached is None or cached[:4] != (base, version, tags, state):
            self._surface_cache = (base, version, tags, state, classify(doc, tags, state), doc)
        return self._surface_cache[4]

    # Surface replies end in surfaces-done <blockers> <never-drawn> <state>.
    # "too-large" discards all chunks, and "off" acknowledges a cleared overlay.
    def _surface_lines(self, report=None):
        report = self.surface_report() if report is None else report
        self._surface_sent = report
        hidden = self.hidden_ids()
        lines = ["surfaces-clear"]
        for kind in ("blocker", "never-drawn"):
            prefix = f"surfaces {kind}"
            parts = []
            size = 0
            for face in report.faces:
                if face.kind != kind or face.brush_id in hidden:
                    continue
                part = decimal_line(str(len(face.points)), (value for point in face.points for value in point))
                part_size = len(part) + 1
                header_size = len(prefix) + 2 + len(str(len(parts) + 1))
                if size + part_size + header_size >= PROTOCOL_LINE_LIMIT:
                    if parts:
                        lines.append(f"{prefix} {len(parts)} " + " ".join(parts))
                        parts, size = [], 0
                    if part_size + len(prefix) + 3 >= PROTOCOL_LINE_LIMIT:
                        return ["surfaces-clear", "surfaces-done 0 0 too-large"]
                parts.append(part)
                size += part_size
            if parts:
                lines.append(f"{prefix} {len(parts)} " + " ".join(parts))
        blockers = sum(face.kind == 'blocker' and face.brush_id not in hidden for face in report.faces)
        orange = sum(face.kind == 'never-drawn' and face.brush_id not in hidden for face in report.faces)
        return [*lines, f"surfaces-done {blockers} {orange} {report.tags}"]

    def handle(self, line: str) -> list[str]:
        try:
            command, payload = parse_editor_command(line)
        except ValueError as error:
            return [f"status {error}"]
        return self._handle(command, payload, line)

    def _select_same_class(self, kind, node):
        if kind == "brush":
            if not self.doc.has_brush(node):
                return ["status unknown brush"]
            brush_type = self.doc._properties[node].get("Type")
            selection = [brush for brush, props in self.doc._properties.items()
                         if props.get("Type") == brush_type]
            return ["selection-objects", *self._select_many(selection)]
        try:
            source = self.doc.object(node)
        except KeyError:
            return ["status unknown object"]

        def model(actor):
            preset = actor.properties.get("Type")
            reference = self._model_reference(actor) or (preset.value if preset and preset.kind == "string" else "")
            return reference.replace("/", "\\").casefold()

        reference = model(source) if source.class_name == "PropType" else None
        ids = [str(actor.id) for actor in self.doc.objects()
               if actor.class_name == source.class_name
               and (reference is None or model(actor) == reference)]
        return [*self._select(None), "selection-objects " + " ".join(ids)]

    def _handle(self, command, payload, line):
        if command == "surfaces":
            self.surfaces_on = payload == "on"
            return (self._surface_lines(self.surface_report(reload_tags=True))
                    if self.surfaces_on else ["surfaces-clear", "surfaces-done 0 0 off"])
        if not self.surfaces_on:
            return self._handle_command(command, payload, line)
        previous = (self.doc, len(self._undo), len(self._redo))
        replies = self._handle_command(command, payload, line)
        if previous != (self.doc, len(self._undo), len(self._redo)):
            updated = self.surface_report()
            if updated is not self._surface_sent:
                replies.extend(self._surface_lines(updated))
        return replies

    def _handle_command(self, command, payload, line):
        if command == "clipboard-copy":
            return self._copy_clipboard(payload)
        if command in {"paste-at", "paste-ray"}:
            position = tuple(map(float, payload.split()))
            if command == "paste-ray":
                hit = pick(self.doc, position[:3], position[3:], point=True, hidden=self.hidden_ids())
                if hit is None:
                    return ["status Aim the viewport at a placement surface"]
                _, position = hit
            return self._paste_clipboard(position, surface_snap=command == "paste-ray")
        if command == "set-hidden":
            action, *ids = payload.split()
            return self._set_hidden(action, set(map(int, ids)))
        if command in {"undo-to", "redo-to"}:
            return self._history_to(command.removesuffix("-to"), int(payload))
        if command == "object-pick":
            node, *point = payload.split()
            if self._command_author == "user" and int(node) not in self.hidden_ids():
                self.last_pick = {"node_id": int(node), "point": list(map(float, point))}
            return []
        if command == "list-validation":
            return self._validation_lines()
        if command == "focus-finding" and re.fullmatch(r"[0-9]{1,10}\s*", payload):
            return self._focus_finding(int(payload))
        if command == "focus-position":
            try:
                position = tuple(map(float, payload.split()))
            except ValueError:
                return []
            if len(position) == 3 and all(map(isfinite, position)):
                return [*self._select(None), decimal_line("focus", (*position, 32))]
            return []
        if command == "viewport-season":
            if self.viewport_models:
                self.viewport_models.season = payload
                self._preview_models.clear()
                return [f"viewport-season {payload}", *self._object_list()]
            return [f"viewport-season {payload}"]
        if command == "list-placement":
            return self._placement_catalog()
        if command == "object-place":
            return self._place_from_ray(payload)
        if command == "object-place-at":
            slot, x, y, z, rx, ry, rz, mode = payload.split()
            try:
                point = tuple(map(float, (x, y, z)))
                rotation = tuple(map(float, (rx, ry, rz)))
                unknown = None
                if mode == "surface-snap":
                    point = self._placement_point((point[0], point[1] + 4096, point[2], 0, -1, 0))
                    if isinstance(point, str):
                        return [f"status {point}"]
                    bottom, unknown = self._placement_bottom(self._placement_template(int(slot)), rotation)
                    point = (point[0], point[1] - (bottom or 0), point[2])
                node = self.place_object(self._placement_templates[int(slot)], point, rotation)
                return [*self._placement_replies(node, slot), *self._placement_notice(unknown)]
            except (KeyError, ValueError, TypeError, OSError, OverflowError) as error:
                return [f"status Cannot place object: {error}"]
        if command == "placement-preview":
            return self._placement_preview(payload)
        if command == "placement-model":
            return self._placement_model(payload)
        if command in {"object-set", "object-move", "object-rotate", "object-snap-floor",
                       "object-duplicate", "object-delete"}:
            replies = self._edit_object(command, payload)
            if command == "object-set" and replies[0].startswith("status ") and replies[0] != "status Object unchanged":
                replies.append("object-field-error " + replies[0][7:])
            return replies
        values = payload.split()
        if command in {"bookmark-set", "bookmark-jump"}:
            return self._bookmark(command, values)
        if command == "select-same-class":
            kind, node = values
            return self._select_same_class(kind, int(node))
        if command == "brush-rename":
            node, _, name = payload.partition(" ")
            return self._rename_brush(int(node), name)
        if command == "rotation-snap" and values in (["5"], ["10"], ["15"], ["45"], ["90"]):
            self.rotation_snap = int(values[0])
            return [f"rotation-snap {self.rotation_snap}"]
        if command == "scale-snap" and values in (["0"], ["5"], ["10"], ["25"], ["50"], ["100"]):
            self.scale_snap = int(values[0])
            return [f"scale-snap {self.scale_snap}"]
        if command == "object-details" and len(values) == 1:
            try:
                return self._object_details(int(values[0]))
            except KeyError:
                return ["object-details-end"]
        if command == "object-selection-edit":
            return self._edit_actor_selection(values, include_brushes=self._command_author != "agent")
        if command == "toggle-brush" and len(values) == 1:
            return self._toggle_brush(int(values[0]))
        if command == "select-group":
            if not all(re.fullmatch(r"[0-9]{1,10}", value) for value in values):
                return ["status invalid brush selection"]
            ids = tuple(dict.fromkeys(map(int, values)))
            if not all(self.doc.has_brush(brush) for brush in ids):
                return ["status unknown brush"]
            return self._select_many(ids)
        if self.group and command in {"translate", "set-centre", "duplicate", "delete", "move",
                                      "rotate", "scale", "set-texture", "snap-floor"}:
            if command == "set-texture":
                values = line.split(maxsplit=2)[1:]
            return self._group_edit(command, values)
        if command in {"add-shape", "add-shape-at"}:
            exact = command.endswith("-at")
            count = 6 if exact else 9
            shape, parameter, direction, *args = payload.split(maxsplit=count + 3)
            return self._add_box(args[:count], args[count] if len(args) > count else "",
                                 exact=exact, shape=shape, parameter=parameter, direction=direction)
        if command == "add-box-at":
            *bounds, texture = payload.split(maxsplit=6)
            return self._add_box(bounds, texture, exact=True)
        if line.startswith("add-box "):
            parts = line.split(maxsplit=10)
            if len(parts) in (10, 11):
                return self._add_box(parts[1:10], parts[10] if len(parts) == 11 else "")
            return ["status invalid box placement"]
        if command in {"replace-texture", "count-replace-texture"}:
            return self._replace_texture(payload, preview=command == "count-replace-texture")
        if command in {"texture-align", "set-texture-at"}:
            selector, arguments = payload.split(maxsplit=1)
            if selector in {"brush", "face"}:
                if self.selected is None or (selector == "face" and self.selected_face is None):
                    return ["status select a brush or face first"]
                targets = self.selected_faces if selector == "face" else ((self.selected, None),)
            else:
                targets = [(int(brush), None if face == "*" else int(face))
                           for brush, face in (pair.split("/") for pair in selector.split(","))]
            return self._edit_texture(targets, arguments, align=command == "texture-align")
        if line.startswith("set-texture "):
            match line.split(maxsplit=2):
                case ["set-texture", ("face" | "brush") as mode, payload]:
                    return self._set_texture(mode, payload)
        match line.split():
            case [("ray" | "face-ray" | "toggle-face-ray" | "toggle-ray" | "context-ray") as command, *values] if len(values) == 6:
                try:
                    coordinates = tuple(map(float, values))
                except ValueError:
                    return ["status invalid picking ray"]
                if not all(map(isfinite, coordinates)):
                    return ["status invalid picking ray"]
                picked = pick(self.doc, coordinates[:3], coordinates[3:],
                              face=command in {"face-ray", "toggle-face-ray"}, point=True, hidden=self.hidden_ids())
                hit, point = picked if picked is not None else (None, None)
                if self._command_author == "user":
                    node = hit[0] if isinstance(hit, tuple) else hit
                    self.last_pick = {"node_id": node, "point": point} if node is not None else None
                if command == "context-ray":
                    selected = self.group or (self.selected,)
                    ready = "context-ready" if hit is None else f"context-ready {hit}"
                    if hit is None or hit in selected:
                        return [ready]
                    return ["context-clear-actors", *self._select(hit), ready]
                if command == "toggle-face-ray":
                    return self._toggle_face(hit) if hit is not None else []
                if command == "toggle-ray":
                    return self._toggle_brush(hit) if hit is not None else []
                return self._select(*hit) if isinstance(hit, tuple) else self._select(hit)
            case ["clear-face"]:
                return self._select(self.selected)
            case ["list-textures"]:
                return self._texture_list()
            case ["list-objects"]:
                return self._object_list()
            case ["list-brushes"]:
                return self._brush_list()
            case [("select-brush" | "focus-brush") as command, brush_id] if re.fullmatch(r"[0-9]{1,10}", brush_id):
                brush_id = int(brush_id)
                if not self.doc.has_brush(brush_id):
                    return ["status unknown brush"]
                replies = self._select(brush_id)
                if command == "focus-brush":
                    replies.extend(self._focus())
                return replies
            case ["select-clear"]:
                return self._select(None)
            case ["duplicate"]:
                return self._structural_edit((self.step, 0, 0))
            case ["duplicate", x, y, z]:
                return self._structural_edit((x, y, z))
            case ["delete"]:
                return self._structural_edit(None)
            case ["snap-floor"]:
                return self._snap_floor()
            case ["move", ("+1" | "-1") as direction]:
                if self.selected is None:
                    return ["status nothing selected"]
                return self._translate((0, self.step * int(direction), 0))
            case ["step", ("+" | "-") as direction]:
                return self._cycle_step(direction)
            case ["step", value]:
                if value not in {str(step) for step in GRID_STEPS}:
                    return ["status invalid grid step"]
                self.step = int(value)
                return [f"step {self.step}"]
            case ["preview"]:
                return self._preview()
            case ["details"]:
                return self._details()
            case ["translate", x, y, z]:
                return self._translate_vector((x, y, z))
            case [("rotate" | "scale") as command, axis, value]:
                return self._transform(command, axis, value)
            case ["set-centre", x, y, z]:
                return self._set_centre((x, y, z))
            case ["focus"]:
                return self._focus()
            case [("undo" | "redo") as command]:
                return self._history(command)
            case ["save"]:
                if self.target is None or self.base is None:
                    return ["status save not available"]
                if self.base.parent != edit_config.ROOT / "dedit_project/Worlds/fomr":
                    return ["status Save requires a converted FoM:R base"]
                options = {"rollback_on_failure": True} if getattr(self, "_command_author", "user") == "agent" else {}
                return self.save(
                    self.target, self.base,
                    lambda staged: edit_save.compile_with_lithedit(
                        self.target.stem, base_name=self.base.stem, editor_lock=True, staged_source=staged,
                    ),
                    **options,
                )
            case ["camera", *values] if len(values) == 5:
                try:
                    pose = tuple(map(float, values))
                except ValueError:
                    return ["status invalid camera pose"]
                if not all(map(isfinite, pose)):
                    return ["status invalid camera pose"]
                self.camera = pose
                return []
            case ["bye"] | []:
                return []
            case _:
                return ["status unknown editor command"]
