import re
from pathlib import Path
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from edit_session import EditSession
from lta_edit import LtaDocument

ROOM = ROOT / "tests" / "fixtures" / "lta_room_compact.lta"
FLOOR_RAY = "ray 0 80 -32 0 -1 0"


@pytest.fixture
def session():
    return EditSession(LtaDocument.load(ROOM))


def floor_top(doc):
    return max(point[1] for edge in doc.brushes()[0].edges for point in edge)


def test_ray_selects_floor(session):
    selection, outline = session.handle(FLOOR_RAY)
    assert selection == "select 2 Floor"
    assert outline.startswith("outline 12 ")
    assert len(outline.split()) == 2 + 12 * 6
    assert session.selected == 2


def test_ray_miss_selects_none(session):
    session.handle(FLOOR_RAY)
    assert session.handle("ray 0 80 -32 0 1 0") == ["select none"]
    assert session.selected is None


def test_select_clear(session):
    session.handle(FLOOR_RAY)
    assert session.handle("select-clear") == ["select none"]
    assert session.selected is None


def test_move_without_selection_is_noop(session):
    (status,) = session.handle("move +1")
    assert status.startswith("status ")
    assert not session.dirty
    assert session.doc.to_bytes() == ROOM.read_bytes()


def test_move_undo_redo(session):
    session.handle(FLOOR_RAY)
    session.handle("move +1")
    session.handle("move +1")
    session.handle("undo")
    assert floor_top(session.doc) == 16
    session.handle("redo")
    assert floor_top(session.doc) == 32
    assert session.dirty
    session.handle("undo")
    session.handle("undo")
    assert not session.dirty
    assert session.doc.to_bytes() == ROOM.read_bytes()


def test_undo_survives_reload(session, tmp_path):
    session.handle(FLOOR_RAY)
    session.handle("move +1")
    path = tmp_path / "saved.lta"
    path.write_bytes(session.doc.to_bytes())
    state = json.loads(json.dumps(session.snapshot()))
    restored = EditSession.restore(LtaDocument.load(path), state)
    assert not restored.dirty
    restored.handle("undo")
    assert floor_top(restored.doc) == 0
    assert restored.dirty
    restored.handle("redo")
    assert not restored.dirty


def test_step_cycles_and_clamps(session):
    for step in (32, 64):
        assert session.handle("step +") == [f"step {step}"]
    session.handle(FLOOR_RAY)
    session.handle("move +1")
    assert floor_top(session.doc) == 64
    for step in (128, 256, 256):
        assert session.handle("step +") == [f"step {step}"]
    for step in (128, 64, 32, 16, 8, 4, 2, 1, 1):
        assert session.handle("step -") == [f"step {step}"]


def test_focus_reports_selection_centre(session):
    session.handle(FLOOR_RAY)
    (message,) = session.handle("focus")
    command, *values = message.split()
    assert command == "focus"
    x, y, z, radius = map(float, values)
    assert (x, y, z) == (0, -8, 0)
    assert radius == pytest.approx((64**2 + 8**2 + 64**2)**0.5)


def test_set_centre_snaps_xyz_as_one_edit(session):
    session.handle(FLOOR_RAY)
    assert session.handle("step 32") == ["step 32"]
    assert session.handle("step 3") == ["status invalid grid step"]
    session.handle("set-centre 29 -31 53")
    assert session.handle("focus")[0].split()[1:4] == ["32", "-32", "64"]
    assert session.dirty
    session.handle("undo")
    assert session.doc.to_bytes() == ROOM.read_bytes()
    session.handle("redo")
    assert session.handle("focus")[0].split()[1:4] == ["32", "-32", "64"]


def test_details_and_invalid_centre(session):
    assert session.handle("details") == ["details none"]
    session.handle(FLOOR_RAY)
    details = session.handle("details")
    assert details[0] == "details 0 -8 0 128 16 128"
    assert 'type "Normal"' in details
    assert 'lighting "Lightmap"' in details
    assert any(line.startswith("texture ") for line in details)
    assert session.handle("set-centre nan 0 0") == ["status invalid brush centre"]
    assert not session.dirty

def test_preview_uses_dedit_texel_projection_and_follows_history():
    source = ROOM.read_bytes().replace(
        b'(textureinfo (0 0 0) (1 0 0) (0 1 0)',
        b'(textureinfo (4 2 -8) (2 0 0) (0 -3 1)', 1)
    session = EditSession(LtaDocument(source))
    session.handle(FLOOR_RAY)
    assert session.handle("preview") == ["preview none"]
    session.handle("move +1")
    header, triangle, *_ = session.handle("preview")
    assert header == "preview 12 0 16 0"
    assert triangle.split()[:2] == ['preview-triangle', '"LithEditRoom.dtx"']
    # First point (-64, 0, -64), relative to O, is (-68, -2, -56).
    assert tuple(map(float, triangle.split()[2:7])) == (-64, 16, -64, -136, -50)
    session.handle("undo")
    assert session.handle("preview") == ["preview none"]
    session.handle("redo")
    assert session.handle("preview")[1] == triangle


def test_translate_snaps_delta_as_one_edit(session):
    session.handle(FLOOR_RAY)
    assert session._preview(include_baked=True)[0].split()[2:] == ["0", "0", "0"]
    assert session.handle("translate 7 -7 0") == []
    assert not session.dirty
    assert session.handle("translate nan 0 0") == ["status invalid translation"]
    session.handle("translate 24 -8 15")
    assert session.handle("focus")[0].split()[1:4] == ["32", "-24", "16"]
    session.handle("undo")
    assert session.doc.to_bytes() == ROOM.read_bytes()
    session.handle("redo")
    assert session.handle("focus")[0].split()[1:4] == ["32", "-24", "16"]


@pytest.mark.parametrize("command", ["rotate Z 14", "scale X 159", "scale uniform 160"])
def test_transforms_restore_exact_tokens_across_reload(session, command):
    session.handle(FLOOR_RAY)
    original = session.doc.to_bytes()
    assert session.handle(command)[0].startswith("outline ")
    edited = session.doc.to_bytes()
    assert edited != original
    assert session._preview(include_baked=True)[0].endswith(" ghost")
    session.handle("undo")
    assert session.doc.to_bytes() == original
    session.handle("redo")
    assert session.doc.to_bytes() == edited
    restored = EditSession.restore(
        LtaDocument(edited), json.loads(json.dumps(session.snapshot())))
    restored.handle("undo")
    assert restored.doc.to_bytes() == original
    restored.handle("redo")
    assert restored.doc.to_bytes() == edited
    assert not restored.dirty


def test_scale_snap_and_minimum(session):
    session.handle(FLOOR_RAY)
    session.handle("scale X 1")
    assert session.doc.bounds(2)[0] == (-8, 8)
    session.handle("undo")
    session.handle("scale X 159")
    assert session.doc.bounds(2)[0] == (-80, 80)
    assert session.handle("scale X -1") == ["status invalid scale"]
    session.handle("undo")
    session.handle("scale uniform 1")
    assert not session.dirty

@pytest.mark.parametrize("layout", ["compact", "dedit"])
@pytest.mark.parametrize("face", [None, 0])
def test_set_texture_round_trip(layout, face, tmp_path):
    path = tmp_path / "Tex" / "New Tile.dtx"
    path.parent.mkdir()
    path.touch()
    source = ROOM.with_name(f"lta_room_{layout}.lta").read_bytes()
    doc = LtaDocument(source, texture_root=tmp_path)
    before = doc.brush_state(2)
    projection = doc.preview(2, 100)
    for invalid in [str(path), "Tex/../New Tile.dtx", "Tex/gone.dtx"]:
        with pytest.raises(ValueError):
            doc.set_texture(2, face, invalid)
    assert doc.to_bytes() == source
    assert doc.set_texture(2, face, "tex/new tile.dtx")
    saved = doc.to_bytes()
    result = LtaDocument(saved).preview(2, 100)
    assert [t[1:] for t in result] == [t[1:] for t in projection]
    assert [t[0] for t in result].count(r"Tex\New Tile.dtx") == (len(result) if face is None else 2)
    doc.restore_brush(2, before)
    assert doc.to_bytes() == source

