"""Editor-owned clipboard for leaf world nodes and their LTA records."""
import json
from math import isfinite
from pathlib import PureWindowsPath

from edit_visibility import read_state, state_path, write_state
from edit_save import _SourceBytes
from handover_source import NUMBER, TOKEN, _parse_text
from source_gates import object_properties, object_property_problems
from lta_edit import (LtaDocument, property_spans, property_tokens, property_value_changes,
                      splice, structural_spans)

LIMIT = 8 * 1024 * 1024
ITEM_LIMIT = 2048


def _block(value, tag):
    if not isinstance(value, str):
        raise ValueError("Invalid clipboard block")
    depth = 0
    end = 0
    for index, match in enumerate(TOKEN.finditer(value)):
        if value[end:match.start()].strip() or (index and not depth):
            raise ValueError("Invalid clipboard block")
        token = match[0]
        if NUMBER.fullmatch(token) and abs(float(token)) > 3.4028234663852886e38:
            raise ValueError("Clipboard number exceeds engine limits")
        if (index == 0 and token != "(") or (index == 1 and token != tag):
            raise ValueError("Wrong clipboard block type")
        depth += (token == "(") - (token == ")")
        if not 0 <= depth <= 40:
            raise ValueError("Invalid clipboard nesting")
        end = match.end()
    if not end or depth or value[end:].strip() or '\x00' in value:
        raise ValueError("Invalid clipboard block")
    return value.encode("latin1")


def _node_fields(node, poly):
    _, parts = _parse_text(node.decode("latin1"))
    expected = {"type", "nodeid", "properties", "flags", "label", "litheditorder"}
    if poly:
        expected.add("brushindex")
    if any(not isinstance(part, tuple) or not part or part[0] not in expected or len(part) != (3 if part[0] == 'properties' else 2) for part in parts):
        raise ValueError("Unexpected clipboard worldnode field")
    fields = {part[0]: part[1:] if part[0] == 'properties' else part[1] for part in parts}
    if len(fields) != len(parts):
        raise ValueError("Duplicate clipboard worldnode field")
    props = fields.get("properties")
    if not isinstance(props, tuple) or len(props) != 2 or any(
        not isinstance(part, tuple) or len(part) != 2 for part in props
    ) or set(dict(props)) != {"name", "propid"}:
        raise ValueError("Invalid clipboard worldnode properties")
    name = dict(props)["name"]
    if not isinstance(name, str) or not name.startswith('"'):
        raise ValueError("Invalid clipboard worldnode property class")
    flags = fields.get("flags", ())
    if not isinstance(flags, tuple) or "worldroot" in flags:
        raise ValueError("Invalid clipboard worldnode flags")


def _property_block(value):
    raw = _block(value, "proplist")
    _, parts = _parse_text(value)
    if len(parts) != 1 or not isinstance(parts[0], tuple):
        raise ValueError("Invalid clipboard property list")
    names = set()
    for entry in parts[0]:
        if (not isinstance(entry, tuple) or len(entry) not in {3, 4}
                or not isinstance(entry[0], str) or not isinstance(entry[1], str)
                or not entry[1].startswith('"') or not isinstance(entry[2], tuple)
                or len(entry) == 4 and (not isinstance(entry[3], tuple) or entry[3][:1] != ("data",))
                or entry[1] in names):
            raise ValueError("Invalid clipboard property")
        names.add(entry[1])
    return raw


def _ids(fields):
    return tuple(map(int, fields.split(","))) if fields != "-" else ()


def _records(doc, brushes, objects):
    source = doc.to_bytes()
    nodes, geometry, props, _ = structural_spans(source)
    items = []
    points = []

    def block(span):
        left, right = span
        return source[left:right].decode("latin1")

    for kind, ids in (("brush", brushes), ("object", objects)):
        for node in dict.fromkeys(ids):
            left, right, fields = nodes[node]
            if fields["type"][0] != kind:
                raise ValueError(f"Clipboard requires a {kind}: {node}")
            node_text = source[left:right]
            if 'childlist_span' in fields:
                start, end = fields['childlist_span']
                node_text = splice(node_text, [(start - left, end - left, b'')])
            item = {"node": node_text.decode('latin1'), "properties": block(props[int(fields["propid"][0])])}
            if kind == "brush":
                item["geometry"] = block(geometry[int(fields["brushindex"][0])])
                points.extend(zip(*doc.bounds(node)))
            else:
                points.append(doc.object(node).position)
            items.append(item)
    centre = [(min(axis) + max(axis)) / 2 for axis in zip(*points)]
    return {"version": 1, "centre": centre, "items": items}


def _reindex(block, start, fields, values):
    return splice(block, [(fields[key][1] - start, fields[key][2] - start, str(value).encode("ascii"))
                          for key, value in values.items()])


