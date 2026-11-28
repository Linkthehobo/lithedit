"""Software rendering of a map document for the headless agent."""
from datetime import datetime, timezone
from math import ceil, floor, tan, radians
from pathlib import Path
import re
from typing import Literal
from zlib import crc32

import numpy as np
from PIL import Image, ImageDraw

from lta_edit import LtaDocument

HIGHLIGHT = (255, 222, 54)
ACTOR_COLORS = ((99, 229, 200), (255, 137, 119), (167, 162, 255), (171, 216, 109))
VIEW_NAME = re.compile(r"[A-Za-z0-9_-]+-(\d{8}T\d{6}\.\d{6}Z)-drawn\.png")
TOP_HIDDEN_TYPES = {"skyportal", "occluder", "blocker", "particleblocker", "invisible", "hull"}
LIGHT = np.array([0.34, 0.9, 0.26])


def _camera_vector(values):
    vector = np.asarray(values, dtype=float)
    if vector.shape != (3,) or not np.isfinite(vector).all() or (np.abs(vector) > 1e8).any():
        raise ValueError("Expected a finite camera vector")
    return vector


def _clip_near(vertices, near):
    clipped = []
    for first, second in zip(vertices, np.roll(vertices, -1, axis=0)):
        if first[2] >= near:
            clipped.append(first)
        if (first[2] >= near) != (second[2] >= near):
            clipped.append(first + (second - first) * (near - first[2]) / (second[2] - first[2]))
    return np.asarray(clipped)


def _retain(out_dir):
    paths = [(path.stat().st_mtime_ns, path) for path in out_dir.iterdir()
             if (VIEW_NAME.fullmatch(path.name) or re.fullmatch(r"[0-9a-f]{32}\.png", path.name))
             and path.is_file() and not path.is_symlink()]
    for _, path in sorted(paths, reverse=True)[200:]:
        path.unlink(missing_ok=True)


def _view_triangles(doc, brushes, actors, top, requested, clip_above):
    footprint = None
    if top and not requested and actors:
        positions = np.asarray([actor.position for actor in actors.values()])
        footprint = (positions.min(axis=0), positions.max(axis=0))

    for node, brush in brushes.items():
        if top and str(doc._properties[node].get("Type", "")).casefold() in TOP_HIDDEN_TYPES:
            continue
        triangles = [triangle for triangle in brush.triangles
                     if clip_above is None or any(point[1] <= clip_above for point in triangle)]
        if not triangles:
            continue
        if footprint is not None:
            low, high = footprint
            vertices = np.asarray(triangles).reshape(-1, 3)
            bottom, topmost = vertices.min(axis=0), vertices.max(axis=0)
            # A brush wholly overhead that spans the object footprint acts as a lid.
            if (bottom[1] > high[1] and (bottom[[0, 2]] <= low[[0, 2]]).all()
                    and (topmost[[0, 2]] >= high[[0, 2]]).all()):
                continue
        yield node, triangles