def test_face_texture_command_and_history(tmp_path):
    texture = tmp_path / "Tex" / "Tile.dtx"
    texture.parent.mkdir()
    texture.touch()
    session = EditSession(LtaDocument(ROOM.read_bytes(), texture_root=tmp_path))
    assert session.handle("list-textures") == [
        "texture-list 1", 'texture-row "Tex\\\\Tile.dtx"', "texture-list-end"]
    assert session.handle("face-ray" + FLOOR_RAY[3:])[0] == "select 2 Floor"
    assert session.selected_face is not None
    assert session.handle("set-texture face \n") == ["status unknown editor command"]
    assert session.handle('set-texture face "Tex\\\\Tile.dtx"')[0].startswith("outline 4 ")
    assert session._details()[-1] == 'face-texture "Tex\\\\Tile.dtx"'
    assert session._preview(include_baked=True)[0].endswith(" material")
    changed = session.doc.to_bytes()
    session.handle("undo")
    assert session.doc.to_bytes() == ROOM.read_bytes()
    session.handle("redo")
    assert session.doc.to_bytes() == changed

@pytest.mark.parametrize("layout", ["compact", "dedit"])
def test_snap_floor_exact_contact_and_undo(layout):
    doc = LtaDocument.load(ROOM.with_name(f"lta_room_{layout}.lta"))
    doc.move_brush(2, -2.5)
    doc.move_brush(3, 11)
    before = doc.to_bytes()
    session = EditSession(doc)
    session.handle("select-brush 3")
    session.handle("snap-floor")
    assert doc.bounds(3)[1][0] == -2.5
    session.handle("undo")
    assert doc.to_bytes() == before
    session.handle("redo")
    assert doc.bounds(3)[1][0] == -2.5


def test_snap_floor_without_hit(session):
    session.handle("select-brush 2")
    assert session.handle("snap-floor") == ["status no floor below selected brush"]
    assert not session.dirty

@pytest.mark.parametrize("layout", ["compact", "dedit"])
def test_duplicate_delete_and_exact_history(layout):
    before = ROOM.with_name(f"lta_room_{layout}.lta").read_bytes()
    session = EditSession(LtaDocument(before))
    session.handle("select-brush 2")
    session.handle("duplicate 16 0 0")
    copy = session.selected
    assert copy not in {1, 2, 3, 4}
    assert session.doc.bounds(copy)[0][0] == session.doc.bounds(2)[0][0] + 16
    assert session.doc.outliner()[-1][0] == 4
    duplicated = session.doc.to_bytes()
    session.handle("delete")
    assert not session.doc.has_brush(copy)
    session.handle("undo")
    assert session.doc.to_bytes() == duplicated
    session.handle("undo")
    assert session.doc.to_bytes() == before
    session.handle("redo")
    assert session.doc.to_bytes() == duplicated

def test_delete_refuses_node_id_reference(session):
    source = ROOM.read_bytes().replace(b'(versioncode 2)', b'(versioncode 2) (targetnodeid 2)')
    session = EditSession(LtaDocument(source))
    session.handle("select-brush 2")
    assert session.handle("delete") == ["status Brush is referenced by node ID"]
    assert session.doc.to_bytes() == source


def test_structural_history_survives_json_restart(session):
    session.handle("select-brush 2")
    session.handle("duplicate")
    duplicate = session.selected
    saved = session.doc.to_bytes()
    restored = EditSession.restore(LtaDocument(saved), json.loads(json.dumps(session.snapshot())))
    restored.handle("undo")
    assert restored.selected == 2
    assert restored.doc.to_bytes() == ROOM.read_bytes()
    restored.handle("redo")
    assert restored.selected == duplicate
    assert restored.doc.to_bytes() == saved


def test_save_after_delete_clears_selection(session, monkeypatch):
    session.target = ROOM
    session.base = ROOT / "dedit_project/Worlds/fomr/TrainingCenter.lta"
    monkeypatch.setattr(session, "save", lambda target, base, compile: ["status saved"])
    session.handle("select-brush 2")
    session.handle("delete")
    assert session.selected is None
    assert session.handle("save") == ["status saved"]


@pytest.mark.parametrize("layout", ["compact", "dedit"])
def test_add_box_geometry_and_exact_undo(layout, tmp_path):
    from collections import Counter
    from edit_session import cross, dot, subtract

    source = (ROOM.parent / f"lta_room_{layout}.lta").read_bytes()
    (tmp_path / "Tex").mkdir()
    (tmp_path / "Tex" / "Box.dtx").touch()
    session = EditSession(LtaDocument(source, texture_root=tmp_path))
    old_id = session.doc.max_node_id
    session.handle("add-box 0 80 -32 0 -1 0 32 32 32")
    assert session.selected > old_id
    box_id = session.selected
    saved = session.doc.to_bytes()
    reopened = LtaDocument(saved)
    assert reopened.to_bytes() == saved
    assert reopened.bounds(box_id)[1] == (0, 32)
    _, geometry = reopened._brushes[box_id]
    assert len(set(geometry.points)) == 8
    assert len(geometry.faces) == 6
    edges = Counter()
    for face, (normal, distance, _) in zip(geometry.faces, geometry.planes, strict=True):
        normal = tuple(axis.value for axis in normal)
        a, b, c = (geometry.points[index] for index in face[:3])
        assert dot(cross(subtract(b, a), subtract(c, a)), normal) > 0
        assert all(dot(point, normal) <= distance.value for point in geometry.points)
        assert all(dot(geometry.points[index], normal) == distance.value for index in face)
        edges.update(zip(face, face[1:] + face[:1]))
    assert len(edges) == 24
    assert all(count == edges[b, a] == 1 for (a, b), count in edges.items())
    assert set(reopened.primary_textures(box_id)) == {"Tex\\Box.dtx"}
    session.handle("undo")
    assert session.doc.to_bytes() == source
    session.handle("redo")
    assert session.doc.to_bytes() == saved


@pytest.mark.parametrize("layout", ["compact", "dedit"])
def test_box_rests_on_off_grid_floor(layout, tmp_path):
    source = ROOM.with_name(f"lta_room_{layout}.lta").read_bytes()
    (tmp_path / "Tex").mkdir()
    (tmp_path / "Tex" / "Box.dtx").touch()
    session = EditSession(LtaDocument(source, texture_root=tmp_path))
    session.handle("select-brush 2")
    session.handle("translate 0 16 0")
    session.handle("step 32")
    floor_top = session.doc.bounds(2)[1][1]
    assert floor_top == 16

    session.handle("add-box 3 80 -29 0 -1 0 32 32 32")

    box = LtaDocument(session.doc.to_bytes()).bounds(session.selected)
    assert box == [(0, 32), (floor_top, floor_top + 32), (-32, 0)]


@pytest.mark.parametrize("layout", ["compact", "dedit"])
def test_group_translation_is_one_exact_undo(layout):
    before = ROOM.with_name(f"lta_room_{layout}.lta").read_bytes()
    session = EditSession(LtaDocument(before))
    session.handle("select-group 2 3")
    session.handle("translate 0 16 0")
    assert session.doc.bounds(2)[1] == (0, 16)
    assert session.doc.bounds(3)[1] == (16, 80)
    session.handle("undo")
    assert session.doc.to_bytes() == before
    assert session.handle("undo") == ["status nothing to undo"]


def test_group_delete_rolls_back_when_one_brush_is_referenced():
    source = ROOM.read_bytes().replace(b"(header", b"(reference 3)(header", 1)
    session = EditSession(LtaDocument(source))
    session.handle("select-group 2 3")
    result = session.handle("delete")
    assert result == ["status Wall: Brush is referenced by node ID"]
    assert session.doc.to_bytes() == source
    assert session.handle("undo") == ["status nothing to undo"]


