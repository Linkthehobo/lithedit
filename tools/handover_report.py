"""Write the offline DAT comparison and package the handover deliverables."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "checks"), str(ROOT.parent / "mapedit"), str(ROOT / "tools")]  # python -I omits the script dir
from fomworld import World
from jupiter_server_gate import inspect
from convert_fomr_world import PARSER, convert, converter_stamp
from handover_source import source_changes


def object_changes(before, after):
    def grouped(objects):
        groups = defaultdict(list)
        for obj in objects:
            props = defaultdict(list)
            for prop in obj.props:
                props[prop.name].append((prop.type, prop.flags, prop.raw))
            groups[(obj.cls, obj.get("Name") or "(unnamed)")].append(props)
        return groups

    old, new = grouped(before), grouped(after)
    added, removed, changed = [], [], []
    for cls, name in sorted(old.keys() | new.keys()):
        label = f"{name} ({cls})"
        left = []
        right = new[cls, name]
        for props in old[cls, name]:
            if props in right:
                right.remove(props)
            else:
                left.append(props)
        for a, b in zip(left, right):
            names = sorted(key for key in a.keys() | b.keys() if a.get(key) != b.get(key))
            changed.append(f"{label}: {', '.join(names)}")
        removed.extend([label] * max(0, len(left) - len(right)))
        added.extend([label] * max(0, len(right) - len(left)))
    return added, removed, changed


def geometry_changes(before, after):
    def faces(polygons, offset):
        return Counter(
            (tuple(round(n, 3) for n in plane[:3]),
             tuple(sorted(tuple(round(x + origin, 2) for x, origin in zip(point, offset))
                          for point in points)))
            for plane, points in polygons
        )

    def region(polygons):
        if not polygons:
            return "none"
        axes = list(zip(*(p for _, points in polygons for p in points)))
        return f"{tuple(map(min, axes))} to {tuple(map(max, axes))}"

    def by_model(data):
        models, _ = data["world models/BSP"]
        offset = data["world tree"][1]
        result = {model.name.decode("latin1"): faces(model.polygons, offset) for model in models}
        result["Collision blockers"] = faces(data["collision blockers"], offset)
        return result

    old, new = by_model(before), by_model(after)
    rows = []
    for name in sorted(old.keys() | new.keys()):
        a, b = old.get(name, Counter()), new.get(name, Counter())
        removed, added = a - b, b - a
        if removed or added or name == "PhysicsBSP":
            rows.append(
                f"{name}: {sum(a.values())} -> {sum(b.values())} polygons. "
                f"Original-only {sum(removed.values())}, bounds {region(removed)}. "
                f"Delivered-only {sum(added.values())}, bounds {region(added)}."
            )
    return rows


def texture_names(data):
    models, _ = data["world models/BSP"]
    names = data["render textures"].union(*(model.textures for model in models))
    return {name.decode("latin1").lower().replace("/", "\\") for name in names}


def bullet(text):
    return "- " + text.replace("\n", " ").replace("\r", " ")


def list_changes(label, rows):
    return [f"**{label} ({len(rows)})**", "", *(map(bullet, rows) if rows else ["None."]), ""]


def your_edits(original, source, recorded):
    current = converter_stamp()
    if recorded != current:
        return [f"Source comparison unavailable. Recorded converter: {recorded or 'unrecorded'}. "
                f"Current converter: {current}. See the DAT comparison below for the combined differences."]

    sys.path.insert(0, str(PARSER))
    from kaitai_lithtech_dat_struct import LithtechDat

    with TemporaryDirectory(prefix="lithedit-handover-") as temporary:
        baseline = Path(temporary) / source.name
        convert(original, baseline, LithtechDat, World)
        rows = source_changes(baseline, source)
    return list(map(bullet, rows)) if rows else ["No edits."]


def main(metadata_path, stage, check_log, zip_path):
    metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
    original = Path(metadata["Original"])
    dat = stage / metadata["DatName"]
    build = metadata["Build"]
    source = stage / Path(build["SourcePath"]).name
    added, removed, changed = object_changes(World.load(original).objects, World.load(dat).objects)
    _, before = inspect(original)
    _, after = inspect(dat)
    old, new = texture_names(before), texture_names(after)
    collision = geometry_changes(before, after)
    texture_added, texture_removed = sorted(new - old), sorted(old - new)
    appendix = stage / "conversion_differences.txt"
    appendix.write_text("\n".join([
        "Shipped DAT vs delivered DAT (includes rebuild artifacts and any source edits).",
        "",
        *list_changes("Objects added", added),
        *list_changes("Objects removed", removed),
        *list_changes("Object properties changed", changed),
        *list_changes("Collision polygon counts and differing world XYZ bounds", collision),
        *list_changes("Textures added", texture_added),
        *list_changes("Textures removed", texture_removed),
    ]).replace("**", ""), encoding="utf-8-sig")
    note = metadata["Note"] or "(none)"
    lines = [
        f"# {metadata['Name']} handover",
        "",
        "Built offline with LithEdit. This DAT has never been loaded in the live client "
        "and needs testing by FoM:R staff.",
        "",
        bullet(f"Shipped original: {metadata['OriginalReference']}"),
        bullet(f"Original SHA-256: {build['OriginalHash']}"),
        bullet(f"Delivered DAT SHA-256: {build['DatHash']}"),
        bullet(f"LithEdit commit at build: {build['LithEdit']}"),
        bullet(f"Jupiter tools built from: {build['Jupiter']}"),
        bullet(f"Source converter stamp: {build.get('Converter') or 'unrecorded'}"),
        bullet(f"Compile profile: {build['Profile']}"),
        "",
        "## Note",
        "",
        *("> " + line for line in note.splitlines()),
        "",
        "## Your edits",
        "",
        *your_edits(original, source, build.get("Converter")),
        "",
        "## Conversion differences (expected, not edits)",
        "",
        "Rebuilding can subdivide collision polygons and omit texture references. "
        "These DAT totals also include the effects of any source edits.",
        "",
        f"- Objects: {len(added)} added, {len(removed)} removed, {len(changed)} with changed properties.",
        f"- Collision and terrain: {len(collision)} entries in the polygon comparison.",
        f"- Textures: {len(texture_added)} added, {len(texture_removed)} removed.",
        "",
        "See conversion_differences.txt for the full DAT comparison.",
        "",
        "## Offline checks",
    ]
    raw = check_log.read_bytes()
    checks = raw.decode("utf-16" if raw.startswith(b"\xff\xfe") else "utf-8-sig")
    for line in map(str.strip, checks.splitlines()):
        if line.startswith("## "):
            lines.extend(["", "### " + line[3:], ""])
        elif line.startswith(("PASS ", "WARN ", "INFO ")):
            lines.append(bullet(line))
    report = stage / "HANDOVER.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    with ZipFile(zip_path, "x", compression=ZIP_DEFLATED) as archive:
        for path in (dat, source, report, appendix):
            archive.write(path, f"{metadata['Folder']}/{path.name}")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