def _append(source, records, first_id):
    nodes, geometry, props, _ = structural_spans(source)
    _, end, root = min(nodes.values(), key=lambda record: record[0])
    if not props:
        raise ValueError("Missing target property list")
    node_offset = root.get("childlist", end - 1)
    added_nodes, added_geometry, added_props = [], [], []
    for i, (node, prop, poly) in enumerate(records):
        _node_fields(node, poly)
        wrapper = b"(world " + node + b")"
        fields_by_id, _, _, refs = structural_spans(wrapper)
        if len(fields_by_id) != 1 or refs:
            raise ValueError("Invalid clipboard node references")
        start, _, fields = next(iter(fields_by_id.values()))
        kind = fields.get("type", ("",))[0]
        expected = {"type", "nodeid", "propid"} | ({"brushindex"} if poly else set())
        if kind != ("brush" if poly else "object") or set(fields) - {'litheditorder'} != expected:
            raise ValueError("Invalid clipboard node fields")
        values = {"nodeid": first_id + i, "propid": len(props) + i}
        if poly:
            values["brushindex"] = len(geometry) + len(added_geometry)
            added_geometry.append(poly)
        if 'litheditorder' in fields:
            values['litheditorder'] = first_id + i
        added_nodes.append(_reindex(node, start, fields, values))
        added_props.append(prop)
    extra_nodes = b"\n" + b"\n".join(added_nodes)
    if "childlist" not in root:
        extra_nodes = b"(childlist (" + extra_nodes + b"))"
    changes = [(node_offset, node_offset, extra_nodes),
               (props[-1][1], props[-1][1], b"\n" + b"\n".join(added_props))]
    if added_geometry:
        at = geometry[-1][1] if geometry else source.index(b"(polyhedronlist (") + len(b"(polyhedronlist (")
        changes.append((at, at, b"\n" + b"\n".join(added_geometry)))
    return splice(source, changes)


def _decode(data):
    if not isinstance(data, dict) or set(data) != {"version", "centre", "items"} or (
        type(data["version"]) is not int or data["version"] != 1
    ):
        raise ValueError("Unsupported clipboard version")
    centre, items = data["centre"], data["items"]
    if not isinstance(centre, list) or len(centre) != 3 or any(
        type(value) not in (float, int) or abs(value) > 1e7 or not isfinite(value) for value in centre
    ):
        raise ValueError("Invalid clipboard centre")
    if not isinstance(items, list) or not 1 <= len(items) <= ITEM_LIMIT:
        raise ValueError("Invalid clipboard item count")
    records = []
    for item in items:
        if not isinstance(item, dict) or set(item) not in (
            {"node", "properties"}, {"node", "properties", "geometry"}
        ):
            raise ValueError("Invalid clipboard record")
        records.append((_block(item["node"], "worldnode"), _property_block(item["properties"]),
                        _block(item["geometry"], "polyhedron") if "geometry" in item else None))
    return centre, records


_EMPTY = (b"(world (polyhedronlist ()) (nodehierarchy (worldnode (type null) (nodeid 0) "
          b"(childlist ()))) (globalproplist ((proplist ()))))")