@pytest.mark.parametrize("command", ["rotate Y 90", "scale uniform 192", "set-centre 16 48 16",
                                     "duplicate", "delete"])
def test_group_commands_restore_source_and_selection(command):
    source = ROOM.read_bytes()
    session = EditSession(LtaDocument(source))
    session.handle("select-brush 2")
    session.handle("toggle-brush 3")
    assert session.group == (2, 3)
    assert session.handle("details")[0] == "details 0 24 0 128 80 128"
    session.handle(command)
    changed = session.doc.to_bytes()
    assert changed != source
    session.handle("undo")
    assert session.group == (2, 3)
    assert session.doc.to_bytes() == source
    session.handle("redo")
    assert session.doc.to_bytes() == changed
    session.handle("select-clear")
    assert not session.group and session.selected is None


def test_group_texture_uses_one_undo(tmp_path):
    texture = tmp_path / "Tex" / "Group.dtx"
    texture.parent.mkdir()
    texture.touch()
    source = ROOM.read_bytes()
    session = EditSession(LtaDocument(source, texture_root=tmp_path))
    session.handle("select-group 2 3")
    name = r"Tex\Group.dtx"
    session.handle("set-texture brush " + json.dumps(name))
    assert all(set(session.doc.primary_textures(brush)) == {name} for brush in (2, 3))
    session.handle("undo")
    assert session.doc.to_bytes() == source


def test_group_preview_limit_preserves_outline(session, monkeypatch):
    assert any(line.startswith("outline ") for line in session.handle("select-group 2 3"))

    def too_large(*args, **kwargs):
        raise ValueError("Brush is too large for textured preview")

    monkeypatch.setattr(session.doc, "preview", too_large)
    assert session._preview(include_baked=True) == [
        "preview none", "status Selection exceeds textured preview limits; showing outlines"
    ]


def test_object_edit_commands_undo_and_redo_byte_exactly():
    source = ROOM.read_bytes().replace(b"(type brush) (brushindex 0)",
                                      b"(type object)", 1)
    source = source.replace(b'(string "Name" () (data "Floor"))',
                            b'(string "Name" () (data "Floor")) '
                            b'(vector "Pos" () (data (vector (0 16 0)))) '
                            b'(rotation "Rotation" () (data (eulerangles (0 0 0))))', 1)
    session = EditSession(LtaDocument(source))
    session.handle("object-move 2 16 0 0")
    assert session.doc.objects()[0].position == (16, 16, 0)
    moved = session.doc.to_bytes()
    session.handle("object-rotate 2 0 90 0")
    assert session.doc.objects()[0].rotation[1] == pytest.approx(1.57079632679)
    session.handle('object-set 2 ["Visible",false]')
    assert session.doc.objects()[0].properties["Visible"].value == 0
    for _ in range(2):
        session.handle("undo")
    assert session.doc.to_bytes() == moved
    session.handle("undo")
    assert session.doc.to_bytes() == source
    session.handle("redo")
    assert session.doc.to_bytes() == moved


def test_object_catalog_reports_current_source_transforms():
    source = ROOM.read_bytes().replace(b"(type brush) (brushindex 0)", b"(type object)", 1)
    source = source.replace(b'(string "Name" () (data "Floor"))',
                            b'(string "Name" () (data "Floor")) '
                            b'(vector "Pos" () (data (vector (0 16 0))))', 1)
    session = EditSession(LtaDocument(source))
    session.handle("object-move 2 16 0 0")
    start, row, *metadata, end = session.handle("list-objects")
    assert metadata == ["object-subtype 2 4e6f726d616c"]
    assert (start, end) == ("object-list 1", "object-list-end")
    command, actor_id, label, actor_class, *position = row.split()
    assert (command, actor_id) == ("object-row", "2")
    assert bytes.fromhex(label).decode() == "Floor"
    assert bytes.fromhex(actor_class).decode() == session.doc.object(2).class_name
    assert list(map(float, position)) == [16, 16, 0]

def test_object_move_reports_live_transform_with_pre_edit_identity():
    source = ROOM.read_bytes().replace(b"(type brush) (brushindex 0)", b"(type object)", 1)
    source = source.replace(b'(string "Name" () (data "Floor"))',
                            b'(string "Name" () (data "Floor")) '
                            b'(vector "Pos" () (data (vector (0 16 0))))', 1)
    session = EditSession(LtaDocument(source))
    result = session.handle("object-move 2 16 0 0")
    actor = session.doc.object(2)
    header, old_x, old_y, old_z, kind, new_x, new_y, new_z = result[0].rsplit(" ", 7)
    assert header == f"object-live 2 {actor.class_name.encode().hex()} 466c6f6f72"
    assert kind == "position"
    assert tuple(map(float, (old_x, old_y, old_z))) == (0, 16, 0)
    assert tuple(map(float, (new_x, new_y, new_z))) == (16, 16, 0)
    assert result[-1] == "object-list-end"
    assert session.handle("undo")[0].split()[-3:] == ["0.0", "16.0", "0.0"]


def test_mixed_selection_move_and_history():
    source = ROOM.read_bytes().replace(b"(type brush) (brushindex 0)", b"(type object)", 1)
    source = source.replace(b'(string "Name" () (data "Floor"))',
                            b'(string "Name" () (data "Floor")) '
                            b'(vector "Pos" () (data (vector (0 16 0))))', 1)
    session = EditSession(LtaDocument(source))
    session.handle("select-brush 3")
    bounds = session.doc.bounds(3)
    result = session.handle("object-selection-edit 2 translate 16 0 0")
    assert any(line.startswith("object-live 2 ") for line in result)
    assert session.doc.object(2).position == (16, 16, 0)
    assert session.doc.bounds(3)[0] == tuple(value + 16 for value in bounds[0])
    edited = session.doc.to_bytes()
    session.handle("undo")
    assert session.doc.to_bytes() == source
    assert session.handle("undo") == ["status nothing to undo"]
    session.handle("redo")
    assert session.doc.to_bytes() == edited


def test_unbaked_duplicate_cannot_move_original_live():
    source = ROOM.read_bytes().replace(b"(type brush) (brushindex 0)", b"(type object)", 1)
    source = source.replace(b'(string "Name" () (data "Floor"))',
                            b'(string "Name" () (data "Floor")) '
                            b'(vector "Pos" () (data (vector (0 16 0))))', 1)
    session = EditSession(LtaDocument(source))
    duplicated = session.handle("object-duplicate 2")
    copy = next(actor for actor in session.doc.objects() if actor.id != 2)
    assert duplicated[0] == f"object-copy 2 {copy.id}"
    replies = session.handle(f"object-move {copy.id} 16 0 0")
    assert replies[0] == "object-status Object edit applies on save"
    assert session.doc.object(2).position == (0, 16, 0)


def test_object_details_reports_source_properties():
    source = ROOM.read_bytes().replace(b"(type brush) (brushindex 0)", b"(type object)", 1)
    session = EditSession(LtaDocument(source))
    lines = session.handle("object-details 2")
    assert lines[0].startswith("object-details-start 2 ")
    assert "object-property string 4e616d65 466c6f6f72" in lines
    assert lines[-1] == "object-details-end"


def test_rotation_snap_and_invalid_property_commit():
    source = ROOM.read_bytes().replace(b"(type brush) (brushindex 0)", b"(type object)", 1)
    source = source.replace(b'(string "Name" () (data "Floor"))',
                            b'(string "Name" () (data "Floor")) '
                            b'(vector "Pos" () (data (vector (0 16 0)))) '
                            b'(rotation "Rotation" () (data (eulerangles (0 0 0))))', 1)
    session = EditSession(LtaDocument(source))
    bad = session.handle(r'object-set 2 ["Name","bad\"name"]')
    assert any(line.startswith("object-field-error Invalid value") for line in bad)
    assert session.doc.to_bytes() == source
    assert not session._undo
    session.handle("rotation-snap 45")
    session.handle("object-selection-edit 2 rotate Y 32")
    assert session.doc.object(2).rotation[1] == pytest.approx(0.78539816339)
    session.handle("undo")
    assert session.doc.to_bytes() == source


