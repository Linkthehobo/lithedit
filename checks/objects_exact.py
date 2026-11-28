"""Compare v85 object section bytes, including order and property metadata."""
import argparse
from pathlib import Path
import struct


def object_section(path):
    with path.open("rb") as stream:
        version, start, end = struct.unpack("<III", stream.read(12))
        size = stream.seek(0, 2)
        if version != 85 or not (60 <= start <= end - 4 and end <= size):
            raise ValueError(f"{path}: invalid v85 object section")
        stream.seek(start)
        section = stream.read(end - start)
        if len(section) != end - start:
            raise ValueError(f"{path}: truncated object section")
        return section


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        reference = object_section(args.reference)
        candidate = object_section(args.candidate)
    except (OSError, ValueError, struct.error) as exc:
        print(f"FAIL objects-exact: {exc}")
        return 1
    if candidate == reference:
        print(f"PASS objects-exact: {len(reference):,} bytes")
        return 0
    first = next((i for i, (a, b) in enumerate(zip(reference, candidate)) if a != b),
                 min(len(reference), len(candidate)))
    print(f"FAIL objects-exact: first difference at section offset 0x{first:x} "
          f"({len(reference):,} reference bytes, {len(candidate):,} candidate bytes)")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
