import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sys

import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
from camera_file import parse_camera
from guard import guard_path


KAITAI_ROOT = Path(r"C:\Tools\lithtech\blender-dat-import\blender-lithtech-dat-import")
FOM_ROOT = Path(__file__).resolve().parents[2]
NEAR_DISTANCE = 128.0


@dataclass(frozen=True)
class WorldCandidate:
    world: str
    vertex_distance: float
    near_geometry: bool
    visibility_areas: tuple[str, ...]


def _read_world(path):
    guard_path(path)
    sys.path.insert(0, str(KAITAI_ROOT))
    sys.path.insert(0, str(FOM_ROOT / "scripts" / "lithtech"))
    sys.path.insert(0, str(FOM_ROOT.parent / "scripts"))
    try:
        from kaitai_lithtech_dat_struct import LithtechDat
        from parse_world_objects import parse
        from world_areas import bsp_boxes
    finally:
        del sys.path[:3]

    with path.open("rb") as source:
        version = int.from_bytes(source.read(4), "little")
        if version != 85:
            print(f"{path.name}: skipping unsupported world version {version}", file=sys.stderr)
            return np.empty((0, 3)), {}
        source.seek(0)
        render = LithtechDat.from_io(source).render_data
        vertices = np.array([
            (vertex.v_pos.x, vertex.v_pos.y, vertex.v_pos.z)
            for node in getattr(render, "render_nodes", ())
            if node.num_triangles
            for vertex in node.vertices
        ], dtype=np.float64).reshape(-1, 3)
        del render
        objects, _ = parse(path)
        names = [
            obj["props"]["Name"] for obj in objects
            if obj["class"] == "VisibilityArea" and obj["props"].get("Name")
        ]
        if not names:
            return vertices, {}
        source.seek(0)
        areas = {name: (lo, hi) for name, (lo, hi, _) in bsp_boxes(source.read(), names).items()}
    return vertices, areas


def rank_worlds(positions, worlds_dir) -> list[list[WorldCandidate]]:
    guard_path(worlds_dir)
    worlds_dir = Path(worlds_dir)
    if not worlds_dir.is_dir():
        raise NotADirectoryError(worlds_dir)
    points = np.asarray(positions, dtype=np.float64)
    rankings = [[] for _ in points]
    for path in sorted(worlds_dir.glob("*.dat")):
        guard_path(path)
        vertices, areas = _read_world(path)
        if not vertices.size:
            continue
        lo, hi = vertices.min(axis=0), vertices.max(axis=0)
        for point, ranking in zip(points, rankings):
            if not ((lo <= point) & (point <= hi)).all():
                continue
            distance = float(np.linalg.norm(vertices - point, axis=1).min())
            inside = tuple(sorted(
                name for name, (area_lo, area_hi) in areas.items()
                if ((area_lo <= point) & (point <= area_hi)).all()
            ))
            ranking.append(WorldCandidate(path.stem, distance, distance <= NEAR_DISTANCE, inside))
    for ranking in rankings:
        ranking.sort(key=lambda candidate: (candidate.vertex_distance, candidate.world.casefold()))
    return rankings


def which_world(pos, worlds_dir) -> list[str]:
    return [candidate.world for candidate in rank_worlds([pos], worlds_dir)[0]]


def main():
    parser = argparse.ArgumentParser(description="Rank worlds by distance from each camera to a render vertex.")
    parser.add_argument("worlds_dir", type=Path)
    parser.add_argument("camera", type=Path, nargs="+")
    args = parser.parse_args()
    for path in [args.worlds_dir, *args.camera]:
        guard_path(path)
    positions = [parse_camera(path.read_text(encoding="utf-8")).position for path in args.camera]
    rankings = rank_worlds(positions, args.worlds_dir)
    print(json.dumps({
        path.name: [asdict(candidate) for candidate in ranking]
        for path, ranking in zip(args.camera, rankings)
    }, indent=2))


if __name__ == "__main__":
    main()