def placement_fixture(fixture, cls=b"GameStartPoint"):
    source = (ROOM.parent / fixture).read_bytes().replace(b'(name "Brush")',
                                                         b'(name "' + cls + b'")', 1)
    source = re.sub(rb"\(\s*type brush\s*\)\s*\(\s*brushindex 0\s*\)", b"(type object)", source, count=1)
    source = source.replace(b'(string "Name" () (data "Floor"))',
                            b'(string "Name" () (data "Floor")) '
                            b'(vector "Pos" () (data (vector (0 16 0)))) '
                            b'(rotation "Rotation" () (data (eulerangles (0 0 0))))', 1)
    return source


@pytest.mark.parametrize("fixture", ["lta_room_compact.lta", "lta_room_dedit.lta"])
def test_place_object_round_trip_and_exact_undo(fixture):
    source = placement_fixture(fixture)
    session = EditSession(LtaDocument(source))
    template, = session.doc.objects()
    placed = session.place_object((None, template.id), (32, 19, -16), (0, 1, 0))
    result = session.doc.to_bytes()
    actor = LtaDocument(result).object(placed)
    assert actor.id > template.id
    assert actor.name.casefold() != template.name.casefold()
    assert actor.class_name == template.class_name
    assert actor.position == (32, 19, -16)
    assert actor.rotation == (0, 1, 0)
    changed = {"Name", "Pos", "Rotation"}
    assert {key: value for key, value in actor.properties.items() if key not in changed} == {
        key: value for key, value in template.properties.items() if key not in changed
    }
    second = session.place_object((None, template.id), (32, 19, -16), (0, 1, 0))
    assert session.doc.object(second).name.casefold() != actor.name.casefold()
    session.handle("undo")
    assert session.doc.to_bytes() == result
    session.handle("undo")
    assert session.doc.to_bytes() == source
    session.handle("redo")
    assert session.doc.to_bytes() == result


def test_placement_catalog_prefers_local_class_and_deduplicates_models(monkeypatch, tmp_path):
    import edit_config

    converted = tmp_path / "dedit_project/Worlds/fomr"
    converted.mkdir(parents=True)
    source = placement_fixture(ROOM.name, b"PropType")
    source = source.replace(b'(string "Type"', b'(string "Filename" (filename) (data "chair.ltb")) (string "Type"', 1)
    (converted / "Z.lta").write_bytes(source.replace(b"chair.ltb", b"desk.ltb"))
    (converted / "A.lta").write_bytes(source)
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)

    missing_rotation = source.replace(b'(rotation "Rotation" () (data (eulerangles (0 0 0))))', b'')
    incompatible = EditSession(LtaDocument(missing_rotation))
    assert incompatible.handle("list-placement") == ["placement-list", "placement-list-end"]

    session = EditSession(LtaDocument(ROOM.read_bytes()))
    rows = session.handle("list-placement")
    assert rows[1] == "placement-row 1 50726f7054797065 63686169722e6c7462 41"
    new_id = session.place_object(("A", 2), (16, 20, 32), (0, 0, 0))
    assert session.doc.object(new_id).properties["Filename"].value == "chair.ltb"
    assert session.handle("list-placement")[1].endswith(" -")
    session.place_object((None, new_id), (32, 20, 32), (0, 0, 0))
    assert len(session.handle("list-placement")) == 3

    before = session.doc.to_bytes()
    assert session.handle("object-place 1 0 10 0 0 1 0") == ["status Aim the viewport at a placement surface"]
    assert session.doc.to_bytes() == before


def test_ray_placement_snaps_xz_and_preserves_off_grid_surface_height(monkeypatch, tmp_path):
    import edit_config

    converted = tmp_path / "dedit_project/Worlds/fomr"
    converted.mkdir(parents=True)
    (converted / "A.lta").write_bytes(placement_fixture(ROOM.name))
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    session = EditSession(LtaDocument(ROOM.read_bytes()))
    session.handle("select-brush 2")
    session.handle("translate 0 16 0")
    session.handle("step 32")
    before = session.doc.to_bytes()
    session.handle("list-placement")
    replies = session.handle("object-place 1 3 80 -29 0 -1 0")
    new_id = int(next(line for line in replies if line.startswith("object-placed ")).split()[1])
    assert f"object-placed {new_id} 1" in replies
    assert session.doc.object(new_id).position == (0, 16, -32)
    assert any(line.startswith(f"placement-spawn {new_id} ") for line in replies)
    assert f"placement-remove {new_id}" in session.handle("undo")
    assert session.doc.to_bytes() == before


def test_placement_preview_reports_the_place_point_and_never_edits(monkeypatch, tmp_path):
    import edit_config

    converted = tmp_path / "dedit_project/Worlds/fomr"
    converted.mkdir(parents=True)
    (converted / "A.lta").write_bytes(placement_fixture(ROOM.name))
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    session = EditSession(LtaDocument(ROOM.read_bytes()))
    session.handle("select-brush 2")
    session.handle("translate 0 16 0")
    session.handle("step 32")

    class Models:
        presets = {}

        def resolve(self, actor):
            return r"viewport\models\bench.ltb", [r"viewport\skins\bench.dtx"], []

        def scale(self, actor):
            return 2.0

        def bounds(self, mesh):
            return None

    session.viewport_models = Models()
    session.handle("list-placement")
    before = session.doc.to_bytes()
    ghost, = session.handle("placement-preview 1 3 80 -29 0 -1 0")
    fields = ghost.split()
    assert fields[:2] == ["placement-ghost", "1"]
    # Same snapped point as object-place on this ray (see the test above).
    assert list(map(float, fields[2:5])) == [0, 16, -32]
    assert list(map(float, fields[8:11])) == [2, 2, 2]
    assert bytes.fromhex(fields[11]).decode() == r"viewport\models\bench.ltb"
    assert session.handle("placement-preview 1 100000 0 0 1 0 0") == ["placement-ghost-none"]
    assert session.handle("placement-preview 99 3 80 -29 0 -1 0") == ["placement-ghost-none"]
    model, = session.handle("placement-model 1")
    assert model.split()[:2] == ["placement-model", "1"]
    assert bytes.fromhex(model.split()[2]).decode() == r"viewport\models\bench.ltb"
    assert session.handle("placement-model 99") == ["placement-model-none 99"]
    Models.resolve = lambda self, actor: None
    session.handle("list-placement")
    assert session.handle("placement-preview 1 3 80 -29 0 -1 0") == ["placement-ghost-none"]
    assert session.handle("placement-model 1") == ["placement-model-none 1"]
    assert session.doc.to_bytes() == before


def test_placement_gate_rejects_changed_template_property(monkeypatch):
    session = EditSession(LtaDocument(placement_fixture(ROOM.name)))
    original = session.doc.place_object
    before = session.doc.to_bytes()

    def strip_property(*args):
        data, object_id = original(*args)
        head, copy = data.rsplit(b"(proplist", 1)
        return head + b"(proplist" + copy.replace(b'(bool "Visible" () (data 1))', b''), object_id

    monkeypatch.setattr(session.doc, "place_object", strip_property)
    with pytest.raises(ValueError, match="property set changed"):
        session.place_object((None, 2), (16, 20, 32), (0, 0, 0))
    assert session.doc.to_bytes() == before
    assert not session._undo

def test_dedit_translate_duplicate_undo_restores_texture_token_bytes():
    source = ROOM.with_name("lta_room_dedit.lta").read_bytes()
    session = EditSession(LtaDocument(source))
    brush_id = session.doc.brushes()[0].id
    session.handle(f"select-brush {brush_id}")
    session.handle("translate 16 0 0")
    session.handle("duplicate 16 0 0")
    session.handle("undo")
    session.handle("undo")
    assert session.doc.to_bytes() == source

