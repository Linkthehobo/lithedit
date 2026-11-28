"""Typed live and headless operations on the shared editing session."""
from dataclasses import asdict
from datetime import datetime, timezone
from functools import wraps
import json
from math import isfinite
from typing import Literal, TypedDict

import edit_config
from edit_protocol import MAX_SELECTED_FACES, TEXTURE_ALIGN_ACTIONS, parse_editor_command
from editor_validation import surface_finding
from guard import project_path
from edit_visibility import valid_node_id

CAP = 32768
PAGE = 200
TOOL_NAMES = tuple("""map_status find_objects find_brushes find_surfaces object_details brush_details list_placeables
    find_textures set_texture align_texture replace_texture place_model move rotate duplicate delete add_box rename set_property undo redo validate
    save view finish_job user_focus request_status set_hidden copy paste""".split())


def _error(message):
    return {"ok": False, "error": str(message)[:2048]}


def _tool(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        try:
            result = method(self, *args, **kwargs)
            limit = CAP * 8 if method.__name__ == "user_focus" else CAP
            if len(json.dumps(result, allow_nan=False)) > limit:
                result = _error("Result exceeds the reply size limit")
        except (ValueError, TypeError, KeyError, OSError, OverflowError, IndexError) as error:
            result = _error(error)
        self._log({"tool": method.__name__, "args": {"positional": args, "named": kwargs},
                   "ok": result["ok"], "error": result.get("error"),
                   "undo_depth": len(self.session._undo),
                   "undo_author": self.session.last_undo_author()}, result)
        return result
    return call


def _numbers(values, length, bound=1e7):
    if not isinstance(values, (list, tuple)) or len(values) != length or any(
        type(value) not in (int, float) or abs(value) > bound or not isfinite(value)
        for value in values
    ):
        raise ValueError(f"Expected {length} finite numbers within {bound:g}")
    return tuple(values)


def _volume(box):
    if box is None:
        return None
    lower, upper = box
    lower, upper = _numbers(lower, 3), _numbers(upper, 3)
    if any(a > b for a, b in zip(lower, upper)):
        raise ValueError("Box minimum exceeds maximum")
    return tuple(zip(lower, upper))


def _intersects(bounds, region):
    return region is None or bool(bounds) and all(
        a <= hi and b >= lo for (a, b), (lo, hi) in zip(bounds, region))


def _matches(query, value):
    if query is not None and not isinstance(query, str):
        raise ValueError("Expected a text filter")
    return query is None or query.casefold() in str(value).casefold()


def _page(rows, offset, limit, *, cap=CAP):
    if type(offset) is not int or offset < 0 or type(limit) is not int or limit < 1:
        raise ValueError("Expected nonnegative offset and positive limit")
    result = {"ok": True, "items": [], "total": len(rows), "next_offset": None}
    for row in rows[offset:offset + min(PAGE, limit)]:
        result["items"].append(row)
        if len(json.dumps(dict(result, next_offset=len(rows)))) > cap:
            result["items"].pop()
            break
    end = offset + len(result["items"])
    if end < len(rows):
        if end == offset:
            return _error("A row exceeds the reply size limit")
        result["next_offset"] = end
    return result


class FaceSelection(TypedDict):
    brush_id: int
    face: int


def _texture_selector(brush_id, face, faces):
    if faces is not None:
        if brush_id is not None or face is not None:
            raise ValueError("Use either faces or brush_id/face")
        if not isinstance(faces, list) or not 1 <= len(faces) <= MAX_SELECTED_FACES:
            raise ValueError(f"Expected 1 to {MAX_SELECTED_FACES} faces")
        selectors = []
        for item in faces:
            if not isinstance(item, dict) or set(item) != {"brush_id", "face"} or item["face"] is None:
                raise ValueError("Expected brush_id and face for each selection")
            selectors.append(_texture_selector(item["brush_id"], item["face"], None))
        return ",".join(selectors)
    ids = (brush_id,) if face is None else (brush_id, face)
    if any(type(value) is not int or not 0 <= value <= 0xffffffff for value in ids):
        raise ValueError("Expected a valid brush id and optional face index")
    return f"{brush_id}/{'*' if face is None else face}"


class AgentTools:
    def __init__(self, session, log_path, *, dispatch=None, capture=None, viewer_focus=None):
        self.session = session
        self.log_path = log_path
        self.dispatch = dispatch
        self.capture = capture
        self.viewer_focus = viewer_focus
        self._findings = None
        self._first_view = None
        self._last_view = None

    def _log(self, event, result):
        if self.log_path is None:
            return
        try:
            event = dict(time=datetime.now(timezone.utc).isoformat(), **event)
            event = json.loads(json.dumps(event, default=str), parse_constant=str)
            if "args" in event:
                args = json.dumps(event["args"])
                if len(args) > 4096:  # JSON uses ASCII escapes.
                    # Keep a bounded preview even when it contains quotes or escapes.
                    event["args"] = {"truncated": True, "preview": args[:600]}
            if "summary" in event and len(json.dumps(event["summary"])) > 4096:
                event["summary"] = event["summary"][:320] + " [truncated]"
            line = (json.dumps(event, allow_nan=False) + "\n").encode("utf-8")
            try:
                size = self.log_path.stat().st_size
            except FileNotFoundError:
                size = 0
            if size and size + len(line) > 10_000_000:
                self.log_path.replace(self.log_path.with_suffix(".jsonl.1"))
            with self.log_path.open("ab") as file:
                file.write(line)
        except Exception:
            warnings = result.setdefault("warnings", [])
            warning = "Could not write agent job log"
            if warning not in warnings:
                warnings.append(warning)

    def _command(self, line):
        command, payload = parse_editor_command(line)
        if self.dispatch is None:
            replies = self.session.handle_as("agent", line)
        else:
            replies = self.dispatch(command, payload, line)
        result = {"ok": True}
        for reply in replies:
            if reply.startswith("status No surface below ") and reply.endswith(" moved object(s)"):
                result.setdefault("warnings", []).append(reply.removeprefix("status "))
            elif reply == "status Model bounds unavailable; snapped by origin":
                result.setdefault("warnings", []).append(reply.removeprefix("status "))
            elif reply.startswith("status ") and reply not in {
                "status saved", "status Object unchanged", "status texture already assigned",
                "status texture alignment unchanged",
            }:
                return _error(reply.removeprefix("status "))
            if reply.startswith("replace-count "):
                result["face_count"] = int(reply.split()[1])
            if reply.startswith("object-placed "):
                result["id"] = int(reply.split()[1])
        return result

    def _actor(self, node):
        if type(node) is not int or not 0 <= node <= 0xffffffff:
            raise ValueError("Expected a valid node id")
        return self.session.doc.object(node)

    def _resolved_model(self, actor):
        viewport = self.session.viewport_models
        asset = viewport.resolve(actor) if viewport else None
        if asset and asset[0]:
            return asset[0].removeprefix("viewport\\")
        return self.session._model_reference(actor)

    def _selection(self, ids, action):
        if type(ids) is int:
            ids = [ids]
        if not isinstance(ids, (list, tuple)) or not ids:
            raise ValueError("Expected at least one object id")
        for node in ids:
            self._actor(node)
        return self._command(f"object-selection-edit {','.join(map(str, ids))} {action}")

    def _catalog(self):
        def decode(token):
            return "" if token == "-" else bytes.fromhex(token).decode("utf-8")

        for line in self.session._placement_catalog()[1:-1]:
            _, item, cls, model, source = line.split()
            yield {"item": item, "map_text": {"class_name": decode(cls),
                                               "model": decode(model), "source": decode(source)}}

    @_tool
    def user_focus(self) -> dict:
        """Read the user's current selection, last viewport hit, camera and saved bookmarks."""
        session = self.session
        camera, objects = self.viewer_focus() if self.viewer_focus else (None, [])
        brushes = tuple(dict.fromkeys(brush for brush, _ in session.selected_faces))
        brushes = brushes or session.group or (() if session.selected is None else (session.selected,))
        return {"ok": True, "selection": {"brush_ids": list(brushes), "object_ids": objects,
                                          "face": session.selected_face,
                                          "faces": [{"brush_id": brush, "face": face}
                                                    for brush, face in session.selected_faces]},
                "last_pick": session.last_pick, "camera": camera, "bookmarks": session.bookmarks,
                "hidden": sorted(session.hidden_ids())}

    @_tool
    def copy(self, brush_ids: list[int], object_ids: list[int]) -> dict:
        """Copy brush_ids and object_ids into the editor clipboard. Either list can be empty."""
        fields = []
        for ids in (brush_ids, object_ids):
            if not isinstance(ids, list) or not all(map(valid_node_id, ids)):
                return _error("Expected clipboard node IDs")
            fields.append(",".join(map(str, ids)) or "-")
        return self._command("clipboard-copy " + " ".join(fields))

    @_tool
    def paste(self, position: list[float]) -> dict:
        """Paste clipboard items centred at position [x,y,z] in one undo step."""
        return self._command("paste-at " + " ".join(map(str, _numbers(position, 3))))

    @_tool
    def set_hidden(self, ids: list[int], hidden: bool) -> dict:
        """Set visibility for ids (brushes, objects, or groups). hidden is true to hide them."""
        if not isinstance(ids, list) or not ids or not all(map(valid_node_id, ids)) or type(hidden) is not bool:
            return _error("Expected node IDs and a boolean hidden flag")
        return self._command(f"set-hidden {'hide' if hidden else 'show'} {' '.join(map(str, ids))}")

    def request_status(self, request_id: str) -> dict:
        """Look up a live request by request_id. Returns done with its result, running, or unknown."""
        return {"ok": True, "status": "unknown"}

    @_tool
    def map_status(self) -> dict:
        """Report the open map name, whether it has unsaved edits, object and brush counts, and
        whether the viewer is waiting for a reload, and the latest validation totals."""
        session = self.session
        return {"ok": True, "mode": "live" if self.dispatch is not None else "headless",
                "map_text": {"name": session.target.stem if session.target else None},
                "dirty": session.dirty, "reload_pending": session.pending_dat is not None,
                "objects": len(session.doc.objects()), "brushes": len(session.doc.brushes()),
                "last_validation": self._findings}

    @_tool
    def find_objects(self, class_name: str | None = None, model: str | None = None,
                     name: str | None = None, box: list[list[float]] | None = None,
                     offset: int = 0, limit: int = PAGE) -> dict:
        """Find objects and return their ids, positions, and map text. class_name, model, and
        name are case-insensitive substring filters. model matches the resolved reference. box
        is [[minx,miny,minz],[maxx,maxy,maxz]] in LithTech world units, with Y up. offset is a
        zero-based row index. limit requests up to 200 items, subject to the reply cap. Use
        next_offset as offset for the next page until it is null."""
        region = _volume(box)
        rows = []
        for actor in self.session.doc.objects():
            reference = self._resolved_model(actor)
            if (_matches(class_name, actor.class_name) and _matches(model, reference)
                    and _matches(name, actor.name)
                    and _intersects([(p, p) for p in actor.position] if actor.position else None, region)):
                rows.append({"id": actor.id, "position": actor.position, "map_text": {
                    "class_name": actor.class_name, "model": reference, "name": actor.name}})
        return _page(rows, offset, limit)

    @_tool
    def find_brushes(self, name: str | None = None, type: str | None = None,
                     box: list[list[float]] | None = None, offset: int = 0, limit: int = PAGE) -> dict:
        """Find brushes and return their ids, bounds, and map text. name and type are case-
        insensitive substring filters. Selects brushes intersecting the box. box is
        [[minx,miny,minz],[maxx,maxy,maxz]] in LithTech world units, with Y up. offset is a
        zero-based row index. limit requests up to 200 items, subject to the reply cap. Use
        next_offset as offset for the next page until it is null."""
        doc = self.session.doc
        region = _volume(box)
        rows = []
        for brush in doc.brushes():
            kind = doc._properties[brush.id].get("Type")
            if _matches(name, brush.name) and _matches(type, kind) and _intersects(doc.bounds(brush.id), region):
                rows.append({"id": brush.id, "bounds": doc.bounds(brush.id),
                             "map_text": {"name": brush.name, "type": kind}})
        return _page(rows, offset, limit)

    @_tool
    def find_surfaces(self, kind: str | None = None, box: list[list[float]] | None = None,
                      offset: int = 0, limit: int = PAGE) -> dict:
        """Find blocker or never-drawn faces by kind and face bounds in world units.

        The optional box filters intersecting face bounds in XYZ world units. Use
        offset and limit to page as in find_brushes. The tags field describes the
        availability of never-drawn data.
        """
        if kind is not None and kind not in ("blocker", "never-drawn"):
            raise ValueError("Expected blocker or never-drawn")
        region = _volume(box)
        report = self.session.surface_report(reload_tags=True)
        rows = []
        for face in report.faces:
            if kind is not None and kind != face.kind:
                continue
            bounds = [(min(axis), max(axis)) for axis in zip(*face.points)]
            if _intersects(bounds, region):
                rows.append({"brush_id": face.brush_id, "face_index": face.face_index, "kind": face.kind,
                             "bounds": bounds, "map_text": {"brush_name": face.brush_name}})
        return {**_page(rows, offset, limit, cap=CAP - len(json.dumps({"tags": report.tags})) - 2),
                "tags": report.tags}

    @_tool
    def object_details(self, id: int) -> dict:
        """Inspect the object with id from find_objects or place_model. Returns its resolved
        model, properties, XYZ position in LithTech world units, with Y up, and stored XYZ
        rotation in radians."""
        actor = self._actor(id)
        return {"ok": True, "id": id, "position": actor.position, "rotation": actor.rotation,
                "map_text": {"name": actor.name, "class_name": actor.class_name,
                             "model": self._resolved_model(actor),
                             "properties": {name: asdict(prop) for name, prop in actor.properties.items()}}}

    @_tool
    def brush_details(self, id: int) -> dict:
        """Inspect the brush with id from find_brushes. Returns its properties, primary textures,
        and XYZ bounds in LithTech world units, with Y up."""
        doc = self.session.doc
        if type(id) is not int or not doc.has_brush(id):
            return _error("Unknown brush")
        return {"ok": True, "id": id, "bounds": doc.bounds(id),
                "map_text": {"name": doc.brush(id).name, "properties": doc._properties[id],
                             "textures": doc.primary_textures(id)}}

    @_tool
    def list_placeables(self, query: str | None = None, offset: int = 0, limit: int = PAGE) -> dict:
        """List catalog item keys for place_model. query is a case-insensitive substring of
        class, model, or source. offset is a zero-based row index. limit requests up to 200
        items, subject to the reply cap. Use next_offset as offset for the next page until it
        is null."""
        rows = [row for row in self._catalog() if any(_matches(query, value)
                for value in row["map_text"].values())]
        return _page(rows, offset, limit)

    @_tool
    def find_textures(self, query: str | None = None, offset: int = 0) -> dict:
        """List textures accepted by set_texture. query is a case-insensitive path substring.
        Pass next_offset as offset for the next page."""
        _matches(query, "")
        return _page([name for name in self.session.doc.texture_paths() if _matches(query, name)],
                     offset, PAGE)

    @_tool
    def set_texture(self, brush_id: int | None = None, texture: str | None = None,
                    face: int | None = None, faces: list[FaceSelection] | None = None) -> dict:
        """Set the primary texture on brush_id. Omit the zero-based face index to set all faces.
        Alternatively supply faces as a list of brush_id and face pairs.
        Use the texture path returned by find_textures. Records one undo step when changed."""
        selector = _texture_selector(brush_id, face, faces)
        if not isinstance(texture, str):
            raise ValueError("Expected a texture path")
        return self._command(f"set-texture-at {selector} {json.dumps(texture)}")

    @_tool
    def align_texture(self, brush_id: int | None = None, action: str | None = None,
                      value: float | None = None, face: int | None = None,
                      faces: list[FaceSelection] | None = None) -> dict:
        """Align the primary texture on brush_id. Omit the zero-based face index to align all faces.
        Alternatively supply faces as a list of brush_id and face pairs.
        The action shift_u or shift_v takes a signed value in world units (default 8), rotate
        takes signed degrees, and scale takes a positive world-size multiplier. flip_u, flip_v,
        fit and reset take no value."""
        selector = _texture_selector(brush_id, face, faces)
        if not isinstance(action, str) or action not in TEXTURE_ALIGN_ACTIONS:
            return _error("Unknown texture alignment action")
        if value is None and action in {"shift_u", "shift_v"}:
            value = 8
        suffix = "" if value is None else " " + str(_numbers([value], 1, 1e9)[0])
        return self._command(f"texture-align {selector} {action}{suffix}")

    @_tool
    def replace_texture(self, from_: str, to: str, scope: Literal["selection", "map"]) -> dict:
        """Replace the primary texture from with the catalog texture to.
        Set scope to selection or map. Returns face_count and records one undo step when changed."""
        if not isinstance(from_, str) or not isinstance(to, str):
            return _error("Expected from and to texture paths")
        if scope not in {"selection", "map"}:
            return _error("Expected selection or map scope")
        return self._command(f"replace-texture {scope} {json.dumps(from_)} {json.dumps(to)}")

    @_tool
    def place_model(self, item: str, position: list[float],
                    rotation: tuple[float, float, float] = (0, 0, 0),
                    surface_snap: bool = False) -> dict:
        """Place an item from list_placeables and return its id. position is [x,y,z] in LithTech
        world units, with Y up. rotation is XYZ Euler angles in radians (90 degrees is pi/2
        radians). With surface_snap, cast down from 4096 world units above position. The edit
        is one undo step."""
        if item not in {row["item"] for row in self._catalog()}:
            return _error("Unknown placement item")
        values = (*_numbers(position, 3), *_numbers(rotation, 3))
        mode = "surface-snap" if surface_snap else "exact"
        return self._command(f"object-place-at {item} {' '.join(map(str, values))} {mode}")

    @_tool
    def move(self, ids: list[int] | int, delta: list[float], surface_snap: bool = False) -> dict:
        """Translate objects. ids is one object id or a nonempty list of ids from find_objects or
        place_model. delta is [dx,dy,dz] in LithTech world units, with Y up. surface_snap
        optionally drops moved objects onto surfaces. The edit is one undo step."""
        suffix = " surface-snap" if surface_snap else ""
        return self._selection(ids, "translate " + " ".join(map(str, _numbers(delta, 3))) + suffix)

    @_tool
    def rotate(self, ids: list[int] | int, axis: Literal["X", "Y", "Z"], degrees: float) -> dict:
        """Rotate objects. ids is one object id or a nonempty list of ids from find_objects or
        place_model. axis is X, Y (up), or Z. degrees is the signed rotation angle in degrees.
        The edit is one undo step."""
        if axis not in ("X", "Y", "Z"):
            return _error("Expected X, Y or Z")
        (angle,) = _numbers([degrees], 1)
        return self._selection(ids, f"rotate {axis} {angle}")

    @_tool
    def duplicate(self, ids: list[int] | int, delta: tuple[float, float, float] = (0, 0, 0)) -> dict:
        """Duplicate objects. ids is one object id or a nonempty list of ids from find_objects or
        place_model. delta is an optional [dx,dy,dz] offset in LithTech world units, with Y
        up. The edit is one undo step."""
        return self._selection(ids, "duplicate " + " ".join(map(str, _numbers(delta, 3))))

    @_tool
    def delete(self, ids: list[int] | int) -> dict:
        """Delete objects. ids is one object id or a nonempty list of ids from find_objects or
        place_model. The edit is one undo step."""
        return self._selection(ids, "delete")

    @_tool
    def add_box(self, min: list[float], max: list[float], texture: str, shape: str = "box",
                sides: int = 8, steps: int = 8, direction: str = "+x") -> dict:
        """Add a box, wedge, cylinder or stairs. min and max are opposing [x,y,z] corners in LithTech world
        units, with Y up. texture is a map texture path. shape defaults to box.
        sides sets the cylinder face count (6 to 32), steps sets the stair count (2 to 64),
        and direction sets the wedge high side or stair rise (+x, -x, +z, -z). One undo step."""
        if not isinstance(texture, str):
            return _error("Expected a texture path")
        values = (*_numbers(min, 3), *_numbers(max, 3))
        if shape not in ("box", "wedge", "cylinder", "stairs"):
            return _error("Unknown brush shape")
        if direction not in ("+x", "-x", "+z", "-z"):
            return _error("Invalid brush direction")
        parameter = steps if shape == "stairs" else sides
        if type(parameter) is not int:
            return _error("Expected an integer shape count")
        return self._command(f"add-shape-at {shape} {parameter} {direction} {' '.join(map(str, values))} {json.dumps(texture)}")

    def _property(self, node, name, value):
        self._actor(node)
        if not isinstance(name, str):
            return _error("Expected a property name")
        numbers = value if isinstance(value, (list, tuple)) else [value]
        if any(type(item) in (int, float) for item in numbers):
            _numbers(numbers, len(numbers))
        return self._command(f"object-set {node} {json.dumps([name, value], allow_nan=False)}")

    @_tool
    def rename(self, id: int, name: str) -> dict:
        """Rename a node. id comes from find_brushes, find_objects, or place_model. name is the
        new map label. The edit is one undo step."""
        if type(id) is not int or not isinstance(name, str):
            return _error("Expected a node id and name")
        if self.session.doc.has_brush(id):
            return self._command(f"brush-rename {id} {json.dumps(name, ensure_ascii=False)}")
        return self._property(id, "Name", name)

    @_tool
    def set_property(self, id: int, name: str, value: object) -> dict:
        """Change an object property. id comes from find_objects or place_model. name is a
        property key from object_details. value is JSON matching the property type. Pos is XYZ
        in LithTech world units, with Y up. Rotation is XYZ radians. The edit is one undo
        step."""
        return self._property(id, name, value)

    @_tool
    def undo(self, steps: int = 1) -> dict:
        """Undo up to 50 steps, stopping at the first user-authored step. Reports the count undone."""
        if type(steps) is not int or not 1 <= steps <= 50:
            return {**_error("Expected steps from 1 to 50"), "undone": 0}
        for undone in range(steps):
            result = self._command("undo")
            if not result["ok"]:
                return {**result, "undone": undone}
        return {"ok": True, "undone": steps}

    @_tool
    def redo(self) -> dict:
        """Reapply one edit if the top redo step belongs to the agent. Reports an error if the
        top step belongs to the user or the stack is empty."""
        return self._command("redo")

    def _validate(self, job=None):
        session = self.session
        findings = session._validate_snapshot(session.doc.to_bytes(), session._verified_object_source,
                                              session.base, packed=None, headless=True)
        findings = [*findings, surface_finding(session.surface_report(reload_tags=True))]
        positions = {actor.id: actor.position for actor in session.doc.objects()}
        rows = []
        for item in findings:
            row = {"severity": item.severity, "label": item.check, "message": item.message}
            refs = []
            for node, _, position in item.refs:
                ref = {"node_id": node} if node else {}
                if position is None:
                    position = positions.get(node)
                if position is not None:
                    ref["position"] = list(position)
                refs.append(ref)
            if refs:
                row["refs"] = refs
            rows.append(row)
        errors = sum(row["severity"] == "error" for row in rows)
        incomplete = next((item.message for item in findings if item.incomplete), None)
        issues = sum(row["severity"] != "info" for row in rows)
        self._findings = {"total": issues, "errors": errors, "complete": incomplete is None}
        result = {"ok": not errors and incomplete is None, "findings": [], **self._findings}
        if incomplete is not None:
            result["error"] = incomplete[:2048] or "Required checks could not run"
        elif errors:
            result["error"] = "Validation found errors"
        if job is not None:
            job["validation_errors"] = errors
            self._log(job, result)
            result.update(job)
        budget = CAP - len(json.dumps(result))
        result["findings"] = _page(rows, 0, PAGE, cap=budget).get("items", [])
        return result

    @_tool
    def validate(self) -> dict:
        """Run the existing validation gates on the current in-memory map and return findings and
        error counts. Call before saving."""
        return self._validate()

    @_tool
    def save(self) -> dict:
        """Validate and compile edits, then save the user map with a backup. A failed compile
        restores the original on-disk source."""
        session = self.session
        result = self._command("save")
        if not result["ok"]:
            return result
        if self.dispatch is not None and session.pending_dat is not None:
            return {"ok": True, "saved": str(session.target), "backup_kept": True,
                    "status": "save compiled; viewer reload pending"}
        if session.pending_dat is not None:
            session._mark_baked()
            session._accept_checked_build()
            session.pending_dat = None
        return {"ok": True, "saved": str(session.target), "backup_kept": True}

    @_tool
    def view(self, eye: list[float] | None = None, target: list[float] | None = None,
             frame_ids: tuple[int, ...] = (), mode: Literal["top", "angled"] = "angled",
             size: int = 1024, highlight_ids: tuple[int, ...] = (),
             clip_above: float | None = None, kind: Literal["real", "drawn"] | None = None) -> dict:
        """Draw a PNG and return its path and camera. eye and target are XYZ camera and look-at
        positions in LithTech world units, with Y up. frame_ids and highlight_ids are lists of
        ids from find_objects or find_brushes. Empty frame_ids frames the map. highlight_ids
        outlines and labels selected ids. mode is top (orthographic down -Y) or angled
        (perspective). size is the square image dimension in pixels, clamped to 256-1024.
        clip_above is an optional Y in world units. Triangles wholly above it are omitted in
        either mode. kind defaults to real in a live viewer and drawn otherwise. A real
        screenshot uses the viewport resolution and current camera unless eye and target are
        supplied. Drawn controls apply to drawn output, including a capture fallback."""
        from agent_view import draw_view

        out_dir = project_path(edit_config.ROOT, edit_config.ROOT / "build/agent-views")
        map_name = self.session.target.stem if self.session.target else "map"
        if kind not in (None, "real", "drawn"):
            return _error("Expected real or drawn view")
        result = None
        fallback_reason = None
        if kind == "real" or (kind is None and self.capture is not None):
            if (eye is None) != (target is None):
                return _error("Provide both eye and target")
            if eye is not None:
                eye, target = _numbers(eye, 3), _numbers(target, 3)
                if eye == target:
                    return _error("Eye and target must differ")
            if self.capture is None:
                fallback_reason = "viewer is unavailable"
            else:
                try:
                    result = self.capture(eye, target)
                except (OSError, ValueError, RuntimeError) as exc:
                    fallback_reason = str(exc)
        if result is None:
            result = draw_view(self.session.doc, out_dir=out_dir, map_name=map_name,
                               eye=eye, target=target, frame_ids=frame_ids, mode=mode, size=size,
                               highlight_ids=highlight_ids, clip_above=clip_above)
            if fallback_reason:
                result["fallback_reason"] = fallback_reason
        if result["ok"]:
            self._first_view = self._first_view or result["path"]
            self._last_view = result["path"]
        return result

    @_tool
    def finish_job(self, summary: str) -> dict:
        """Validate the current map and record the supplied summary of your work and the
        validation error count. Call once at the end of a job."""
        if not isinstance(summary, str):
            return _error("Expected a summary")
        return self._validate(job={"summary": summary, "before_view": self._first_view,
                                   "after_view": self._last_view})
