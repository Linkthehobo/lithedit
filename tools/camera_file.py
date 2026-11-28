from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Camera:
    position: tuple[float, float, float]
    forward: tuple[float, float, float]
    up: tuple[float, float, float]
    half_size: tuple[float, float]
    screen: tuple[int, int]


def parse_camera(text: str) -> Camera:
    sizes = {"position": 3, "forward": 3, "up": 3, "half_size": 2, "screen": 2}
    values = {}
    for line in text.splitlines():
        fields = line.split()
        if not fields or fields[0] not in sizes:
            continue
        key, *parts = fields
        if len(parts) != sizes[key] or key in values:
            raise ValueError(f"invalid key: {key}")
        try:
            value = tuple(map(int if key == "screen" else float, parts))
        except ValueError:
            raise ValueError(f"invalid key: {key}") from None
        if not all(math.isfinite(x) and abs(x) <= 3.4028234663852886e38 for x in value):
            raise ValueError(f"invalid key: {key}")
        if key in ("screen", "half_size") and any(x <= 0 for x in value):
            raise ValueError(f"invalid key: {key}")
        if key == "screen" and any(x > 2147483647 for x in value):
            raise ValueError(f"invalid key: {key}")
        values[key] = value
    for key in sizes:
        if key not in values:
            raise ValueError(f"missing key: {key}")
    return Camera(**values)


def main():
    import argparse
    from dataclasses import asdict
    import json
    from pathlib import Path
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from guard import guard_path

    parser = argparse.ArgumentParser(description="Read a FoM:R camera file.")
    parser.add_argument("camera", type=Path)
    args = parser.parse_args()
    guard_path(args.camera)
    print(json.dumps(asdict(parse_camera(args.camera.read_text(encoding="utf-8")))))


if __name__ == "__main__":
    main()
