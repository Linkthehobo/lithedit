"""Write the locally available shipped/compiled gate matrix and comparisons."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jupiter_server_gate import inspect, compare


def main():
    out = Path("build/gates")
    out.mkdir(parents=True, exist_ok=True)
    with (out / "results.jsonl").open("w", encoding="utf-8", buffering=1) as stream:
        for original in sorted(Path("run/assets/Worlds").glob("*.dat")):
            status, reference = inspect(original)
            record = {"map": original.stem, "source": "shipped", "status": status,
                      "geometry": reference["geometry"]}
            print(json.dumps(record), file=stream)
            for source, directory, prefix in (
                ("converter", "fomr-converter", "FOMR_"),
                ("SDK", "sdk", "SDK_"),
            ):
                path = Path("build") / directory / "terrain/Worlds" / (prefix + original.name)
                if path.is_file():
                    candidate_status, candidate = inspect(path)
                    record = {"map": original.stem, "source": source, "status": candidate_status,
                              "geometry": candidate["geometry"]}
                    keys = {"world models/BSP", "objects"}
                    if keys <= reference.keys() and keys <= candidate.keys():
                        record["comparison"] = compare(reference, candidate)
                    print(json.dumps(record), file=stream)


if __name__ == "__main__":
    main()
