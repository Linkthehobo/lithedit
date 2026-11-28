"""Compare serialized PhysicsBSP structure and score observable split candidates."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jupiter_server_gate import Reader, bsp, world_tree


def load(path):
    data = path.read_bytes()
    reader = Reader(data, 60, int.from_bytes(data[4:8], "little"))
    if int.from_bytes(data[:4], "little") != 85:
        raise ValueError(f"{path}: expected DAT v85")
    reader.take(reader.read("I"))
    reader.floats(6)
    offset = np.array(reader.floats(3))
    world_tree(reader)
    for _ in range(reader.read("I")):
        reader.read("I")
        model = bsp(reader, Counter())
        if model.flags & 16:
            return model, offset
    raise ValueError(f"{path}: missing PhysicsBSP")


def signatures(model, offset):
    def plane(index):
        normal = np.asarray(model.planes[index][:3])
        distance = model.planes[index][3] + normal @ offset
        return (*np.round(normal, 4), round(distance, 1))

    planes = [plane(index) for index in range(len(model.planes))]
    paths = {}
    stats = Counter()
    stack = [(model.root, "", 0)]
    while stack:
        node, path, depth = stack.pop()
        if node < 0:
            stats[f"leaf_{path[-1:]}_{node}"] += 1
            continue
        index, front, back = model.nodes[node]
        paths[path] = (node, planes[index])
        stats["axial"] += sum(value != 0 for value in model.planes[index][:3]) == 1
        stats["max_depth"] = max(stats["max_depth"], depth)
        stack.extend(((back, path + "b", depth + 1), (front, path + "f", depth + 1)))
    for path, (node, _) in paths.items():
        if not path:
            continue
        parent = paths[path[:-1]][0]
        plane = model.planes[model.nodes[parent][0]]
        vertices = model.node_faces[node]
        distances = [sum(a * b for a, b in zip(plane[:3], vertex)) - plane[3]
                     for vertex in vertices]
        if path[-1] == "b":
            distances = [-distance for distance in distances]
        if min(distances) < -.1 and max(distances) > .1:
            stats["parent_straddling"] += 1
        elif min(distances) >= -.1 and max(distances) > .1 and min(distances) <= .1:
            stats["parent_tangent"] += 1
        elif max(abs(distance) for distance in distances) <= .1:
            stats["parent_coplanar"] += 1
            alignment = sum(a * b for a, b in zip(plane[:3], model.planes[model.nodes[node][0]][:3]))
            stats["coplanar_wrong_side"] += (alignment >= 0) != (path[-1] == "f")
        elif max(distances) < -.1:
            stats["parent_wrong_side"] += 1
    stats["nodes"] = len(paths)
    stats["faces"] = len(model.polygons)
    stats["referenced_faces"] = len({id(vertices) for vertices in model.node_faces})
    return paths, stats


def split_scores(model, paths, epsilon):
    """Rank the actual split against sampled planes of faces in its subtree."""
    polygons = model.polygons
    indices = {id(vertices): i for i, (_, vertices) in enumerate(polygons)}
    node_faces = [indices[id(vertices)] for vertices in model.node_faces]
    scores = {}
    for path, (node, _) in paths.items():
        depth = len(path)
        if depth > 4:
            continue
        stack = [node]
        faces = set()
        while stack:
            current = stack.pop()
            if current >= 0:
                faces.add(node_faces[current])
                stack.extend(model.nodes[current][1:])
        if len(faces) < 8:
            continue
        ordered = sorted(faces)
        sample_size = len(ordered) if len(ordered) <= 169 else min(169, len(ordered) // 13)
        tested = ordered[:sample_size]
        # Include evenly spaced alternatives and the observed selection.
        chosen = node_faces[node]
        candidates = sorted(set(ordered[::max(1, len(ordered) // 128)]) | {chosen, ordered[0]})
        normals = np.array([polygons[i][0] for i in candidates])
        test_normals = np.array([polygons[i][0][:3] for i in tested])
        max_vertices = max(len(polygons[i][1]) for i in tested)
        points = np.array([list(vertices) + [vertices[-1]] * (max_vertices - len(vertices))
                           for _, vertices in (polygons[i] for i in tested)])
        distances = normals[:, :3] @ points.reshape(-1, 3).T - normals[:, 3:4]
        distances = distances.reshape(len(candidates), len(tested), -1)
        dots = normals[:, :3] @ test_normals.T
        active = np.array(candidates)[:, None] != np.array(tested)
        selected = candidates.index(chosen)
        bucket = scores.setdefault(depth, Counter())
        bucket["samples"] += 1
        bucket["first_face"] += chosen == ordered[0]
        axial = np.count_nonzero(normals[:, :3], axis=1) == 1
        for eps in epsilon:
            front = distances.max(axis=2) > eps
            back = distances.min(axis=2) < -eps
            on = ~(front | back)
            splits = ((front & back) & active).sum(axis=1)
            front_count = (((front & ~back) | (on & (dots >= 0))) & active).sum(axis=1)
            back_count = (((back & ~front) | (on & (dots < 0))) & active).sum(axis=1)
            balance = np.abs(front_count - back_count)
            for label, values in {
                "balance": balance,
                "splits": splits,
                "GPL": balance * .9 ** (depth + 1) + splits * (1 - .9 ** (depth + 1)),
                "GPL_axial": balance * .9 ** (depth + 1) + splits * (1 - .9 ** (depth + 1)) + ~axial,
            }.items():
                bucket[f"{label}_{eps:g}"] += bool(values[selected] <= values.min() + 1e-8)
    return scores


def compare(shipped, repack):
    result = {}
    path_sets = []
    for label, filename in (("shipped", shipped), ("repack", repack)):
        model, offset = load(filename)
        paths, stats = signatures(model, offset)
        path_sets.append(paths)
        result[label] = {"stats": stats, "scores": split_scores(model, paths, (.01, .1, .25))}
    ref, new = path_sets
    exact = Counter()
    possible = Counter()
    for path, (_, plane) in ref.items():
        possible[len(path)] += 1
        exact[len(path)] += path in new and plane == new[path][1]
    result["same_path"] = {"matched": exact, "shipped": possible}
    shared_prefixes = set()
    for path, (_, plane) in ref.items():
        if (not path or path[:-1] in shared_prefixes) and path in new and plane == new[path][1]:
            shared_prefixes.add(path)
    result["shared_prefix_nodes"] = len(shared_prefixes)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shipped", type=Path)
    parser.add_argument("repack", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    results = {}
    for path in sorted(args.repack.glob("*.dat")):
        print(path.stem, flush=True)
        results[path.stem] = compare(args.shipped / path.name, path)
        args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