class ClipboardEdits:
    def _copy_clipboard(self, payload):
        brushes, objects = map(_ids, payload.split())
        try:
            if not 1 <= len(brushes) + len(objects) <= ITEM_LIMIT:
                raise ValueError("Select between 1 and 2048 clipboard items")
            data = _records(self.doc, brushes, objects)
            _decode(data)
            if len(json.dumps(data, allow_nan=False).encode('utf-8')) > LIMIT:
                raise ValueError("Clipboard selection is too large")
            write_state(state_path("clipboard.json"), data)
        except (KeyError, OSError, ValueError, TypeError, IndexError) as error:
            return ["status Copy failed: " + " ".join(str(error).splitlines())[:2048]]
        return [f"editor-notice Copied {len(data['items'])} items"]

    def _paste_clipboard(self, position, *, surface_snap=False):
        try:
            centre, records = _decode(read_state(state_path("clipboard.json"), LIMIT))
            clip = LtaDocument(_append(_EMPTY, records, 1))
            names = {label.casefold() for _, label, *_ in self.doc.outliner()}
            names.update(actor.name.casefold() for actor in self.doc.objects())
            textures = {path.casefold() for path in self.doc.texture_paths()}
            missing = set()
            local_classes = {actor.class_name.casefold() for actor in self.doc.objects()}
            objects = clip.objects()
            if any(actor.class_name.casefold() not in local_classes or actor.class_name.casefold() == "proptype"
                   for actor in objects):
                self._placement_catalog()
            for actor in objects:
                if not self._placeable(actor) or len(actor.position) != 3 or len(actor.rotation) != 3 or any(
                    not isfinite(value) or abs(value) > 1e7 for value in (*actor.position, *actor.rotation)
                ):
                    raise ValueError("Invalid clipboard object properties")
                key = actor.class_name.casefold()
                if key == "proptype":
                    local = [candidate for candidate in self.doc.objects() if candidate.class_name.casefold() == key]
                    fallback = [candidate for _, candidate in (self._fallback_templates or {}).get(key, ())]
                    def identity(candidate):
                        subtype = candidate.properties.get('Type')
                        model = self._preset_model(candidate)
                        return str(PureWindowsPath(model)).casefold(), str(subtype.value).casefold() if subtype else ''
                    if not any(identity(candidate) == identity(actor) for candidate in local or fallback):
                        missing.add(f"{actor.class_name}: {self._preset_model(actor)}")
                elif key not in local_classes and key not in (self._fallback_templates or {}):
                    missing.add(actor.class_name)
            for brush in clip.brushes():
                geometry = clip._brushes[brush.id][1]
                for path in (*geometry.textures, *clip.primary_textures(brush.id)):
                    if path.casefold() != 'default' and str(PureWindowsPath(path)).casefold() not in textures:
                        missing.add(path)
            if missing:
                raise ValueError("Missing target assets: " + ", ".join(sorted(missing)[:5]))
            unknown_models = set()
            if surface_snap:
                bottoms = []
                for actor in objects:
                    bottom, unknown = self._placement_bottom(actor, actor.rotation)
                    if unknown is not None:
                        unknown_models.add(unknown)
                    elif bottom is not None:
                        bottoms.append(actor.position[1] + bottom)
                if bottoms:
                    bottoms.extend(clip.bounds(brush.id)[1][0] for brush in clip.brushes())
                    centre = (centre[0], min(bottoms), centre[2])
            delta = tuple(a - b for a, b in zip(position, centre))
            before = self.doc.to_bytes()
            first = max(self.doc.max_node_id + 1, self._next_node_id)
            if first + len(records) - 1 > 0xffffffff:
                raise ValueError("No higher node ID available")
            adjusted = []
            brushes, actors = [], []
            for index, (node, prop, poly) in enumerate(records, 1):
                if poly:
                    name = clip.brush(index).name
                    brushes.append(first + index - 1)
                else:
                    actor = clip.object(index)
                    name = actor.name or actor.class_name
                    actors.append(first + index - 1)
                stem = name + "_copy"
                name, suffix = stem, 2
                while name.casefold() in names:
                    name = f"{stem}{suffix}"
                    suffix += 1
                names.add(name.casefold())
                spans = property_spans(prop, 0, len(prop))
                changes = []
                if "Name" in spans:
                    changes.extend(property_value_changes(spans["Name"], property_tokens("string", name)))
                else:
                    if not poly:
                        raise ValueError("Clipboard object has no Name")
                    at = prop.index(b"(", 1)
                    quoted, = property_tokens("string", name)
                    changes.append((at + 1, at + 1, b'(string "Name" () (data ' + quoted + b')) '))
                if not poly:
                    point = tuple(a + b for a, b in zip(actor.position, delta))
                    if len(point) != 3 or any(not isfinite(value) or abs(value) > 1e7 for value in point):
                        raise ValueError("Clipboard object position is outside world bounds")
                    changes.extend(property_value_changes(spans["Pos"], property_tokens("vector", point)))
                adjusted.append((node, splice(prop, changes), poly))
            result = LtaDocument(_append(before, adjusted, first), texture_root=self.doc._texture_root)
            for brush in brushes:
                result.translate_brush(brush, delta)
                if any(abs(value) > 1e7 for point in result.bounds(brush) for value in point):
                    raise ValueError("Clipboard brush is outside world bounds")
            after = result.to_bytes()
            if actors:
                prior = _SourceBytes(before)
                issues = object_property_problems(_SourceBytes(self._verified_object_source), prior)
                if issues:
                    raise ValueError(issues[0])
                templates = object_properties(_SourceBytes(clip.to_bytes()))
                issues = object_property_problems(
                    prior, _SourceBytes(after), added=actors,
                    templates={node: templates[node - first + 1] for node in actors},
                    allowed={node: {"Name", "Pos"} for node in actors})
                if issues:
                    raise ValueError(issues[0])
            self._replace_document(after)
        except (KeyError, OSError, ValueError, TypeError, IndexError, OverflowError, RecursionError) as error:
            return ["status Paste failed: " + " ".join(str(error).splitlines())[:2048]]
        self._next_node_id = first + len(records)
        if actors:
            self._verified_object_source = after
        replies = self._record_structure(before, after, tuple(brushes), actors=tuple(actors))
        notices = [line for model in sorted(unknown_models) for line in self._placement_notice(model)]
        return [*replies, *self._object_list(), "selection-objects " + " ".join(map(str, actors)),
                *dict.fromkeys(notices)]

