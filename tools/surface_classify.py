"""Classify tinted faces from editor geometry and verified base tags.

A duplicate left on top of its original inherits its never-drawn tag.
"""
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from pathlib import Path
from typing import Literal

import edit_config
from guard import guard_path, project_path
from lta_edit import LtaDocument
from surface_tags import INVISIBLE, face_key

Point = tuple[float, float, float]
FaceKey = frozenset[tuple[int, int, int]]
TagState = Literal["current", "stale", "missing"]


@dataclass(frozen=True)
class SurfaceFace:
    brush_id: int
    brush_name: str
    face_index: int
    kind: Literal["blocker", "never-drawn"]
    points: tuple[Point, ...]


@dataclass(frozen=True)
class SurfaceReport:
    faces: tuple[SurfaceFace, ...]
    tags: TagState

    def counts(self):
        blockers = sum(face.kind == "blocker" for face in self.faces)
        return blockers, len(self.faces) - blockers


def load_tags(base: Path | None) -> tuple[frozenset[FaceKey], TagState]:
    if base is None:
        return frozenset(), "missing"
    root = edit_config.ROOT.resolve()
    try:
        path = project_path(root, root / "build/surface-tags" / f"{base.stem}.json")
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return frozenset(), "missing"
    except (OSError, ValueError):
        return frozenset(), "stale"
    try:
        guard_path(base)
        if data["base_sha256"] != sha256(base.read_bytes()).hexdigest():
            return frozenset(), "stale"
        source = root / "run/assets/Worlds" / f"{base.stem}.dat"
        guard_path(source)
        with source.open("rb") as stream:
            if data["source_sha256"] != file_digest(stream, "sha256").hexdigest():
                return frozenset(), "stale"
        return frozenset(frozenset(tuple(point) for point in face) for face in data["never_drawn"]), "current"
    except (OSError, ValueError, KeyError, TypeError):
        return frozenset(), "stale"


def classify(doc: LtaDocument, tags: frozenset[FaceKey], tag_state: TagState) -> SurfaceReport:
    faces = []
    for brush_id, (name, geometry) in doc._brushes.items():
        kind = str(doc._properties[brush_id].get("Type", "")).casefold()
        if kind == "skyportal":
            continue
        whole_brush = kind in {"blocker", "particleblocker", "occluder"}
        points = doc._points(brush_id)
        for index, polygon in enumerate(geometry.faces):
            texture = (doc.face_texture(brush_id, index) if brush_id in doc._texture_overrides
                       else geometry.mappings[index][0])
            blocker = whole_brush or texture.casefold().replace("/", "\\") == INVISIBLE
            if not blocker and (tag_state != "current" or not tags):
                continue
            vertices = tuple(points[vertex] for vertex in polygon)
            if blocker or face_key(vertices) in tags:
                faces.append(SurfaceFace(brush_id, name, index, "blocker" if blocker else "never-drawn", vertices))
    return SurfaceReport(tuple(faces), tag_state)
