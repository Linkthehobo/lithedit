from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from handover_source import read_world
from lta_edit import LtaDocument


@pytest.fixture(params=["compact", "dedit"])
def room(request):
    return ROOT / "tests" / "fixtures" / f"lta_room_{request.param}.lta"


def test_round_trip_is_byte_identical(room):
    assert LtaDocument.load(room).to_bytes() == room.read_bytes()


def test_move_changes_only_that_brush(room, tmp_path):
    original = room.read_bytes()
    doc = LtaDocument.load(room)
    floor, wall, ramp = doc.brushes()
    doc.move_brush(floor.id, 16)
    assert doc.brushes()[1:] == [wall, ramp]

    # Build expected bytes independently from the fixture's known floor layout.
    first, rest = re.split(rb"(?=\(\s*polyhedron\s)", original, maxsplit=2)[1:]
    fixed = "dedit" in room.name

    def shifted(match):
        new_y = float(match[2]) + 16
        value = f"{new_y:.6f}" if fixed else f"{new_y:g}"
        return match[1] + value.encode()

    expected, points = re.subn(rb"(\(-?\d+(?:\.\d+)? )(-?\d+(?:\.\d+)?)(?= -?\d+(?:\.\d+)? 255)",
                               shifted, first)
    expected, origins = re.subn(rb"(\(textureinfo \(-?\d+(?:\.\d+)? )(-?\d+(?:\.\d+)?)",
                                shifted, expected)
    assert (points, origins) == (8, 6)
    prefix_length = len(original) - len(first) - len(rest)
    assert doc.to_bytes() == original[:prefix_length] + expected + rest

    edited = tmp_path / room.name
    edited.write_bytes(doc.to_bytes())
    _, old_brushes = read_world(room)
    _, new_brushes = read_world(edited)
    assert new_brushes["Wall"] == old_brushes["Wall"]
    assert new_brushes["Ramp"] == old_brushes["Ramp"]
    assert new_brushes["Floor"][0].bounds == ((-64, 0, -64), (64, 16, 64))


def test_texture_origin_moves_with_points(room):
    doc = LtaDocument.load(room)
    floor = doc.brushes()[0]
    doc.move_brush(floor.id, 16)
    origins = re.findall(rb"\(textureinfo \(0 ([\d.]+) 0\)", doc.to_bytes())
    assert list(map(float, origins[:6])) == [16] * 6
    assert set(map(float, origins[6:])) == {0}


def test_real_map_round_trip():
    path = ROOT / "dedit_project" / "Worlds" / "fomr" / "TrainingCenter.lta"
    if not path.is_file():
        pytest.skip("TrainingCenter is unavailable")
    assert LtaDocument.load(path).to_bytes() == path.read_bytes()

def test_rotate_texture_and_planes(room):
    doc = LtaDocument.load(room)
    brush = doc.brushes()[0].id
    original = doc.preview(brush, 100)
    properties = doc.details(brush)
    pivot = (0, -8, 0)
    for _ in range(4):
        doc.rotate_brush(brush, "Y", 90, pivot)
        for (_, *vertices), (_, *expected) in zip(doc.preview(brush, 100), original):
            for vertex, before in zip(vertices, expected):
                assert vertex[3:] == pytest.approx(before[3:])
    assert doc.details(brush) == properties
    for (_, *vertices), (_, *expected) in zip(doc.preview(brush, 100), original):
        for vertex, before in zip(vertices, expected):
            assert vertex == pytest.approx(before, abs=1e-8)


def test_scale_tiles_texture(room):
    doc = LtaDocument.load(room)
    brush = doc.brushes()[0].id
    before = doc.preview(brush, 100)[0][1:3]
    doc.scale_brush(brush, "X", 2, (0, -8, 0))
    after = doc.preview(brush, 100)[0][1:3]
    assert doc.bounds(brush)[0] == (-128, 128)
    assert after[1][3] - after[0][3] == 2 * (before[1][3] - before[0][3])


@pytest.mark.parametrize("operation", ["rotate", "scale"])
def test_transformed_planes_and_texture_axes(room, operation):
    import math

    doc = LtaDocument.load(room)
    brush = doc.brushes()[0].id
    geometry = doc._brushes[brush][1]
    lengths = [math.hypot(*doc._vector(brush, axis)) for axis in geometry.texture_vectors]
    if operation == "rotate":
        doc.rotate_brush(brush, "Z", 15, (0, -8, 0))
    else:
        doc.rotate_brush(brush, "Z", 15, (0, -8, 0))
        doc.scale_brush(brush, "X", 1.5, (0, -8, 0))
    saved = LtaDocument(doc.to_bytes())
    geometry = saved._brushes[brush][1]
    assert [math.hypot(*saved._vector(brush, axis)) for axis in geometry.texture_vectors] == pytest.approx(lengths)
    for face, (coords, distance, _) in zip(geometry.faces, geometry.planes):
        normal = saved._vector(brush, coords)
        assert math.hypot(*normal) == pytest.approx(1)
        for vertex in face:
            projection = sum(a * b for a, b in zip(normal, geometry.points[vertex]))
            assert projection == pytest.approx(distance.value, abs=0.0001)

