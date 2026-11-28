from base64 import b64decode, b64encode
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Literal
import zlib

from editor_validation import Finding
from lta_edit import LtaDocument
from edit_brushes import BrushEdits
from edit_objects import ObjectEdits
from edit_save import SaveEdits
from edit_commands import EditorCommands
from edit_protocol import object_token, parse_editor_command
from edit_bookmarks import BookmarkEdits, load_bookmarks
from edit_validation import ValidationEdits

from edit_clipboard import ClipboardEdits
from edit_visibility import VisibilityEdits

RECENT_DOCUMENTS = 4


class EditSession(BrushEdits, ObjectEdits, SaveEdits, ValidationEdits, BookmarkEdits, VisibilityEdits, ClipboardEdits, EditorCommands):
    def __init__(self, doc: LtaDocument, step: float = 16.0, *,
                 target: Path | None = None, base: Path | None = None):
        self.doc = doc
        self.step = step
        self.rotation_snap = 15
        self.scale_snap = 0
        self.target = target
        self.base = base
        self.bookmark_path, self.bookmarks, self.bookmark_warning = load_bookmarks(target)
        self._load_hidden()
        self._saved_source: bytes | None = None
        self._disk_hash = sha256(doc._source).digest()
        self._checked_source: bytes | None = None
        self._build_outdated = False
        self._verified_object_source = doc._source
        self._baked_document = None
        self._baked_offsets = {}
        self._baked_textures = {}
        self._baked_projections = {}
        self._material_edits = set()
        self._baked_triangles = {}
        self._transformed = set()
        self.pending_dat: Path | None = None
        self.selected: int | None = None
        self.selected_face: int | None = None
        self.selected_faces = ()
        self._unknown_bounds = set()
        self.group: tuple[int, ...] = ()
        self.camera: tuple[float, ...] | None = None
        self.last_pick = None
        self._history_meta = {}
        self._next_history_index = 1
        self._undo = []
        self._redo = []
        self._authors: dict[int, str] = {}
        self._recent_documents = []
        self._next_node_id = doc.max_node_id + 1
        self._placement_templates = {}
        self._placement_slots = {}
        self._preview_models = {}
        self._fallback_templates = None
        self._heavy_findings = []
        self._validation_assets = {}
        self.viewport_models = None

    @property
    def dirty(self) -> bool:
        if self._build_outdated:
            return True
        if self._saved_source is None:
            return self.doc.changed
        return self.doc.to_bytes() != self._saved_source

    def _accept_checked_build(self):
        self._saved_source = self._checked_source
        self._build_outdated = False

    def snapshot(self) -> dict:
        self.history_rows()
        return {"last_pick": self.last_pick, "next_history_index": self._next_history_index,
                "history_meta": [self._history_meta.get(id(entry)) for entry in (*self._undo, *self._redo)],
                "step": self.step, "selected": self.selected,
                "rotation_snap": self.rotation_snap, "scale_snap": self.scale_snap,
                "face": self.selected_face, "faces": self.selected_faces, "group": self.group, "next_node_id": self._next_node_id,
                "undo": self._undo.copy(), "redo": self._redo.copy(),
                "undo_authors": [self._author(entry) for entry in self._undo],
                "redo_authors": [self._author(entry) for entry in self._redo],
                "validation": [asdict(finding) for finding in self._heavy_findings]}

    @classmethod
    def restore(cls, doc: LtaDocument, state: dict, **paths) -> "EditSession":
        session = cls(doc, state["step"], **paths)
        session._heavy_findings = [Finding(**finding) for finding in state.get("validation", [])]
        session.selected = state["selected"]
        session.rotation_snap = state.get("rotation_snap", 15)
        session.scale_snap = state.get("scale_snap", 0)
        session.selected_face = state.get("face")
        session.selected_faces = tuple(map(tuple, state.get("faces", (
            ((session.selected, session.selected_face),) if session.selected_face is not None else ()
        ))))
        session.group = tuple(state.get("group", ()))
        session.last_pick = state.get("last_pick")
        session._next_history_index = state.get("next_history_index", 1)
        session._undo = state["undo"].copy()
        session._redo = state["redo"].copy()
        for key, stack in (("undo_authors", session._undo), ("redo_authors", session._redo)):
            session._authors.update((id(entry), author)
                                    for entry, author in zip(stack, state.get(key, ())))
        session._history_meta = {
            id(entry): tuple(meta)
            for entry, meta in zip((*session._undo, *session._redo), state.get("history_meta", ()))
            if meta is not None
        }
        session._next_node_id = max(session._next_node_id, state.get("next_node_id", 1))
        return session

    def _author(self, entry):
        return self._authors.get(id(entry), "user")

    def last_undo_author(self) -> str | None:
        return self._author(self._undo[-1]) if self._undo else None

    def handle(self, line: str) -> list[str]:
        return self.handle_as("user", line)

    def handle_as(self, author: Literal["user", "agent"], line: str) -> list[str]:
        try:
            command, payload = parse_editor_command(line)
        except ValueError as error:
            return [f"status {error}"]
        return self._handle_as(author, command, payload, line)

    def _handle_as(self, author, command, payload, line):
        if author == "agent" and command in {"undo-to", "redo-to"}:
            return [f"status {command} refused for agents"]
        if author == "agent" and command in {"undo", "redo"}:
            stack = self._undo if command == "undo" else self._redo
            if stack and self._author(stack[-1]) != "agent":
                return [f"status {command} refused: the last step was made by user"]

        before = [*self._undo, *self._redo]
        before_ids = {id(entry) for entry in before}
        try:
            self._command_author = author
            replies = self._handle(command, payload, line)
            for entry in self._undo:
                if id(entry) not in before_ids:
                    self._record_history_label(entry, command, payload, replies)
            return replies
        finally:
            self._command_author = "user"
            self._authors = {
                id(entry): self._author(entry) if id(entry) in before_ids else author
                for entry in (*self._undo, *self._redo)
            }

            self._history_meta = {key: value for key, value in self._history_meta.items()
                                  if key in self._authors}

    def _record_history_label(self, entry, command="", payload="", replies=()):
        if command == "object-selection-edit":
            _, command, *_ = payload.split()
        labels = {
            "translate": "Move", "move": "Move", "object-move": "Move",
            "rotate": "Rotate", "object-rotate": "Rotate", "scale": "Scale",
            "snap-floor": "Snap to floor", "object-snap-floor": "Snap to floor",
            "duplicate": "Duplicate", "object-duplicate": "Duplicate",
            "delete": "Delete", "object-delete": "Delete",
            "brush-rename": "Rename brush", "object-set": "Set object property",
            "paste-at": "Paste", "paste-ray": "Paste",
            "add-box": "Add box", "add-box-at": "Add box",
            "set-centre": "Set centre", "set-texture": "Set texture",
            "set-texture-at": "Set texture", "texture-align": "Align texture",
            "replace-texture": "Replace texture",
            "object-place": "Place object", "object-place-at": "Place object",
        }
        label = labels.get(command, "Edit map")
        if command in {"add-shape", "add-shape-at"}:
            label = "Add " + payload.split()[0]
        if entry[0] == "actor-batch" and entry[3] and label in {"Move", "Rotate", "Scale"}:
            count = len({node for node, _ in entry[3]})
            label += f" {count} object{'s' if count != 1 else ''}"
        if command in {"object-place", "object-place-at"}:
            for reply in replies:
                if reply.startswith("object-placed "):
                    actor = self.doc.object(int(reply.split()[1]))
                    label = "Place " + (self._model_reference(actor) or actor.name or actor.class_name)
                    break
        self._history_meta[id(entry)] = (self._next_history_index, label[:80])
        self._next_history_index += 1

    def history_rows(self):
        rows = []
        for side, stack in (("undo", self._undo), ("redo", reversed(self._redo))):
            for entry in stack:
                if id(entry) not in self._history_meta:
                    self._record_history_label(entry)
                index, label = self._history_meta[id(entry)]
                rows.append((index, side, label, self._author(entry)))
        return rows[-100:]

    def history_lines(self):
        rows = self.history_rows()
        return ["history-clear", *(
            f'history-row {index} {side} {"you" if author == "user" else "agent"} "{object_token(label)}"'
            for index, side, label, author in rows
        )]

    def _history_to(self, command, index):
        if not any(row[:2] == (index, command) for row in self.history_rows()):
            return ["status history step is no longer available"]
        source = self._undo if command == "undo" else self._redo
        replies = []
        while source:
            entry = source[-1]
            reached = self._history_meta[id(entry)][0] == index
            try:
                step = self._history(command)
            except (KeyError, ValueError, OSError, RuntimeError, IndexError) as error:
                return [*replies, f"status {command} stopped: {error}"]
            replies.extend(step)
            if reached or any(line.startswith("status ") for line in step):
                break
        return replies

    def _history(self, command, *, refresh=True):
        undo = command == "undo"
        source, destination = (self._undo, self._redo) if undo else (self._redo, self._undo)
        if not source:
            return [f"status nothing to {command}"]
        entry = source[-1]
        if entry[0] == "combined":
            replies = []
            entries = entry[1]
            source.pop()
            source.extend(entries if undo else reversed(entries))
            for _ in entries:
                replies.extend(self._history(command, refresh=False))
            del destination[-len(entries):]
            destination.append(entry)
            return [*replies, *self._object_list()]
        if entry[0] == "actor-batch":
            prior = self.doc
            data = zlib.decompress(b64decode(entry[1 if undo else 2]))
            self._replace_document(data)
            self._verified_object_source = data
            source.pop()
            destination.append(entry)
            replies = []
            for object_id in entry[4]:
                if undo:
                    replies.extend(self._live_placement(self.doc.object(object_id)))
                else:
                    replies.append(f"placement-remove {object_id}")
            for object_id, key in entry[3]:
                reply = self._live_transform(prior.object(object_id), self.doc.object(object_id), key)
                if reply:
                    replies.append(reply)
            if not refresh:
                return replies
            update = self._object_poses(object_id for object_id, _ in entry[3]) if entry[3] else self._object_list()
            return [*replies, *update]
        if entry[0] == "objects":
            data = zlib.decompress(b64decode(entry[1 if undo else 2]))
            prior = self.doc
            self._replace_document(data)
            self._verified_object_source = data
            source.pop()
            destination.append(entry)
            replies = []
            if len(entry) > 4:
                object_id = entry[4]
                try:
                    actor = self.doc.object(object_id)
                except KeyError:
                    replies.append(f"placement-remove {object_id}")
                else:
                    replies.extend(self._live_placement(actor))
            if len(entry) > 3 and entry[3]:
                object_id, key = entry[3]
                reply = self._live_transform(prior.object(object_id), self.doc.object(object_id), key)
                if reply:
                    replies.append(reply)
            return [*replies, *self._object_list()] if refresh else replies
        if entry[0] == "structure":
            encoded, selection = entry[1 if undo else 2]
            data = zlib.decompress(b64decode(encoded))
            self._replace_document(data)
            source.pop()
            destination.append(entry)
            replies = self._brush_list() + self._select_many(selection)
            if len(entry) > 3 and entry[3]:
                self._verified_object_source = data
                replies.extend(self._object_list())
                replies.append("selection-objects" if undo else "selection-objects " + " ".join(map(str, entry[3])))
            return replies
        brush_id, *change = entry
        if len(change) == 3:
            before, after, delta = change
            self.doc.translate_brush(brush_id, tuple(-value for value in delta) if undo else delta)
            expected = before if undo else after
            if self.doc.brush_state(brush_id) != tuple(expected):
                self.doc.restore_brush(brush_id, expected)
                self._transformed.add(brush_id)
        elif len(change) == 2:
            self._baked_textures.setdefault(brush_id, self.doc.primary_textures(brush_id))
            current = self.doc.primary_textures(brush_id)
            self.doc.restore_brush(brush_id, change[0 if undo else 1])
            if current != self.doc.primary_textures(brush_id):
                self._material_edits.add(brush_id)
            self._transformed.add(brush_id)
        else:
            delta, = change
            self.doc.translate_brush(brush_id, tuple(-value for value in delta) if undo else delta)
        source.pop()
        destination.append(entry)
        return self._update_outline()

    def _replace_document(self, source, document=None):
        """Install source; document, when given, already holds exactly source and skips a reparse."""
        if self._saved_source is None:
            self._saved_source = self.doc._source
        if self._baked_document is None:
            self._baked_document = LtaDocument(self._saved_source)
        if document is None:
            document = self._recall_document(source)
        if document is None:
            document = LtaDocument(source, texture_root=self.doc._texture_root)
            document.inherit_validation_cache(self.doc)
        if document is not self.doc:
            self._remember_document(self.doc)
        self.doc = document

    def _remember_document(self, document):
        """Keep a few recent states so undo and redo can return to them without reparsing the map."""
        source = document.to_bytes()
        kept = [entry for entry in self._recent_documents if entry[1] is not document and entry[0] != source]
        self._recent_documents[:] = [*kept[-(RECENT_DOCUMENTS - 1):], (source, document)]

    def _recall_document(self, source):
        for index in range(len(self._recent_documents) - 1, -1, -1):
            if self._recent_documents[index][0] == source:
                document = self._recent_documents.pop(index)[1]
                # A brush edit may have changed it in place since it was kept.
                return document if document.to_bytes() == source else None
        return None

    def _record_structure(self, before, after, selection, *, actors=()):
        def state(data, brush):
            return b64encode(zlib.compress(data, level=1)).decode("ascii"), brush

        if isinstance(selection, int):
            self._next_node_id = selection + 1
        entry = ("structure", state(before, self.group or self.selected), state(after, selection))
        self._undo.append((*entry, actors) if actors else entry)
        self._redo.clear()
        refresh = self._brush_list() if not self.group or self.group != selection else []
        return refresh + self._select_many(selection)

    def _mark_baked(self):
        if self._baked_document is not None:
            self._baked_document = LtaDocument(self.doc.to_bytes())
        self._baked_textures = {brush: value for brush, value in self._baked_textures.items()
                                if self.doc.has_brush(brush)}
        self._baked_projections = {brush: self.doc.texture_projections(brush)
                                   for brush in self._baked_projections if self.doc.has_brush(brush)}
        self._material_edits.intersection_update(self._baked_textures.keys() | self._baked_projections.keys())
        self._transformed = {brush for brush in self._transformed if self.doc.has_brush(brush)}
        self._baked_offsets = self.doc.translation_snapshot()
        for brush in self._baked_textures:
            self._baked_textures[brush] = self.doc.primary_textures(brush)
        for brush in self._transformed:
            try:
                triangles = self.doc.preview(brush, 2048)
            except ValueError:
                continue
            self._baked_triangles[brush] = [tuple(v[:3] for v in t[1:4]) for t in triangles]
