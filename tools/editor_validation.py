"""Source and compiled-world findings for the editor session."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
import subprocess
from tempfile import TemporaryDirectory


DUPLICATE_NAME_CLASSES = {
    "terminal", "worldserviceobject", "ainode", "light", "dirlight", "objectlight",
    "lightgroup", "corona", "soundfx", "sound", "proptype", "prop", "plant",
}
SUPPORT_CLASSES = {"GameStartPoint", "Terminal", "PropType", "Plant"}


def support_actors(doc):
    return [actor for actor in doc.objects()
            if actor.position is not None and actor.class_name in SUPPORT_CLASSES]


@dataclass(frozen=True)
class Finding:
    severity: str
    check: str
    message: str
    refs: tuple = ()
    incomplete: bool = False


def surface_finding(report):
    blockers, orange = report.counts()
    return Finding("info", "Surfaces", f"{blockers} blocker faces, {orange} never-drawn faces (tags {report.tags})")


def validate_source(doc, asset_root, *, resolved=None, blocking_only=False):
    findings = []
    names = defaultdict(list)
    bounds = None
    if resolved is None:
        resolved = {}

    def exists(value, *, texture=False):
        key = (texture, value.casefold().replace("/", "\\"))
        if key not in resolved:
            path = PureWindowsPath(value)
            if path.anchor or ".." in path.parts or not path.parts:
                resolved[key] = False
            else:
                if not texture and path.suffix.lower() == ".abc":
                    path = path.with_suffix(".ltb")
                roots = (asset_root, asset_root / "Tex") if texture else (asset_root,)
                resolved[key] = any(root.joinpath(*path.parts).is_file() for root in roots)
        return resolved[key]

    for node, name, brush_bounds, textures, degenerate in doc.validation_brushes():
        ref = ((node, name, None),)
        if brush_bounds:
            if bounds is None:
                bounds = brush_bounds
            else:
                bounds = tuple((min(low, a), max(high, b))
                               for (low, high), (a, b) in zip(bounds, brush_bounds))
        if not blocking_only:
            missing = sorted(texture for texture in set(textures)
                             if texture and texture.casefold() != "default" and not exists(texture, texture=True))
            if missing:
                findings.append(Finding("warning", "Missing textures",
                                        "Cannot resolve " + ", ".join(missing), ref))
        if degenerate:
            findings.append(Finding("error", "Degenerate faces",
                                    f"{len(degenerate)} face(s) have no usable area", ref))

    if blocking_only:
        return findings
    for actor in doc.objects():
        name, position = actor.name, actor.position
        model = actor.model_reference if actor.class_name == "PropType" else ""
        ref = ((actor.id, name, position),)
        if name and actor.class_name.casefold() not in DUPLICATE_NAME_CLASSES:
            names[name.casefold()].extend(ref)
        if position is not None and bounds and any(
                not low <= axis <= high for axis, (low, high) in zip(position, bounds)):
            findings.append(Finding("warning", "World bounds", "Object is outside the brush bounds", ref))
        if model and not exists(model):
            findings.append(Finding("warning", "PropType model", f"Cannot resolve {model}", ref))
    for refs in names.values():
        if len(refs) > 1:
            findings.append(Finding("warning", "Duplicate names",
                                    f'{len(refs)} objects share the name "{refs[0][1]}"', tuple(refs)))
    return findings


def validate_dat(dat, data, root):
    from source_gates import render_problems

    findings = [Finding("error", "Lighting coverage", message) for message in render_problems(dat)]
    try:
        findings.extend(_movement_findings(dat, data, root))
    except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError) as error:
        findings.append(Finding("warning", "Movement checks", f"Could not sample movement: {error}",
                                incomplete=True))
    return findings


def _movement_findings(dat, data, root):
    import numpy as np

    from engine_collision_oracle import load, run
    from lta_edit import LtaDocument
    from movement_quality import Geometry, sample

    model, offset = load(dat)
    geometry = Geometry(model, offset)
    actors = support_actors(LtaDocument(data, objects_only=True))
    up = np.array([0, 48, 0])
    down = np.array([0, 128, 0])
    findings = []
    with TemporaryDirectory(prefix="validation_", dir=root / "build") as directory:
        directory = Path(directory)
        if actors:
            probes = [("r", np.asarray(actor.position) + up,
                       np.asarray(actor.position) - down) for actor in actors]
            for actor, hit in zip(actors, run(dat, directory, "support", offset, probes)):
                refs = ((actor.id, actor.name, actor.position),)
                gap = actor.position[1] - hit[1] if hit else float("inf")
                if gap > 64:
                    findings.append(Finding("warning", "Floating objects",
                                            "No floor within 64 units below the object origin", refs))
                elif gap < -4:
                    findings.append(Finding("warning", "Buried objects",
                                            "A surface crosses above the object origin", refs))
            starts = [actor for actor in actors if actor.class_name == "GameStartPoint"]
            clear = [("v", np.asarray(actor.position), np.asarray(actor.position)) for actor in starts]
            walks = [("w", np.asarray(actor.position), np.array([i + 1, 16, 8]))
                     for i, actor in enumerate(starts)]
            if starts:
                results = run(dat, directory, "starts", offset, clear + walks)
                for actor, box_clear, walked in zip(starts, results, results[len(starts):]):
                    refs = ((actor.id, actor.name, actor.position),)
                    if box_clear is None:
                        findings.append(Finding("warning", "Start inside geometry",
                                                "The player-sized box overlaps geometry at the start", refs))
                    elif not walked or walked["unsupported_steps"] == 16:
                        findings.append(Finding("warning", "Start reachability",
                                                "A player-sized walk found no supported movement", refs))
        result = sample(dat, geometry, model, offset, directory, 12, 32, 16)
        for kind, details in result["defects"].items():
            if details["count"]:
                refs = tuple((0, f"Sample {index + 1}", row["position"])
                             for index, row in enumerate(details["worst"]))
                findings.append(Finding("warning", "Movement quality",
                                        f'{details["count"]} sampled steps: {kind.replace("_", " ")}', refs))
    return findings