def test_mixed_scale_with_actor_without_scale_is_atomic():
    source = placement_fixture("lta_room_compact.lta")
    session = EditSession(LtaDocument(source))
    actor, = session.doc.objects()
    brush = session.doc.brushes()[0].id
    session.handle(f"select-brush {brush}")
    document = session.doc
    before = session.snapshot()
    reply = session.handle(f"object-selection-edit {actor.id} scale uniform 1024 2")
    assert session.doc is document
    assert session.doc.to_bytes() == source
    assert session.snapshot() == before
    assert len(reply) == 1 and f"{actor.id}" in reply[0] and "no editable scale" in reply[0]

def test_texture_root_rejects_windows_junction(tmp_path):
    import subprocess

    project = tmp_path / "project"
    outside = tmp_path / "outside"
    project.mkdir()
    outside.mkdir()
    (outside / "escape.dtx").touch()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(project / "Tex"), str(outside)],
                   check=True, capture_output=True)
    doc = LtaDocument(ROOM.read_bytes(), texture_root=project)
    assert tuple(doc.texture_paths()) == ()
    with pytest.raises(ValueError):
        doc.set_texture(2, None, "Tex/escape.dtx")

@pytest.mark.parametrize("command", [
    "toggle-brush ²",
    "object-details " + "9" * 5000,
    "focus-position NaN 0 0",
    "focus-position inf 0 0",
    "list-validation extra",
    "list-validation " + "x" * (1024 * 1024),
])
def test_malformed_protocol_line_reports_status_and_keeps_session(session, command):
    reply = session.handle(command)
    assert reply and reply[0].startswith("status ")
    assert session.handle("step 16") == ["step 16"]

def test_object_property_rejects_junction_and_out_of_bounds_position(tmp_path, monkeypatch):
    import edit_config
    import subprocess

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    project = tmp_path / "dedit_project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(project / "Models"), str(outside)],
                   check=True, capture_output=True)
    source = placement_fixture("lta_room_compact.lta", b"PropType").replace(
        b'(string "Name" () (data "Floor"))',
        b'(string "Name" () (data "Floor")) (string "Filename" () (data "safe.abc"))', 1)
    session = EditSession(LtaDocument(source))
    actor, = session.doc.objects()
    assert "reparse point" in session.handle(f'object-set {actor.id} ["Filename", "Models/new.abc"]')[0]
    assert "world bounds" in session.handle(f'object-set {actor.id} ["Pos", [10000001, 0, 0]]')[0]
    assert session.doc.to_bytes() == source

def test_batch_actor_duplicate_preserves_each_property_list():
    source = placement_fixture("lta_room_compact.lta")
    doc = LtaDocument(source)
    first, = doc.objects()
    source, second_id = doc.duplicate_object(first.id)
    doc = LtaDocument(source)
    doc.set_object_property(first.id, "Name", "Zed")
    doc.set_object_property(second_id, "Name", "Alpha")
    source = doc.to_bytes()
    session = EditSession(LtaDocument(source))
    replies = session.handle(f"object-selection-edit {first.id},{second_id} duplicate")
    copies = {int(reply.split()[1]): int(reply.split()[2]) for reply in replies if reply.startswith("object-copy ")}
    assert session.doc.object(copies[first.id]).name == "Zed_copy"
    assert session.doc.object(copies[second_id]).name == "Alpha_copy"
    session.handle("undo")
    assert session.doc.to_bytes() == source


def test_objects_only_selection_translate_is_one_undo():
    doc = LtaDocument(placement_fixture("lta_room_compact.lta"))
    first, = doc.objects()
    source, second_id = doc.duplicate_object(first.id)
    doc = LtaDocument(source)
    doc.set_object_property(second_id, "Pos", [32, 16, 0])
    source = doc.to_bytes()
    session = EditSession(LtaDocument(source))

    session.handle(f"object-selection-edit {first.id},{second_id} translate 16 -32 48")

    assert session.doc.object(first.id).position == (16, -16, 48)
    assert session.doc.object(second_id).position == (48, -16, 48)
    session.handle("undo")
    assert session.doc.to_bytes() == source
    assert session.handle("undo") == ["status nothing to undo"]

def test_object_undo_and_redo_reuse_recent_documents_without_reparsing(monkeypatch):
    source = placement_fixture("lta_room_compact.lta")
    session = EditSession(LtaDocument(source))
    actor, = session.doc.objects()
    session.handle(f"object-selection-edit {actor.id} translate 16 0 0")
    moved = session.doc.to_bytes()
    session.handle(f"object-selection-edit {actor.id} duplicate 32 0 0")
    copied = session.doc.to_bytes()

    def no_parse(*_args, **_kwargs):
        raise AssertionError("undo reparsed the map")

    monkeypatch.setattr("edit_document.LtaDocument", no_parse)
    session.handle("undo")
    assert session.doc.to_bytes() == moved
    session.handle("undo")
    assert session.doc.to_bytes() == source
    session.handle("redo")
    session.handle("redo")
    assert session.doc.to_bytes() == copied


def test_reparse_reuses_geometry_only_when_its_bytes_are_unchanged(monkeypatch):
    import lta_edit

    source = placement_fixture("lta_room_compact.lta")
    doc = LtaDocument(source)
    actor, = doc.objects()
    copied, _ = doc.duplicate_object(actor.id)
    floor = doc.brushes()[0]
    doc.move_brush(floor.id, 16)
    moved = doc.to_bytes()

    for edited in (copied, moved):
        LtaDocument(source)  # Keeps the original geometry.
        lta_edit.structural_spans(source)
        warm = lta_edit.parse_with_geometry(edited), lta_edit.structural_spans(edited)
        monkeypatch.setattr(lta_edit, "_parsed_geometry", None)
        monkeypatch.setattr(lta_edit, "_spanned_geometry", None)
        assert warm == (lta_edit.parse_with_geometry(edited), lta_edit.structural_spans(edited))
    nodes = lta_edit.structural_spans(source)[0]
    childlists = [fields["childlist"] for _, end, fields in nodes.values() if "childlist" in fields]
    assert childlists and all(source[index + 1:].lstrip()[:1] == b")" for index in childlists)
    LtaDocument(source)
    assert LtaDocument(copied).to_bytes() == copied
    assert LtaDocument(moved).brushes()[0] != floor


def test_recent_document_changed_in_place_is_not_reused():
    layout = LtaDocument.load(ROOM)
    session = EditSession(layout)
    kept = session.doc
    session._remember_document(kept)
    brush = next(iter(kept._brushes))
    kept.translate_brush(brush, (16, 0, 0))
    assert session._recall_document(ROOM.read_bytes()) is None


def test_viewport_model_catalog_tracks_edits_and_undo():
    source = placement_fixture("lta_room_compact.lta").replace(
        b'(string "Name" () (data "Floor"))',
        b'(string "Name" () (data "Floor")) '
        b'(vector "Scale" () (data (vector (1 2 3))))', 1)
    session = EditSession(LtaDocument(source))
    actor, = session.doc.objects()

    class Models:
        presets = {}

        def resolve(self, actor):
            return r"viewport\models\bench.ltb", [r"viewport\skins\bench.dtx"], [r"viewport\rs\clear.ltb"]

        def scale(self, actor):
            return 2.0

    session.viewport_models = Models()

    def model_rows(replies):
        return [line.split()[1:] for line in replies if line.startswith("object-viewport-model ")]

    def models(command):
        return model_rows(session.handle(command))

    def pose_scale(replies):
        pose, = [line.split()[1:] for line in replies if line.startswith("object-pose ")]
        assert pose[0] == str(actor.id) and replies[-1] == "object-poses-end"
        return list(map(float, pose[-3:]))

    initial, = models("list-objects")
    # The preset multiplier (2.0) applies on top of the source Scale (1, 2, 3).
    assert initial[:4] == [str(actor.id), "2.0", "4.0", "6.0"]
    tokens = initial[4:]
    assert [bytes.fromhex(token).decode() if token != "|" else "|" for token in tokens] == [
        r"viewport\models\bench.ltb", r"viewport\skins\bench.dtx", "|", r"viewport\rs\clear.ltb"]
    # Transforms send a per-object pose instead of the whole model list.
    scaled = session.handle(f"object-selection-edit {actor.id} scale uniform 1 2")
    assert model_rows(scaled) == []
    assert pose_scale(scaled) == [4, 8, 12]
    assert pose_scale(session.handle("undo")) == [2, 4, 6]
    assert len(models(f"object-duplicate {actor.id}")) == 2
    assert models("undo") == [initial]
    assert models(f"object-delete {actor.id}") == []
    assert models("undo") == [initial]


