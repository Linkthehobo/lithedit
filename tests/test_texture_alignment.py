import struct

import pytest

from test_edit_session import EditSession, LtaDocument, ROOM
from agent_tools import AgentTools
from edit_save import _SourceBytes
from source_gates import brush_properties, brush_property_problems, object_properties


@pytest.fixture
def editor(tmp_path):
    folder = tmp_path / "Tex"
    folder.mkdir()
    for i in range(201):
        (folder / f"Tile{i:03}.dtx").write_bytes(struct.pack("<iiHH", 0, -5, 64, 32))
    return EditSession(LtaDocument.load(ROOM, texture_root=tmp_path))


def test_texture_tools_page_and_edit_without_reselecting(editor):
    tools = AgentTools(editor, None)
    first = tools.find_textures("tile")
    assert len(first["items"]) == first["next_offset"] == 200
    assert tools.find_textures("tile", offset=200)["items"] == [r"Tex\Tile200.dtx"]
    assert tools.set_texture(2, r"Tex\Tile000.dtx")["ok"]
    assert set(editor.doc.primary_textures(2)) == {r"Tex\Tile000.dtx"}
    assert tools.set_texture(2, r"Tex\Tile200.dtx", face=0)["ok"]
    assert editor.doc.face_texture(2, 0) == r"Tex\Tile200.dtx"
    assert editor.doc.face_texture(2, 1) == r"Tex\Tile000.dtx"
    before = editor.doc.to_bytes()
    assert tools.align_texture(2, "fit", face=0)["ok"]
    assert editor.selected is None
    assert editor.last_undo_author() == "agent"
    assert editor.history_rows()[-1][2] == "Align texture"
    after = editor.doc.to_bytes()
    geometry = editor.doc._brushes[2][1]
    count = len(geometry.faces[0]) - 2
    triangles = editor.doc.preview(2, 64)[:count]
    for axis, length in ((3, 64), (4, 32)):
        values = [vertex[axis] for triangle in triangles for vertex in triangle[1:4]]
        assert min(values) == pytest.approx(0)
        assert max(values) == pytest.approx(length)
    assert tools.undo()["ok"] and editor.doc.to_bytes() == before
    assert tools.redo()["ok"] and editor.doc.to_bytes() == after


@pytest.mark.parametrize("command", [
    "texture-align brush bad 1", "texture-align brush shift_u nan",
    "texture-align brush shift_u 1e10", "texture-align brush flip_u 3",
    "texture-align brush scale 0", "texture-align brush scale 1e-10",
    "texture-align brush rotate 1 extra",
    "texture-align face shift_u 8", "texture-align 2/4294967296 flip_u",
    "texture-align 4294967296/* flip_u", "texture-align 2/-1 flip_u",
    "texture-align 2/999 flip_u", "texture-align 999/* flip_u",
    "texture-align brush shift_v", "texture-align 2/* fit",
])
def test_alignment_rejects_bad_input_without_mutating(editor, command):
    editor.handle("select-brush 2")
    before = editor.doc.to_bytes()
    assert editor.handle(command)[0].startswith("status ")
    assert editor.doc.to_bytes() == before
    assert not editor.history_rows()


@pytest.mark.parametrize("action", ["shift_u 8", "shift_v -8", "rotate 15", "rotate -90",
                                   "scale 2", "scale 0.5", "flip_u", "flip_v", "reset"])
def test_alignment_changes_projection_only_with_material_preview(editor, action):
    editor.handle("select-brush 2")
    before = editor.doc.to_bytes()
    before_geometry = editor.doc.brush(2).triangles
    before_preview = editor.doc.preview(2, 64, axes=True)
    if action == "reset":
        editor.handle("texture-align brush rotate 15")
        before = editor.doc.to_bytes()
        before_preview = editor.doc.preview(2, 64, axes=True)
    assert editor.handle("texture-align brush " + action)[0].startswith("outline ")
    assert editor.doc.brush(2).triangles == before_geometry
    assert editor.doc.preview(2, 64, axes=True) != before_preview
    assert editor._preview(include_baked=True)[0].endswith(" material") == (action != "reset")
    assert LtaDocument(editor.doc.to_bytes()).preview(2, 64) == editor.doc.preview(2, 64)
    editor.handle("undo")
    assert editor.doc.to_bytes() == before


@pytest.mark.parametrize("brush,face,texture", [(True, None, "Tex/Tile000.dtx"),
    (2, False, "Tex/Tile000.dtx"), (2, None, "../Tex/Tile000.dtx"),
    (2, None, "Tex/Missing.dtx"), (2, None, 15)])
def test_agent_texture_set_validation(editor, brush, face, texture):
    assert not AgentTools(editor, None).set_texture(brush, texture, face=face)["ok"]
    assert not editor.history_rows()


@pytest.mark.parametrize("face", [0, None])
def test_alignment_preserves_source_gate_properties_and_scaled_axes(editor, face):
    before = _SourceBytes(editor.doc.to_bytes())
    axes = editor.doc.texture_projections(2)
    if face is None:
        editor.handle("select-brush 2")
        assert editor.handle("texture-align brush scale 2")[0].startswith("outline ")
    else:
        editor.handle("face-ray 0 80 -32 0 -1 0")
        face = editor.selected_face
        assert face is not None
        assert editor.handle("texture-align face scale 2")[0].startswith("outline ")
    after = _SourceBytes(editor.doc.to_bytes())
    assert brush_property_problems(before, after) == []
    assert brush_properties(before) == brush_properties(after)
    assert object_properties(before) == object_properties(after)
    for i, (old, new) in enumerate(zip(axes, editor.doc.texture_projections(2))):
        origin, u, v = old
        if face is None or face == i:
            assert new == (origin, tuple(x / 2 for x in u), tuple(x / 2 for x in v))
        else:
            assert new == old


@pytest.mark.parametrize("header", [b"", struct.pack("<iiHH", 0, -5, 64, 0)])
def test_fit_rejects_invalid_dimensions_atomically(editor, header):
    tools = AgentTools(editor, None)
    assert tools.set_texture(2, "Tex/Tile000.dtx")["ok"]
    assert tools.set_texture(2, "Tex/Tile200.dtx", face=1)["ok"]
    (editor.doc._texture_root / "Tex" / "Tile200.dtx").write_bytes(header)
    before = editor.doc.to_bytes()
    result = tools.align_texture(2, "fit")
    assert not result["ok"] and "invalid dimensions" in result["error"]
    assert editor.doc.to_bytes() == before
    assert len(editor.history_rows()) == 2


def test_agent_align_rejects_bad_action_value_and_ids(editor):
    tools = AgentTools(editor, None)
    for args in [(True, "shift_u", 8, None), (2, "shift_u", 8, False),
                 (2, "shift_u", True, None), (2, "shift_u", float("inf"), None),
                 (2, "rotate 8", None, None), (2, None, None, None)]:
        assert not tools.align_texture(*args)["ok"]
    assert not editor.history_rows()
    assert not tools.find_textures(query=4)["ok"]
    assert not tools.find_textures(offset=-1)["ok"]
    assert tools.align_texture(2, "shift_u", face=0)["ok"]
    shifted = editor.doc.to_bytes()
    assert tools.undo()["ok"]
    assert tools.align_texture(2, "shift_u", value=8, face=0)["ok"]
    assert editor.doc.to_bytes() == shifted
