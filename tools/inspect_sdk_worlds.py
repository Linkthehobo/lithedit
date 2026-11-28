import argparse
import collections
import json
import re
import subprocess
import struct
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / "build/sdk"
parser = argparse.ArgumentParser(description="Inspect SDK-derived DEdit worlds.")
parser.add_argument("sdk_worlds", type=Path)
sdk = parser.parse_args().sdk_worlds
if not sdk.is_dir():
    parser.error(f"Missing SDK worlds directory: {sdk}")
point = re.compile(rb'\( ([\d.eE+-]+) ([\d.eE+-]+) ([\d.eE+-]+) \d+ \d+ \d+ \d+ \)')
name = re.compile(rb'\( name "([^"]*)"')
prop = re.compile(rb'\(\s+(\w+) "([^"]*)"')
vector = re.compile(rb'\( vector \(([^)]*)\)')
schema = collections.defaultdict(lambda: collections.defaultdict(set))
summaries = {}
for world in sorted(sdk.glob("*.ltc")):
    process = subprocess.Popen([str(out / "lta_info.exe"), str(world)], stdout=subprocess.PIPE)
    polys = collections.Counter()
    low = [float("inf")] * 3
    high = [-float("inf")] * 3
    n = None
    current_type = None
    cls = None
    nodes = []
    lists = []
    header = []
    in_properties = False
    for line in process.stdout:
        line = line.strip()
        if line.startswith(b"( globalproplist"):
            in_properties = True
        if in_properties:
            if line.startswith(b"( proplist ("):
                lists.append({})
            elif lists and (match := prop.match(line)):
                kind, key = (g.decode("latin1") for g in match.groups())
                lists[-1][key] = (kind, line.decode("latin1"))
            continue
        if line.startswith((b"( versioncode ", b"( infostring ")):
            header.append(line.decode())
        if line.startswith(b"( polyhedron ("):
            if n is not None:
                polys[n] += 1
            n = 0
        elif line.startswith(b"( editpoly") and n is not None:
            n += 1
        elif line.startswith(b"( nodehierarchy"):
            if n is not None:
                polys[n] += 1
            n = None
        elif n is not None:
            match = point.fullmatch(line)
            if match:
                for axis, value in enumerate(map(float, match.groups())):
                    low[axis] = min(low[axis], value)
                    high[axis] = max(high[axis], value)
        elif line.startswith(b"( type "):
            current_type = line.split()[2]
        elif current_type == b"object" and (match := name.match(line)):
            cls = match[1].decode("latin1")
        elif current_type == b"object" and line.startswith(b"( propid "):
            if cls is not None:
                nodes.append((cls, int(line.split()[2])))
            cls = None

    if process.wait() != 0 or not polys or not nodes:
        raise RuntimeError(f"Invalid scan: {world}")
    if not any(lists[i] for _, i in nodes):
        raise RuntimeError(f"No object properties found: {world}")
    classes = collections.Counter(c for c, _ in nodes)
    terminals = collections.defaultdict(set)
    for c, i in nodes:
        for key, (kind, _) in lists[i].items():
            schema[c][key].add(kind)
        if c == "Terminal":
            props = lists[i]
            m = re.search(r'\( data "([^"]*)"', props.get("Name", ("", ""))[1])
            pos = vector.search(props.get("Pos", ("", ""))[1].encode("latin1"))
            if m and pos:
                terminals[m[1]].add(tuple(map(float, pos[1].split())))
    target = root.parent / "extracted/worlds" / f"{world.stem}.objects.json"
    fom = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else []
    fom_classes = collections.Counter(x["class"] for x in fom)
    fom_terms = collections.defaultdict(set)
    for obj in fom:
        if obj["class"] == "Terminal":
            props = obj["props"]
            if props.get("Name") is not None and props.get("Pos") is not None:
                fom_terms[props["Name"]].add(tuple(props["Pos"]))
    common = terminals.keys() & fom_terms.keys()
    dat = root / "run/assets/Worlds" / f"{world.stem}.dat"
    bounds = offset = None
    if dat.is_file():
        with dat.open("rb") as stream:
            version, = struct.unpack("<I", stream.read(4))
            if version == 85:
                # Jupiter ReadWorldHeader consumes 15 uint32s, including version.
                stream.seek(60)
                length, = struct.unpack("<I", stream.read(4))
                stream.seek(length, 1)
                bounds = [struct.unpack("<3f", stream.read(12)) for _ in range(2)]
                offset = struct.unpack("<3f", stream.read(12))
    summaries[world.stem] = dict(header=header, brush_count=sum(polys.values()),
        polygons=sum(k*v for k,v in polys.items()), polys_per_brush=polys, source_bounds=[low, high],
        classes=classes, fom_classes=fom_classes, dat_bounds=bounds, dat_source_offset=offset,
        terminal_total=[classes["Terminal"], fom_classes["Terminal"]], terminal_names_shared=len(common),
        terminal_positions_exact=sum(bool(terminals[k] & fom_terms[k]) for k in common))
    print(world.stem, summaries[world.stem]["brush_count"], sum(classes.values()), flush=True)
    (out / "inspection.json").write_text(json.dumps(summaries, indent=2))
    (out / "schema-observed.json").write_text(json.dumps(schema, default=sorted, indent=2))
