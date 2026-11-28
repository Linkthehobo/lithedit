"""Per-map editor visibility state."""
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import edit_config
from guard import project_path
from surface_tags import INVISIBLE


def state_path(name):
    return project_path(edit_config.ROOT, edit_config.ROOT / "build/editor-state" / name)


def read_state(path, limit):
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Editor state file is too large")
    return json.loads(data)


def write_state(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            json.dump(value, stream, allow_nan=False)
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def valid_node_id(value):
    return type(value) is int and 0 <= value <= 0xffffffff


class VisibilityEdits:
    def _visibility_nodes(self):
        return set(self.doc._brushes) | set(self.doc._objects) | set(self.doc._visibility_groups)

    def _load_hidden(self):
        self.hidden = set()
        self.hidden_warning = None
        if self.target is None:
            return
        try:
            data = read_state(state_path(f"{self.target.stem}.hidden.json"), 4 * 1024 * 1024)
            if not isinstance(data, list) or not all(map(valid_node_id, data)):
                raise ValueError("Invalid hidden IDs")
            self.hidden = set(data) & self._visibility_nodes()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError):
            self.hidden_warning = "status-error Ignored invalid hidden items file"

    def hidden_ids(self):
        if not self.hidden:
            return set()
        result = self.hidden & self._visibility_nodes()
        for node in self.hidden:
            result.update(self.doc._visibility_groups.get(node, ()))
        return result

    def _visible_brushes(self):
        hidden = self.hidden_ids()
        return (brush for brush in self.doc.brushes() if brush.id not in hidden)

    def _visibility_lines(self):
        ids = sorted(self.hidden_ids())
        return ["hidden-clear", *("hidden-ids " + " ".join(map(str, ids[i:i + 512]))
                                  for i in range(0, len(ids), 512)), "hidden-end"]

    def _visible_world_lines(self):
        hidden = self.hidden_ids() & self.doc._brushes.keys()
        if not hidden:
            return ['visible-world-clear 0']
        lines = ['visible-world-clear 1']
        for node in self.doc._brushes.keys() - hidden:
            kind = str(self.doc._properties[node].get('Type', '')).casefold()
            if kind in {'invisible', 'blocker', 'particleblocker', 'playerblocker', 'renderblocker', 'skyportal', 'occluder', 'nonexistent'}:
                continue
            for texture, *vertices in self.doc.preview(node, math.inf):
                if texture.casefold().replace('/', '\\') == INVISIBLE:
                    continue
                values = [value for vertex in vertices for value in vertex]
                if len(texture.encode('utf-8')) <= 260 and not any(ord(c) < 32 for c in texture) and all(
                    math.isfinite(value) and abs(value) <= 1e12 for value in values
                ):
                    lines.append('visible-world-triangle ' + json.dumps(texture, ensure_ascii=False) + ' '
                                 + ' '.join(format(value, '.9g') for value in values))
        return lines

    def _set_hidden(self, action, ids):
        known = self._visibility_nodes()
        if not ids <= known:
            return ["status Unknown visibility node"]
        if action == "isolate" and not ids:
            return ["status Nothing selected to isolate"]
        if action == "isolate":
            for group in tuple(ids):
                ids.update(self.doc._visibility_groups.get(group, ()))
            updated = (set(self.doc._brushes) | set(self.doc._objects)) - ids
        elif action == "clear":
            updated = set()
        elif action == "hide":
            updated = self.hidden | ids
        else:
            updated = self.hidden - ids
        updated &= known
        try:
            if self.target is not None:
                write_state(state_path(f"{self.target.stem}.hidden.json"), sorted(updated))
        except (OSError, ValueError):
            return ["status Could not save hidden items"]
        self.hidden = updated
        hidden = self.hidden_ids()
        if self.selected_faces:
            faces = tuple(pair for pair in self.selected_faces if pair[0] not in hidden)
            if faces != self.selected_faces:
                replies = self._select(*faces[-1], faces=faces) if faces else self._select(None)
                return [*self._visibility_lines(), *replies]
        selected = self.group or (() if self.selected is None else (self.selected,))
        remaining = tuple(node for node in selected if node not in hidden)
        return [*self._visibility_lines(), *(self._select_many(remaining) if remaining != selected else [])]
