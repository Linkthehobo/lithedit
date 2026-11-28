"""Viewer capture, with a bounded wait supplied by the pump."""
from uuid import uuid4

from PIL import Image

import edit_config
from agent_view import _retain
from edit_protocol import decimal_line, parse_editor_command
from guard import project_path


class Capture:
    def __init__(self, exchange):
        self.exchange = exchange

    def __call__(self, eye, target):
        relative = f"build/agent-views/{uuid4().hex}.bmp"
        bmp = project_path(edit_config.ROOT, edit_config.ROOT / relative)
        png = project_path(edit_config.ROOT, bmp.with_suffix(".png"))
        bmp.parent.mkdir(parents=True, exist_ok=True)
        line = decimal_line(f"capture {relative}", (*eye, *target) if eye is not None else ())
        parse_editor_command(line)
        try:
            reply = self.exchange(line, relative)
            if reply is None:
                raise RuntimeError("viewer capture timed out")
            if reply != f"capture-done {relative}":
                raise RuntimeError(reply.removeprefix("capture-failed "))
            with Image.open(project_path(edit_config.ROOT, bmp)) as image:
                width, height = image.size
                image.convert("RGB").save(png)
            _retain(png.parent)
            return {"ok": True, "kind": "real", "path": str(png), "width": width, "height": height,
                    "camera": {"eye": eye, "target": target} if eye is not None else None}
        finally:
            bmp.unlink(missing_ok=True)
