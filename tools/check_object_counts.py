import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
from guard import guard_path


def compare(log_text, objects):
    expected = Counter(obj["class"] for obj in objects)
    got = {}
    duplicate = False
    for name, count in re.findall(r"^lithedit: objects (\S+) ([0-9]+)\r?$", log_text, re.MULTILINE):
        duplicate |= name in got
        got[name] = int(count)
    total = got.pop("total", None)
    counts = {
        name: {"expected": expected[name], "got": got.get(name, 0)}
        for name in sorted(expected.keys() | got.keys())
    }
    ok = not duplicate and total == sum(got.values()) and all(
        item["expected"] == item["got"] for item in counts.values()
    )
    return ok, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("world_log", type=Path)
    parser.add_argument("objects_json", type=Path)
    args = parser.parse_args()
    guard_path(args.world_log)
    guard_path(args.objects_json)
    ok, counts = compare(
        args.world_log.read_text(encoding="utf-8", errors="replace"),
        json.loads(args.objects_json.read_text(encoding="utf-8")),
    )
    for name, count in counts.items():
        print(f"{name}: expected {count['expected']}, got {count['got']}")
    print(f"Object count check: {'PASS' if ok else 'FAIL (class counts or logged total differ)'}")
    print("Scope: world-file stub objects. Engine-created world geometry and the local client object are outside the serialized object list.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