def test_alt_drag_duplicates_objects_at_the_drag_offset():
    source = placement_fixture("lta_room_compact.lta")
    session = EditSession(LtaDocument(source))
    actor, = session.doc.objects()
    replies = session.handle(f"object-selection-edit {actor.id} duplicate 32 0 -16")
    copy_id = next(int(line.split()[2]) for line in replies if line.startswith("object-copy "))
    original = session.doc.object(actor.id).position
    assert session.doc.object(copy_id).position == (original[0] + 32, original[1], original[2] - 16)
    edited = session.doc.to_bytes()
    refused, = session.handle(f"object-selection-edit {actor.id} duplicate 1 nan 0")
    assert refused.startswith("status ") and session.doc.to_bytes() == edited
    session.handle("undo")
    assert session.doc.to_bytes() == source


def test_object_edit_copy_leaves_the_original_document_unchanged():
    source = placement_fixture("lta_room_compact.lta")
    doc = LtaDocument(source)
    actor, = doc.objects()
    clone = doc.object_edit_copy()
    clone.set_object_property(actor.id, "Pos", [64, 16, 0])
    assert doc.to_bytes() == source and doc.object(actor.id).position == actor.position
    assert clone.object(actor.id).position == (64, 16, 0)


def test_cached_source_parse_matches_and_still_rejects_non_worlds():
    from dataclasses import dataclass
    from handover_source import parse

    @dataclass
    class Text:
        data: str

        def read_text(self, *, encoding):
            return self.data

    world = Text('(world (header (a 1)) (nodes "x" 2.5))')
    first = parse(world)
    first.append("caller mutation")
    assert parse(world) == [("header", ("a", 1.0)), ("nodes", '"x"', 2.5)]
    with pytest.raises(ValueError, match="Expected a DEdit world"):
        parse(Text("(other (a 1))"))


def test_viewport_context_ray_selects_new_hit_and_retains_existing_selection(session):
    command = FLOOR_RAY.replace("ray", "context-ray", 1)
    assert session.handle(command)[0] == "context-clear-actors"
    assert session.selected == 2
    assert session.handle(command) == ["context-ready 2"]
    assert session.handle("context-ray 0 80 -32 0 1 0") == ["context-ready"]
    assert session.selected == 2
    assert session.handle("context-ray 0 80 -32 nan -1 0") == [
        "status malformed editor command: context-ray"]
    assert not session.dirty


def test_select_same_class_groups_brushes_by_type(session):
    session.handle(FLOOR_RAY)
    session.handle("duplicate")
    selection = session.handle("select-same-class brush 2")
    expected = tuple(node for node, _, kind, _ in session.doc.outliner() if kind == "Normal")
    assert len(expected) > 1
    assert selection[0] == "selection-objects"
    assert selection[2] == "selection-group " + " ".join(map(str, expected))
    assert session.group == expected
    assert len(session._undo) == 1


def test_select_same_class_filters_prop_models_and_clears_brush_selection():
    data = placement_fixture(ROOM.name, b"PropType").replace(
        b'(string "Name" () (data "Floor"))',
        b'(string "Name" () (data "Floor")) (string "Filename" () (data "Models/First.abc"))',
    )
    session = EditSession(LtaDocument(data))
    same = session.place_object((None, 2), (0, 32, 0), (0, 0, 0))
    other = session.place_object((None, 2), (0, 32, 0), (0, 0, 0))
    edited = session.doc.object_edit_copy()
    edited.set_object_property(other, "Filename", "Models/Second.abc")
    session = EditSession(LtaDocument(edited.to_bytes()))
    brush = session.doc.brushes()[0].id
    session.handle(f"select-brush {brush}")
    before = len(session._undo)
    assert session.handle("select-same-class object 2") == [
        "select none", f"selection-objects 2 {same}"]
    assert session.selected is None
    assert len(session._undo) == before
    assert session.handle("select-same-class object 999") == ["status unknown object"]


def test_brush_rename_uses_one_byte_exact_undo_step(session):
    session.handle(FLOOR_RAY)
    before = session.doc.to_bytes()
    session.handle('brush-rename 2 "Ground Floor"')
    assert session.doc.brush(2).name == "Ground Floor"
    assert session.doc.brush(2).edges == LtaDocument(before).brush(2).edges
    assert len(session._undo) == 1
    session.handle("undo")
    assert session.doc.to_bytes() == before
    session.handle("redo")
    assert session.doc.brush(2).name == "Ground Floor"


def test_brush_rename_rejects_duplicate_and_invalid_names(session):
    other = next(brush.name for brush in session.doc.brushes() if brush.id != 2)
    assert session.handle("brush-rename 2 " + json.dumps(other.swapcase())) == [
        "status Brush name is already in use"]
    assert session.handle("brush-rename 2 " + json.dumps('say "hello"'))[0].startswith("status ")
    assert not session.dirty
    assert not session._undo


