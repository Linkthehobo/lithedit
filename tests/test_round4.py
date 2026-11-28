import json
from struct import pack

import pytest

from test_edit_session import EditSession, LtaDocument, ROOM, placement_fixture_with_floor

from agent_tools import AgentTools
from edit_protocol import MAX_SELECTED_FACES
from edit_save import _SourceBytes
from editor_models import ViewportModels, ltb_bounds, model_bottom
from source_gates import brush_property_problems


@pytest.fixture
def editor(tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    textures = tmp_path / "Tex"
    textures.mkdir()
    for name in ("A", "B"):
        (textures / f"{name}.dtx").write_bytes(pack("<iiHH", 0, -5, 64, 32))
    session = EditSession(LtaDocument.load(ROOM, texture_root=tmp_path))
    session.handle("select-brush 2")
    session.handle("duplicate 256 0 0")
    return session


def test_pick_faces_across_brushes_then_toggle_and_reset(editor):
    other = editor.selected
    editor.handle("face-ray 0 80 -32 0 -1 0")
    first = editor.selected_face
    assert editor.selected_faces == ((2, first),)
    replies = editor.handle("toggle-face-ray 256 80 -32 0 -1 0")
    assert "selected-faces 2" in replies
    assert AgentTools(editor, None).user_focus()["selection"]["faces"] == [
        {"brush_id": 2, "face": first}, {"brush_id": other, "face": editor.selected_face}]
    restored = EditSession.restore(editor.doc, editor.snapshot())
    assert restored.selected_faces == editor.selected_faces
    editor.handle("toggle-face-ray 0 80 -32 0 -1 0")
    assert len(editor.selected_faces) == 1
    editor.handle("face-ray 0 80 -32 0 -1 0")
    assert editor.selected_faces == ((2, first),)


def test_face_toggle_limit(editor):
    editor.selected_faces = tuple((2, index) for index in range(MAX_SELECTED_FACES))
    result = editor._toggle_face((editor.selected, 0))
    assert result == ["status Select up to 4096 faces"]
    assert len(editor.selected_faces) == 4096


@pytest.mark.parametrize("action,value", [
    ("shift_u", 8), ("shift_v", 8), ("rotate", 20), ("scale", 2),
    ("flip_u", None), ("flip_v", None), ("fit", None), ("reset", None),
])
def test_align_batch_changes_both_brushes_in_one_undo(editor, action, value):
    nodes = (2, editor.selected)
    faces = [{"brush_id": node, "face": 0} for node in nodes]
    tools = AgentTools(editor, None)
    assert tools.set_texture(texture=r"Tex\A.dtx", faces=faces)["ok"]
    assert tools.align_texture(action="rotate", value=35, faces=faces)["ok"]
    before = editor.doc.to_bytes()
    states = [editor.doc.brush_state(node) for node in nodes]
    depth = len(editor._undo)
    assert tools.align_texture(action=action, value=value, faces=faces)["ok"]
    assert all(editor.doc.brush_state(node) != state for node, state in zip(nodes, states))
    assert len(editor._undo) == depth + 1
    assert editor.history_rows()[-1][2] == "Align texture"
    after = editor.doc.to_bytes()
    assert tools.undo()["ok"] and editor.doc.to_bytes() == before
    assert tools.redo()["ok"] and editor.doc.to_bytes() == after


@pytest.mark.parametrize("verb", ["set", "align"])
@pytest.mark.parametrize("bad", [
    {"faces": []}, {"faces": [{"brush_id": 2, "face": 0}] * 4097},
    {"faces": [{"brush_id": 2, "face": 0}], "brush_id": 2},
    {"faces": [{"brush_id": 2, "face": 0}], "face": 0},
    {"faces": [{"brush_id": 2, "face": 0}, {"brush_id": 999, "face": 0}]},
    {"faces": [{"brush_id": 2, "face": 0}, {"brush_id": 2, "face": 999}]},
    {"faces": [{"brush_id": 2, "face": None}]},
    {"faces": [{"brush_id": 2, "face": True}]},
    {"faces": [{"brush_id": 2, "face": 0, "extra": 1}]},
])
def test_agent_invalid_faces_leave_every_face_unchanged(editor, verb, bad):
    tools = AgentTools(editor, None)
    before = editor.doc.to_bytes()
    depth = len(editor._undo)
    result = (tools.set_texture(texture=r"Tex\A.dtx", **bad) if verb == "set"
              else tools.align_texture(action="flip_u", **bad))
    assert not result["ok"]
    assert editor.doc.to_bytes() == before
    assert len(editor._undo) == depth


def test_ui_set_and_replace_selection_then_replace_map(editor):
    other = editor.selected
    before = editor.doc.to_bytes()
    editor.handle("face-ray 0 80 -32 0 -1 0")
    first = editor.selected_face
    editor.handle("toggle-face-ray 256 80 -32 0 -1 0")
    second = editor.selected_face
    depth = len(editor._undo)
    editor.handle("set-texture face " + json.dumps(r"Tex\A.dtx"))
    assert len(editor._undo) == depth + 1
    assert editor.doc.face_texture(2, first) == editor.doc.face_texture(other, second) == r"Tex\A.dtx"
    preview = editor._preview(include_baked=True)
    assert preview[0].endswith(" material")
    texture = json.dumps(r"Tex\A.dtx")
    assert sum(line.startswith(f"preview-triangle {texture} ") for line in preview) == 4
    after = editor.doc.to_bytes()
    assert not brush_property_problems(_SourceBytes(before), _SourceBytes(after))
    editor.handle("undo")
    assert editor.doc.to_bytes() == before
    editor.handle("redo")
    assert editor.doc.to_bytes() == after
    editor.handle("face-ray 0 80 -32 0 -1 0")
    command = 'selection "Tex/A.dtx" "Tex/B.dtx"'
    assert editor.handle("count-replace-texture " + command) == ["replace-preview 1 " + command]
    assert editor.doc.to_bytes() == after
    tools = AgentTools(editor, None)
    assert tools.replace_texture("Tex/A.dtx", "Tex/B.dtx", "selection") == {"ok": True, "face_count": 1}
    assert editor.doc.face_texture(other, second) == r"Tex\A.dtx"
    assert tools.replace_texture("Tex/A.dtx", "Tex/B.dtx", "map") == {"ok": True, "face_count": 1}
    assert editor.doc.face_texture(other, second) == r"Tex\B.dtx"
    assert editor.history_rows()[-1][2] == "Replace texture"
    assert tools.undo()["ok"]
    assert editor.doc.face_texture(other, second) == r"Tex\A.dtx"


@pytest.mark.parametrize("target,scope", [("tex/a.DTX", "map"), ("Tex/missing.dtx", "map"),
                                          ("Tex/B.dtx", "invalid")])
def test_replace_rejects_invalid_input(editor, target, scope):
    tools = AgentTools(editor, None)
    assert tools.set_texture(2, "Tex/A.dtx")["ok"]
    before = editor.doc.to_bytes()
    depth = len(editor._undo)
    assert not tools.replace_texture("Tex/A.dtx", target, scope)["ok"]
    assert editor.doc.to_bytes() == before
    assert len(editor._undo) == depth


def rigid_ltb():
    vertices = ((-1, -7, 0), (3, 5, -2), (0, 0, 4))
    mesh = pack("<9I", 3, 1, 1, 1, 3, 0, 0, 0, 0)
    mesh += b"".join(pack("<6f", *vertex, 0, 1, 0) for vertex in vertices)
    mesh += pack("<3H", 0, 1, 2)
    return (pack("<BxH16xI60xHfIIH", 1, 9, 25, 0, 0, 0, 1, 0)
            + pack("<I12x25xII", 1, 4, len(mesh)) + mesh + b"\0")


def test_ltb_bounds_from_mesh_and_rotated_scaled_bottom():
    data = rigid_ltb()
    bounds = ltb_bounds(data)
    assert bounds == ((-1, 3), (-7, 5), (-2, 4))
    assert model_bottom(bounds, (0, 0, 0), (1, 2, 1)) == -14
    assert model_bottom(bounds, (0, 0, 1.5707963267948966), (2, 1, 1)) == pytest.approx(-2)
    assert ltb_bounds(data[:-2]) is None
    assert ltb_bounds(b"unknown") is None


@pytest.mark.parametrize("known", [True, False])
def test_model_snap_ray_agent_and_paste_use_bounds_or_origin(tmp_path, monkeypatch, known):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    # Attach a viewport asset to the fixture's existing placeable without loading a DLL.
    model_path = tmp_path / "build/editor-models/viewport/models/bench.ltb"
    model_path.parent.mkdir(parents=True)
    model_path.write_bytes(rigid_ltb() if known else b"unknown")
    mesh = r"viewport\models\bench.ltb"

    class Models:
        presets = {}
        root = tmp_path
        target = model_path.parents[2]
        bounds = ViewportModels.bounds

        def resolve(self, actor):
            return mesh, [], []

        def scale(self, actor):
            return 1

    session = EditSession(LtaDocument(placement_fixture_with_floor()))
    session.viewport_models = Models()
    tools = AgentTools(session, None)
    item = tools.list_placeables()["items"][0]["item"]
    ray = "0 80 -32 0 -1 0"
    ghost, = session.handle(f"placement-preview {item} {ray}")
    expected_y = 7 if known else 0
    assert float(ghost.split()[3]) == expected_y
    replies = session.handle(f"object-place {item} {ray}")
    assert session.doc.objects()[-1].position[1] == expected_y
    warning = "status Model bounds unavailable; snapped by origin"
    assert (warning in replies) is not known
    result = tools.place_model(item, [0, 80, -32], surface_snap=True)
    assert result["ok"] and "warnings" not in result
    assert session.doc.object(result["id"]).position[1] == expected_y
    assert tools.copy([], [result["id"]])["ok"]
    depth = len(session._undo)
    replies = session.handle(f"paste-ray {ray}")
    assert not any(line.startswith("status ") for line in replies)
    assert len(session._undo) == depth + 1
    assert session.doc.objects()[-1].position[1] == expected_y


def test_replace_texture_mcp_uses_from_key(tmp_path, monkeypatch):
    import asyncio
    import edit_config
    from agent_server import build_server

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    target = tmp_path / "dedit_project/Worlds/user/Room.lta"
    target.parent.mkdir(parents=True)
    target.write_bytes(ROOM.read_bytes())

    async def run():
        server = build_server()
        listing = await server.list_tools()
        tool = next(tool for tool in listing if tool.name == "lithedit_replace_texture")
        assert set(tool.input_schema["required"]) == {"from", "to", "scope"}
        assert (await server.call_tool("lithedit_open_map", {"selector": "user/Room"})).structured_content["ok"]
        try:
            result = await server.call_tool(tool.name, {"from": "Tex/A.dtx", "to": "Tex/B.dtx", "scope": "map"})
            assert result.structured_content == {"ok": False, "error": "Unknown texture"}
        finally:
            await server.call_tool("lithedit_close_map", {})

    asyncio.run(run())