def test_outliner_lists_grouped_and_unnamed_brushes(room):
    from edit_session import EditSession

    source = room.read_bytes().replace(b'"Wall"', b'""')
    source = re.sub(
        rb'\(worldnode \(type brush\)',
        b'(worldnode (type null) (nodeid 999) (label "Group") (childlist ((worldnode (type brush)',
        source, count=1,
    )
    source = re.sub(rb'(\(propid 1\)\)\))', rb'\1)))', source, count=1)
    doc = LtaDocument(source)
    rows = doc.outliner()
    assert rows[0][3] == ((999, "Group"),)
    assert any(name == f"Brush #{brush_id}" for brush_id, name, _, _ in rows)
    session = EditSession(doc)
    messages = session.handle("list-brushes")
    assert messages[0] == "brush-list 3"
    assert messages[1] == "brush-row g g999 - 47726f7570 -"
    assert messages[2].startswith(f"brush-row b {rows[0][0]} g999 ")
    assert messages[-1] == "brush-list-end"
    assert all(len(line.encode("utf-8")) <= 4096 for line in messages)
    assert session.handle(f"select-brush {rows[0][0]}")[0].startswith(f"select {rows[0][0]} ")


def test_duplicate_stays_in_group_and_does_not_reuse_id():
    from edit_session import EditSession

    source = (Path(__file__).parent / "fixtures/lta_room_compact.lta").read_bytes()
    source = source.replace(
        b'(worldnode (type brush) (brushindex 0)',
        b'(worldnode (type null) (nodeid 999) (label "Group") (childlist'
        b' ((worldnode (type brush) (brushindex 0)', 1,
    ).replace(b'(propid 1)))', b'(propid 1))))))', 1)
    session = EditSession(LtaDocument(source))
    session.handle("select-brush 2")
    session.handle("duplicate")
    first_id = session.selected
    assert first_id == 1000
    assert (first_id, "Floor_copy", "Normal", ((999, "Group"),)) in session.doc.outliner()
    session.handle("delete")
    session.handle("select-brush 2")
    session.handle("duplicate")
    assert session.selected > first_id


def test_object_properties_patch_only_the_existing_value(room):
    source = room.read_bytes().replace(b"(type brush) (brushindex 0)",
                                       b"(type object)", 1)
    source = source.replace(b'(name "Brush") (propid 1)',
                            b'(name "GameStartPoint") (propid 1)', 1)
    source = source.replace(b'(string "Name" () (data "Floor"))',
                            b'(string "Name" () (data "Floor")) '
                            b'(vector "Pos" (distance) (data (vector (1  2  3)))) '
                            b'(rotation "Rotation" () (data (eulerangles (0 0 0)))) '
                            b'(opaque "Unknown" (hidden) (data (nested "payload")))', 1)
    doc = LtaDocument(source)
    (actor,) = doc.objects()
    assert (actor.id, actor.class_name, actor.name) == (2, "GameStartPoint", "Floor")
    assert actor.position == (1, 2, 3)
    assert actor.rotation == (0, 0, 0)
    assert actor.properties["Unknown"].kind == "opaque"
    assert actor.properties["Unknown"].flags == ("hidden",)
    with pytest.raises(ValueError):
        doc.set_object_property(actor.id, "Visible", 2)
    assert doc.to_bytes() == source
    doc.set_object_property(actor.id, "Pos", (1, 18, 3))
    assert doc.to_bytes() == source.replace(b"1  2  3", b"1  18  3", 1)
    assert doc.objects()[0].position == (1, 18, 3)
    doc.set_object_property(actor.id, "Pos", (1, 2, 3))
    assert doc.to_bytes() == source


def test_duplicate_delete_preserves_original_object(room):
    source = room.read_bytes().replace(b"(type brush) (brushindex 0)",
                                       b"(type object)", 1)
    doc = LtaDocument(source)
    (actor,) = doc.objects()
    copied, copy_id = doc.duplicate_object(actor.id)
    assert copy_id > doc.max_node_id
    after = LtaDocument(copied)
    original, copy = after.objects()
    assert original == actor
    assert copy.name == "Floor_copy"
    assert {k: v for k, v in copy.properties.items() if k != "Name"} == {
        k: v for k, v in actor.properties.items() if k != "Name"
    }
    assert LtaDocument(after.delete_object(copy_id)).objects() == [actor]
