"""Generate geometry tags for faces the shipped DAT never drew."""
import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import convert_fomr_world as converter
from guard import guard_path, project_path

ROOT = converter.ROOT
INVISIBLE = r"tex\invisible.dtx"


def face_key(points):
    return frozenset(tuple(round(value * 16) for value in point) for point in points)


def track_never_drawn(faces, stats):
    recorded = []
    marked = set()
    previous = stats["bsp_without_uv"]
    for face in faces:
        current = stats["bsp_without_uv"]
        if current > previous and face.texture.lower() != INVISIBLE:
            marked.add(id(face))
        previous = current
        recorded.append(face)
    return recorded, marked


def orange_after_compact(compacted, marked):
    marked_ids = {id(face) for face in marked}
    centroids = {}
    for face in marked:
        texture = face.texture.casefold().replace("/", "\\")
        center = tuple(sum(axis) / len(face.points) for axis in zip(*face.points, strict=True))
        centroids.setdefault(texture, []).append(center)
    orange = []
    for face in compacted:
        if id(face) in marked_ids:
            orange.append(face)
            continue
        texture = face.texture.casefold().replace("/", "\\")
        if texture not in centroids:
            continue
        distance = converter.dot(face.normal, face.points[0])
        edges = converter.polygon_edges(face.points, face.normal)
        if any(abs(converter.dot(face.normal, point) - distance) <= 0.05
               and converter.inside_face(edges, point) for point in centroids[texture]):
            orange.append(face)
    return orange


def build_tags(map_name):
    if not map_name or Path(map_name).name != map_name or map_name in {".", ".."} or ":" in map_name:
        raise ValueError(f"Invalid map name: {map_name!r}")
    root = ROOT.resolve()
    source = root / "run/assets/Worlds" / f"{map_name}.dat"
    guard_path(source)
    with source.open("rb") as stream:
        source_sha256 = file_digest(stream, "sha256").hexdigest()
    base = project_path(root, root / "dedit_project/Worlds/fomr" / f"{map_name}.lta")
    base_bytes = base.read_bytes()
    output = project_path(root, root / "build/surface-tags" / f"{map_name}.json")
    scratch = project_path(root, output.parent / "tmp")
    scratch.mkdir(parents=True, exist_ok=True)

    for directory in (converter.PARSER, converter.ROOT.parent / "mapedit"):
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))
    from kaitai_lithtech_dat_struct import LithtechDat
    from fomworld import World

    reconstruct, compact = converter.reconstruct, converter.compact
    orange = []

    marked = []

    def capture_reconstruct(model, nodes, stats):
        original, ids = track_never_drawn(reconstruct(model, nodes, stats), stats)
        marked[:] = [face for face in original if id(face) in ids]
        return iter(original)

    def capture_compact(faces, stats):
        compacted = list(compact(faces, stats))
        if marked:
            orange.extend(orange_after_compact(compacted, marked))
        return iter(compacted)

    with TemporaryDirectory(dir=scratch) as directory:
        temporary = project_path(root, Path(directory) / f"{map_name}.lta")
        project_path(root, temporary.with_suffix(".lta.tmp"))
        with patch.object(converter, "reconstruct", capture_reconstruct), patch.object(
            converter, "compact", capture_compact
        ):
            stats = converter.convert(source, temporary, LithtechDat, World)
        with source.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != source_sha256:
                raise ValueError("source DAT changed during conversion")
        rerun = temporary.read_bytes()
        if rerun != base_bytes:
            raise ValueError(
                f"base LTA differs (base {sha256(base_bytes).hexdigest()}, rerun {sha256(rerun).hexdigest()})"
            )
        offset = stats["source_offset"]
        keys = [sorted(face_key(converter.add(point, offset) for point in face.points)) for face in orange]
        payload = {
            "map": map_name, "base_sha256": sha256(base_bytes).hexdigest(),
            "source_sha256": source_sha256,
            "converter_stamp": converter.converter_stamp(), "never_drawn": sorted(keys),
        }
        staged = project_path(root, Path(directory) / output.name)
        staged.write_text(json.dumps(payload), encoding="utf-8")
        staged.replace(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("maps", nargs="+")
    failed = False
    for name in parser.parse_args().maps:
        try:
            path = build_tags(name)
            count = len(json.loads(path.read_text(encoding="utf-8"))["never_drawn"])
            print(f"{name}: {count} never-drawn faces")
        except (OSError, ValueError) as error:
            print(f"{name}: {error}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
