import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
from compare_shot import rank_scores
from guard import guard_path


def ranking_table(shots):
    lines = [
        "| Screenshot | Best | Second | Third |",
        "|---|---|---|---|",
    ]
    for shot, data in shots.items():
        scores = {row["world"]: row["edge_iou"] for row in data["results"]}
        ranks = {row["world"]: row["nearest_vertex_rank"] for row in data["results"]}
        cells = []
        for world, score in rank_scores(scores)[:3]:
            rank = ranks[world]
            cells.append(f"{world} {score:.4f} (#{rank})" if rank is not None else f"{world} {score:.4f}")
        cells.extend(["n/a"] * (3 - len(cells)))
        lines.append("| " + " | ".join([shot, *cells]) + " |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Print the three highest scorable worlds per screenshot.")
    parser.add_argument("scores", type=Path)
    args = parser.parse_args()
    guard_path(args.scores)
    print(ranking_table(json.loads(args.scores.read_text(encoding="utf-8"))))


if __name__ == "__main__":
    main()
