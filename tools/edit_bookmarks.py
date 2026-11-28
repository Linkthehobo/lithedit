"""Per-map camera bookmarks, independent of the map and its undo history."""
import json
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

import edit_config
from edit_protocol import decimal_line
from guard import project_path

SLOTS = "0123456789"


def load_bookmarks(target):
    if target is None:
        return None, {}, None
    path = None
    try:
        path = project_path(edit_config.ROOT,
                            edit_config.ROOT / "build/editor-state" / f"{target.stem}.bookmarks.json")
        with path.open(encoding="utf-8") as stream:
            slots = json.load(stream)
        if not isinstance(slots, dict) or any(
            slot not in SLOTS or len(slot) != 1 or not isinstance(pose, list)
            or len(pose) != 5 or any(type(number) not in (float, int) or not isfinite(number)
                                    or abs(number) > 1e9 for number in pose)
            for slot, pose in slots.items()
        ):
            raise ValueError("Invalid bookmark data")
        return path, slots, None
    except FileNotFoundError:
        return path, {}, None
    except (OSError, ValueError, OverflowError, RecursionError):
        return path, {}, "status-error Ignored invalid camera bookmarks"


class BookmarkEdits:
    def _bookmark(self, command, values):
        slot = values[0]
        if command == "bookmark-jump":
            if slot not in self.bookmarks:
                return [f"editor-notice No bookmark {slot}"]
            self.camera = tuple(self.bookmarks[slot])
            return [decimal_line("bookmark-pose", self.camera)]
        if self.bookmark_path is None:
            return ["status Camera bookmarks require a map"]
        updated = self.bookmarks | {slot: list(map(float, values[1:]))}
        pending = None
        try:
            path = project_path(edit_config.ROOT, self.bookmark_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                    suffix=".tmp", delete=False) as stream:
                pending = Path(stream.name)
                json.dump(updated, stream, allow_nan=False)
            pending.replace(path)
        except (OSError, ValueError):
            return ["status Could not save camera bookmarks"]
        finally:
            if pending is not None and pending.exists():
                try:
                    pending.unlink()
                except OSError:
                    pass
        self.bookmarks = updated
        return [f"editor-notice Bookmark {slot} set"]