@pytest.fixture
def bookmark_map(tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    return tmp_path / "Room.lta", tmp_path / "build/editor-state/Room.bookmarks.json"


def test_bookmarks_persist_per_map_without_editing_lta(bookmark_map):
    target, file = bookmark_map
    session = EditSession(LtaDocument.load(ROOM), target=target)
    assert session.handle("bookmark-jump 3") == ["editor-notice No bookmark 3"]
    assert session.handle("bookmark-set 3 1 -2 3 .5 -.25") == ["editor-notice Bookmark 3 set"]
    assert json.loads(file.read_text()) == {"3": [1, -2, 3, .5, -.25]}
    assert target.exists() is False
    assert not session.dirty and not session._undo
    reloaded = EditSession(LtaDocument.load(ROOM), target=target)
    assert reloaded.handle("bookmark-jump 3") == ["bookmark-pose 1 -2 3 0.5 -0.25"]
    assert reloaded.camera == (1, -2, 3, .5, -.25)
    other = EditSession(LtaDocument.load(ROOM), target=target.with_stem("Other"))
    assert other.handle("bookmark-jump 3") == ["editor-notice No bookmark 3"]


@pytest.mark.parametrize("data", [
    '{"3": [1,2,3,4,5], "10": [0,0,0,0,0]}',
    '{"3": [1,2,3,4,5], "4": [0,0,0,0,NaN]}',
    '{"3": [1,2,3,4,true]}',
    '{"3": [1,2,3,4]}',
    '{broken',
])
def test_invalid_bookmark_file_is_ignored_as_a_unit(bookmark_map, data):
    target, file = bookmark_map
    file.parent.mkdir(parents=True)
    file.write_text(data)
    session = EditSession(LtaDocument.load(ROOM), target=target)
    assert session.bookmark_warning == "status-error Ignored invalid camera bookmarks"
    assert session.handle("bookmark-jump 3") == ["editor-notice No bookmark 3"]
    assert file.read_text() == data


@pytest.mark.parametrize("command", [
    "bookmark-set 10 0 0 0 0 0",
    "bookmark-set 3 0 0 0 0 1e309",
    "bookmark-set 3 0 0 0 0",
    "bookmark-jump -1",
    "bookmark-jump 3 extra",
    "select-same-class group 2",
    "select-same-class object 4294967296",
    "brush-rename nope name",
])
def test_round_a_commands_validate_protocol(bookmark_map, command):
    target, file = bookmark_map
    session = EditSession(LtaDocument.load(ROOM), target=target)
    assert session.handle(command) == [f"status malformed editor command: {command.split()[0]}"]
    assert not file.exists()
    assert not session.dirty


def placement_fixture_with_floor(cls=b"GameStartPoint"):
    source = ROOM.read_bytes()
    source = source.replace(b'(type brush) (brushindex 1) (nodeid 3) (flags ()) (properties (name "Brush")',
                            b'(type object) (nodeid 3) (flags ()) (properties (name "' + cls + b'")', 1)
    return source.replace(b'(string "Name" () (data "Wall"))',
                          b'(string "Name" () (data "Wall")) '
                          b'(vector "Pos" () (data (vector (0 16 0)))) '
                          b'(rotation "Rotation" () (data (eulerangles (0 0 0))))', 1)


@pytest.mark.parametrize(("action", "suffix", "dx", "dy", "expected", "misses"), [
    ("translate", " surface-snap", 0, 32, (0, 16, -32), False),
    ("translate", "", 0, 32, (0, 48, -32), False),
    ("translate", " surface-snap", 8192, 32, (8192, 48, -32), True),
    ("duplicate", " surface-snap", 0, 32, (0, 16, -32), False),
    # Dragged into the floor (like uphill onto terrain): back up to its top, not below it.
    ("translate", " surface-snap", 0, -8, (0, 16, -32), False),
])
def test_surface_snapping_is_part_of_the_object_drag(action, suffix, dx, dy, expected, misses):
    session = EditSession(LtaDocument(placement_fixture_with_floor()))
    session.handle("select-brush 2")
    session.handle("translate 0 16 0")
    session.handle("select-clear")
    before = session.doc.to_bytes()
    actor, = session.doc.objects()

    replies = session.handle(f"object-selection-edit {actor.id} {action} {dx} {dy} -32{suffix}")

    assert session.doc.objects()[-1].position == expected
    if action == "duplicate":
        assert session.doc.object(actor.id).position == (0, 16, 0)
    warnings = [line for line in replies if line.startswith("status No surface below")]
    assert warnings == (["status No surface below 1 moved object(s)"] if misses else [])
    session.handle("undo")
    assert session.doc.to_bytes() == before


def test_surface_snap_back_to_the_start_still_replies():
    # A straight-up drag that snaps back onto the same floor changes nothing; the
    # viewer waits for a reply before it unlocks the move tool, so one must come.
    session = EditSession(LtaDocument(placement_fixture_with_floor()))
    session.handle("select-brush 2")
    session.handle("translate 0 16 0")
    session.handle("select-clear")
    before = session.doc.to_bytes()
    actor, = session.doc.objects()

    replies = session.handle(f"object-selection-edit {actor.id} translate 0 32 0 surface-snap")

    assert session.doc.to_bytes() == before
    assert any(line.startswith("status ") for line in replies)


@pytest.mark.parametrize("action", [
    "translate 0 0 0 invalid", "duplicate surface-snap", "rotate Y 30 surface-snap",
])
def test_surface_snap_flag_requires_a_translation_vector(action):
    source = placement_fixture_with_floor()
    session = EditSession(LtaDocument(source))
    actor, = session.doc.objects()
    assert session.handle(f"object-selection-edit {actor.id} {action}") == [
        "status malformed editor command: object-selection-edit"]
    assert session.doc.to_bytes() == source


def test_viewport_season_refreshes_models_and_browser_without_editing(monkeypatch, tmp_path):
    import edit_config
    from editor_models import ViewportModels

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    session = EditSession(LtaDocument(placement_fixture_with_floor(b"Plant")))
    actor, = session.doc.objects()
    session.doc.set_object_property(actor.id, "Type", "Plant A")
    before = session.doc.to_bytes()
    session = EditSession(LtaDocument(before))
    models = ViewportModels.__new__(ViewportModels)
    models.presets = {"Plant A": {
        "models": [fr"models\{season}.ltb" for season in ("summer", "fall", "winter", "spring")],
        "skins": [[fr"skins\{season}.dtx"] for season in ("summer", "fall", "winter", "spring")],
        "styles": [[], [], [], []],
    }}
    models.stage = lambda path, root, extension: path
    session.viewport_models = models

    session.handle("list-placement")
    assert r"models\summer.ltb".encode().hex() in session.handle("placement-model 1")[0]
    replies = session.handle("viewport-season winter")
    winter = r"models\winter.ltb".encode().hex()
    skin = r"skins\winter.dtx".encode().hex()
    assert replies[0] == "viewport-season winter"
    assert any(line.startswith("object-viewport-model ") and winter in line and skin in line for line in replies)
    assert winter in session.handle("placement-model 1")[0]
    ghost, = session.handle("placement-preview 1 0 80 -32 0 -1 0")
    assert ghost.startswith("placement-ghost ") and winter in ghost and skin in ghost
    assert session.handle("viewport-season invalid") == ["status malformed editor command: viewport-season"]
    assert session.doc.to_bytes() == before
    assert session.handle("undo") == ["status nothing to undo"]

@pytest.mark.parametrize("shape,count,direction,points,faces", [
    ("wedge", 8, direction, 6, 5) for direction in ("+x", "-x", "+z", "-z")
] + [("cylinder", 10, "+x", 20, 12), ("stairs", 4, "-z", 8, 6)])
def test_add_shape_planes_save_gates_and_undo(tmp_path, shape, count, direction, points, faces):
    from edit_session import cross, dot, subtract

    source = ROOM.read_bytes()
    (tmp_path / "Tex").mkdir()
    (tmp_path / "Tex" / "Box.dtx").touch()
    session = EditSession(LtaDocument(source, texture_root=tmp_path))
    session.handle(f"add-shape-at {shape} {count} {direction} 32 0 32 96 64 96")
    ids = session.group or (session.selected,)
    assert len(ids) == (count if shape == "stairs" else 1)
    for i, node in enumerate(ids, 1):
        _, geometry = session.doc._brushes[node]
        assert len(geometry.points) == points
        assert len(geometry.faces) == faces
        for face, (normal, distance, _) in zip(geometry.faces, geometry.planes, strict=True):
            normal = tuple(axis.value for axis in normal)
            a, b, c = (geometry.points[index] for index in face[:3])
            assert dot(cross(subtract(b, a), subtract(c, a)), normal) > 0
            assert all(dot(point, normal) <= distance.value + 1e-6 for point in geometry.points)
            assert all(abs(dot(geometry.points[index], normal) - distance.value) < 1e-6
                       for index in face)
        if shape == "stairs":
            assert session.doc.brush(node).name == f"Stairs_{i}"
            assert session.doc.bounds(node)[1] == (0, 64 * i / count)
    candidate = tmp_path / "shapes.lta"
    candidate.write_bytes(session.doc.to_bytes())
    assert not session._source_findings(candidate, source, ROOM, session.doc)
    assert [row[2] for row in session.history_rows()] == [f"Add {shape}"]
    session.handle("undo")
    assert session.doc.to_bytes() == source


@pytest.mark.parametrize("shape,count,direction", [
    ("wedge", 8, "-z"), ("cylinder", 10, "+x"), ("stairs", 4, "+x"), ("stairs", 4, "-z"),
])
def test_add_shape_from_viewport_ray_keeps_shape_direction(tmp_path, shape, count, direction):
    # The viewport route aims a camera ray; that ray must not replace the shape's facing.
    source = ROOM.read_bytes()
    (tmp_path / "Tex").mkdir()
    (tmp_path / "Tex" / "Box.dtx").touch()
    session = EditSession(LtaDocument(source, texture_root=tmp_path))
    replies = session.handle(f"add-shape {shape} {count} {direction} 0 128 0 0 -1 0 64 64 64")
    assert not any(reply.startswith("status ") for reply in replies), replies
    ids = session.group or (session.selected,)
    assert len(ids) == (count if shape == "stairs" else 1)
    assert [row[2] for row in session.history_rows()] == [f"Add {shape}"]
    if shape == "stairs":
        axis = 0 if direction.endswith("x") else 2
        firsts = [session.doc.bounds(node)[axis][0] for node in ids]
        assert firsts == sorted(firsts, reverse=direction.startswith("-"))


@pytest.mark.parametrize("params,bounds", [
    ("wedge 8 north", "0 0 0 32 32 32"),
    ("cylinder 5 +x", "0 0 0 32 32 32"),
    ("cylinder 33 +x", "0 0 0 32 32 32"),
    ("cylinder 8.5 +x", "0 0 0 32 32 32"),
    ("stairs 1 +x", "0 0 0 32 32 32"),
    ("stairs 65 +x", "0 0 0 32 32 32"),
    ("other 8 +x", "0 0 0 32 32 32"),
    ("wedge 8 +x", "0 0 0 nan 32 32"),
    ("wedge 8 +x", "0 0 0 10000001 32 32"),
    ("wedge 8 +x", "0 0 0 0 32 32"),
])
def test_add_shape_rejects_invalid_inputs(tmp_path, params, bounds):
    source = ROOM.read_bytes()
    (tmp_path / "Tex").mkdir()
    (tmp_path / "Tex" / "Box.dtx").touch()
    session = EditSession(LtaDocument(source, texture_root=tmp_path))
    assert any(reply.startswith("status ") for reply in session.handle(f"add-shape-at {params} {bounds}"))
    assert session.doc.to_bytes() == source
    assert not session.history_rows()


def test_clipboard_mixed_cross_map_paste_is_one_undo_step(tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    (tmp_path / "Tex").mkdir()
    (tmp_path / "Tex/Room.dtx").touch()
    source = placement_fixture_with_floor().replace(b"LithEditRoom.dtx", b"Tex\\Room.dtx")
    first = EditSession(LtaDocument(source, texture_root=tmp_path), target=tmp_path / "A.lta")
    assert first.handle("clipboard-copy 2 3") == ["editor-notice Copied 2 items"]
    assert not first.dirty
    second = EditSession(LtaDocument(source, texture_root=tmp_path), target=tmp_path / "B.lta")
    replies = second.handle("paste-at 128 0 0")
    assert f"selection-objects {second.doc.objects()[-1].id}" in replies
    assert second.doc.object(second.doc.objects()[-1].id).position == (128, 16, 0)
    assert second.doc.brush(second.selected).name == "Floor_copy"
    assert second.doc.bounds(second.selected)[0] == (64, 192)
    assert [row[2] for row in second.history_rows()] == ["Paste"]
    second.handle("undo")
    assert second.doc.to_bytes() == source
    second.handle("redo")
    assert len(second.doc.objects()) == 2


@pytest.mark.parametrize("tamper", ["version", "centre", "node", "geometry", "properties", "items", "garbage"])
def test_paste_rejects_tampered_clipboard(tmp_path, monkeypatch, tamper):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    source = placement_fixture_with_floor()
    session = EditSession(LtaDocument(source))
    assert session.handle("clipboard-copy 2 3") == ["editor-notice Copied 2 items"]
    path = tmp_path / "build/editor-state/clipboard.json"
    data = json.loads(path.read_text())
    if tamper in {"node", "geometry", "properties"}:
        data["items"][0][tamper] += " (extra ())"
    elif tamper != "garbage":
        data[tamper] = None
    path.write_text("{bad" if tamper == "garbage" else json.dumps(data))
    assert session.handle("paste-at 0 0 0")[0].startswith("status Paste failed:")
    assert session.doc.to_bytes() == source
    assert not session.history_rows()


def test_paste_reports_missing_texture_and_class_without_partial_edit(tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    first = EditSession(LtaDocument(placement_fixture_with_floor(b"UniqueTestClass")))
    assert first.handle("clipboard-copy 2 3") == ["editor-notice Copied 2 items"]
    second = EditSession(LtaDocument.load(ROOM))
    message, = second.handle("paste-at 0 0 0")
    assert "LithEditRoom.dtx" in message and "UniqueTestClass" in message
    assert second.doc.to_bytes() == ROOM.read_bytes()
    assert not second.history_rows()


def test_hidden_state_persists_filters_ray_and_preserves_map(tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    source = placement_fixture_with_floor()
    target = tmp_path / "Room.lta"
    session = EditSession(LtaDocument(source), target=target)
    assert session.handle(FLOOR_RAY)[0].startswith("select 2 ")
    session.handle("set-hidden hide 2 3")
    assert session.hidden_ids() == {2, 3}
    assert session.handle(FLOOR_RAY) == ["select none"]
    assert isinstance(session._placement_point("0 80 -32 0 -1 0".split()), str)
    assert not session.history_rows()
    assert session.doc.to_bytes() == source
    loaded = EditSession(LtaDocument(source), target=target)
    assert loaded.hidden_ids() == {2, 3}
    loaded.handle("set-hidden clear")
    assert not loaded.hidden_ids()
    assert loaded.handle(FLOOR_RAY)[0].startswith("select 2 ")


def test_invalid_hidden_state_and_stale_ids(tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    base = tmp_path / "build/editor-state"
    base.mkdir(parents=True)
    state = base / "Room.hidden.json"
    for value in ({"ids": [2]}, [True], [-1], [2**32]):
        state.write_text(json.dumps(value))
        result = EditSession(LtaDocument.load(ROOM), target=tmp_path / "Room.lta")
        assert result.hidden_warning and not result.hidden_ids()
    state.write_text("[2, 1000000]")
    assert EditSession(LtaDocument.load(ROOM), target=tmp_path / "Room.lta").hidden_ids() == {2}


def test_hidden_group_isolation_updates_view_and_suppresses_pick(tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    source = placement_fixture_with_floor()
    source = source.replace(b"(childlist ((worldnode", b"(childlist ((worldnode (type null) (nodeid 900) (flags ()) (childlist ((worldnode", 1)
    source = source.replace(b'(worldnode (type brush) (brushindex 2)', b')))\n(worldnode (type brush) (brushindex 2)', 1)
    session = EditSession(LtaDocument(source))
    assert session.handle(FLOOR_RAY)[0].startswith("select 2 ")
    session.handle("object-pick 3 0 16 0")
    assert session.last_pick["node_id"] == 3
    session.handle("set-hidden hide 900")
    assert session.hidden_ids() == {2, 3, 900}
    assert session.handle(FLOOR_RAY.replace("ray", "face-ray")) == ["select none"]
    session.handle("object-pick 3 100 16 0")
    assert session.last_pick is None
    visible = session._visible_world_lines()
    assert visible[0] == "visible-world-clear 1"
    assert len(visible) == 1 + len(session.doc.preview(4, 2048))
    session.handle("set-hidden isolate 900")
    assert session.hidden_ids() == {4}
    assert session.handle(FLOOR_RAY)[0].startswith("select 2 ")
    assert session.doc.to_bytes() == source
    assert not session._undo


def test_agent_clipboard_and_visibility_use_validated_commands(tmp_path, monkeypatch):
    import edit_config
    from agent_tools import AgentTools

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    session = EditSession(LtaDocument(placement_fixture_with_floor()))
    agent = AgentTools(session, tmp_path / "agent.jsonl")
    assert not agent.copy([True], [])["ok"]
    assert not agent.paste([1e8, 0, 0])["ok"]
    assert not agent.set_hidden([3], 1)["ok"]
    assert not agent.set_hidden([999], True)["ok"]
    assert agent.copy([], [3])["ok"]
    assert agent.paste([32, 16, 0])["ok"]
    new = session.doc.objects()[-1]
    assert new.position == (32, 16, 0)
    assert agent.set_hidden([new.id], True)["ok"]
    assert agent.user_focus()["hidden"] == [new.id]
    assert session.last_undo_author() == "agent"
    assert len(session._undo) == 1