def draw_view(doc: LtaDocument, *, out_dir: Path, eye=None, target=None, frame_ids=(),
              mode: Literal["top", "angled"] = "angled", size=1024, highlight_ids=(),
              map_name="map", clip_above: float | None = None) -> dict:
    if mode not in ("top", "angled") or type(size) is not int:
        raise ValueError("Expected top or angled mode and an integer size")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", map_name):
        raise ValueError("Expected a plain map name")
    if clip_above is not None and (type(clip_above) not in (int, float)
                                   or abs(clip_above) > 1e7 or not np.isfinite(clip_above)):
        raise ValueError("Expected a finite clip_above Y within 1e7 world units")
    size = max(256, min(1024, size))
    brushes = {brush.id: brush for brush in doc.brushes()}
    actors = {actor.id: actor for actor in doc.objects() if actor.position is not None}
    requested = set(frame_ids)
    highlighted = set(highlight_ids)
    if (requested | highlighted) - (brushes.keys() | actors.keys()):
        raise ValueError("Unknown view node id")

    top = mode == "top"
    visible = dict(_view_triangles(doc, brushes, actors, top, requested, clip_above))
    points = [point for node, triangles in visible.items() if not requested or node in requested
              for triangle in triangles for point in triangle]
    if requested and not points:
        # Keep an explicit brush frame even when the brush itself is hidden.
        points = [point for node in requested & brushes.keys()
                  for triangle in brushes[node].triangles for point in triangle]
    points.extend(actor.position for node, actor in actors.items() if not requested or node in requested)
    world = np.asarray(points or [(0, 0, 0)], dtype=float)
    low, high = world.min(axis=0), world.max(axis=0)
    centre = (low + high) / 2
    span = high - low
    radius = max(32, float(max(span[0], span[2]) if top else np.linalg.norm(span)) / 2)
    focus = centre if target is None else _camera_vector(target)
    direction = np.array([0, 1, 0] if top else [0.8, 0.75, 1.0])
    camera = focus + direction * radius * 2.6 if eye is None else _camera_vector(eye)
    if top and eye is None:
        camera[1] = max(camera[1], high[1] + 1)
    forward = focus - camera
    if np.linalg.norm(forward) == 0:
        raise ValueError("Camera eye and target must differ")
    if top:
        camera = np.array([focus[0], camera[1], focus[2]])
        if camera[1] <= focus[1]:
            raise ValueError("Top view eye must be above its target")
        forward = np.array([0., -1., 0.])
    forward /= np.linalg.norm(forward)
    up_hint = [0, 0, 1] if abs(forward[1]) > 0.999 else [0, 1, 0]
    right = np.cross(forward, up_hint)
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    basis = np.stack((right, up, forward), axis=1)
    half = size / 2
    near = 0.1
    scale = half / (radius * 1.12) if top else half / tan(radians(30))

    def camera_space(vertices):
        return (np.asarray(vertices, dtype=float) - camera) @ basis

    def pixels(vertices):
        xy = vertices[:, :2] if top else vertices[:, :2] / vertices[:, 2:3]
        return list(map(tuple, xy * (scale, -scale) + half))

    image = Image.new("RGB", (size, size), (24, 31, 41))
    draw = ImageDraw.Draw(image)
    if top:
        extent = radius * 1.12
        x, y, z = camera
        # Skip subpixel grid lines when zoomed far out.
        spacing = 256 * max(1, ceil(1 / (scale * 256)))
        for gx in range(floor((x - extent) / spacing) * spacing, ceil(x + extent), spacing):
            draw.line(pixels(camera_space([(gx, y, z - extent), (gx, y, z + extent)])), fill=(46, 59, 73))
        for gz in range(floor((z - extent) / spacing) * spacing, ceil(z + extent), spacing):
            draw.line(pixels(camera_space([(x - extent, y, gz), (x + extent, y, gz)])), fill=(46, 59, 73))

    primitives = []
    outlines = []
    markers = []
    for node, triangles in visible.items():
        brush = brushes[node]
        for triangle in triangles:
            vertices = camera_space(triangle)
            if not top:
                vertices = _clip_near(vertices, near)
            if len(vertices) < 3:
                continue
            normal = np.cross(np.subtract(triangle[1], triangle[0]), np.subtract(triangle[2], triangle[0]))
            length = np.linalg.norm(normal)
            shade = 0.52 + 0.48 * max(0., float(normal @ LIGHT / length)) if length else 0.52
            colour = tuple(int(channel * shade) for channel in (103, 137, 169))
            polygon = pixels(vertices)
            primitives.append((float(vertices[:, 2].mean()), polygon, colour))
        if node in highlighted:
            for edge in brush.edges:
                if clip_above is not None and all(point[1] > clip_above for point in edge):
                    continue
                vertices = camera_space(edge)
                if not top:
                    vertices = _clip_near(vertices, near)
                if len(vertices) >= 2:
                    outlines.append((pixels(vertices), None))
            bounds = doc.bounds(node)
            if bounds:
                position = camera_space([[sum(pair) / 2 for pair in bounds]])
                if top or position[0, 2] >= near:
                    outlines.append((pixels(position), node))
    for node, actor in actors.items():
        position = camera_space([actor.position])
        depth = float(position[0, 2])
        if not top and depth < near:
            continue
        (x, y), = pixels(position)
        if top and not (0 <= x < size and 0 <= y < size):
            continue
        square = [(x - 3, y - 3), (x + 2, y - 3), (x + 2, y + 2), (x - 3, y + 2)]
        colour = ACTOR_COLORS[crc32(actor.class_name.casefold().encode()) % len(ACTOR_COLORS)]
        (markers if top else primitives).append((depth, square, colour))
        if node in highlighted:
            outlines.append((square + square[:1], node))
    for _, polygon, colour in sorted(primitives, key=lambda item: item[0], reverse=True):
        draw.polygon(polygon, fill=colour)
    for _, polygon, colour in markers:
        draw.polygon(polygon, fill=colour)
    for outline, node in outlines:
        if len(outline) > 1:
            draw.line(outline, fill=HIGHLIGHT, width=2)
        if node is not None:
            x, y = outline[0]
            draw.text((x + 8, y + 3), str(node), fill=HIGHLIGHT)
    draw.text((8, 8), "DRAWN VIEW - not the in-game look", fill=(245, 247, 250),
              stroke_width=1, stroke_fill=(24, 31, 41))
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    path = out_dir / f"{map_name}-{stamp}-drawn.png"
    with path.open("xb") as file:
        image.save(file, format="PNG")
    _retain(out_dir)
    return {"ok": True, "path": str(path), "kind": "drawn", "width": size, "height": size,
            "camera": {"eye": camera.tolist(), "target": focus.tolist()}}
