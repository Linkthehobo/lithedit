import json

import pytest

from test_edit_session import EditSession, LtaDocument, placement_fixture_with_floor

import edit_config
import edit_save



@pytest.fixture
def tools(tmp_path, monkeypatch):
    from agent_tools import AgentTools
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    return AgentTools(EditSession(LtaDocument(placement_fixture_with_floor())), None)


def test_find_objects_pages_and_caps(tools):
    session = tools.session
    catalog = tools.list_placeables()
    assert catalog["items"]
    actor = session.doc.object(3)
    for index in range(499):
        session.place_object((None, actor.id), (index, 16, 0), (0, 0, 0))
    result = tools.find_objects()
    assert result["total"] == 500
    assert 0 < result["next_offset"] <= 200
    assert len(json.dumps(result)) <= 32768


def test_bad_inputs_return_errors(tools):
    for ids, delta in [([3], [float("nan"), 0, 0]), ([3], [1e12, 0, 0]),
                       ([999], [0, 0, 0]), ([], [0, 0, 0]), ([2], [0, 0, 0])]:
        assert not tools.move(ids, delta)["ok"]


def test_move_is_one_agent_undo_step(tools):
    assert tools.move([3], [16, 0, 0])["ok"]
    assert len(tools.session._undo) == 1
    assert tools.session.last_undo_author() == "agent"
    assert tools.undo()["ok"]


def test_place_model_is_one_undo_step_at_position(tools):
    item = tools.list_placeables()["items"][0]["item"]
    assert tools.place_model(item, [1, 2, 3])["ok"]
    assert tools.session.doc.objects()[-1].position == (1, 2, 3)
    assert len(tools.session._undo) == 1


def test_failed_save_leaves_disk_unchanged(tools, tmp_path, monkeypatch):
    data = tools.session.doc.to_bytes()
    target = tmp_path / "dedit_project/Worlds/user/Room.lta"
    target.parent.mkdir(parents=True)
    target.write_bytes(data)
    base = target.parent.parent / "fomr/Base.lta"
    base.parent.mkdir()
    base.write_bytes(data)
    tools.session.target = target
    tools.session.base = base
    monkeypatch.setattr(tools.session, "_source_findings", lambda *args: [])
    monkeypatch.setattr(edit_save, "compile_with_lithedit",
                        lambda *args, **kw: edit_save.CompileResult(False, "Rejected", rollback=True))
    assert tools.move([3], [16, 0, 0])["ok"]
    assert not tools.save()["ok"]
    assert target.read_bytes() == data


def test_job_log_records_each_call(tools, tmp_path):
    tools.log_path = tmp_path / "job.jsonl"
    tools.map_status()
    tools.move([], [0, 0, 0])
    events = [json.loads(line) for line in tools.log_path.read_text().splitlines()]
    assert [(event["tool"], event["ok"]) for event in events] == [
        ("map_status", True), ("move", False)]


def test_map_text_is_marked(tools):
    assert tools.object_details(3)["map_text"]["name"] == "Wall"




def test_validate_reports_findings(tools, monkeypatch):
    from editor_validation import Finding

    monkeypatch.setattr(tools.session, "_validate_snapshot",
                        lambda *args, **kwargs: [Finding("error", "Geometry", "Invalid geometry")])
    result = tools.validate()
    assert not result["ok"]
    assert result["total"] == result["errors"] == 1
    assert result["findings"][0] == {"severity": "error", "label": "Geometry", "message": "Invalid geometry"}


def test_headless_validation_stages_source_under_build(tools, tmp_path, monkeypatch):
    session = tools.session
    session.base = tmp_path / "dedit_project/Worlds/fomr/Base.lta"
    monkeypatch.setattr(session, "_source_findings", lambda *args: [])
    seen = []

    def rejected(map_name, *, base_name, validation_source=None):
        seen.append(validation_source)
        assert validation_source.is_relative_to(tmp_path / "build")
        assert validation_source.read_bytes() == session.doc.to_bytes()
        return edit_save.CompileResult(False, "Rejected")

    monkeypatch.setattr(edit_save, "compile_with_lithedit", rejected)
    assert not tools.validate()["ok"]
    assert len(seen) == 1 and not seen[0].exists()


def test_surface_miss_reports_successful_move_with_warning(tools):
    result = tools.move([3], [8192, 32, -32], surface_snap=True)
    assert result["ok"]
    assert "No surface below" in result["warnings"][0]
    assert tools.session.doc.object(3).position == (8192, 48, -32)

def test_object_search_and_details_resolve_preset_model(tools):
    from types import SimpleNamespace

    tools.session.viewport_models = SimpleNamespace(
        resolve=lambda actor: (r"viewport\models\props\bank.ltb", [], []))
    result = tools.find_objects(model="BANK.LTB")
    assert result["total"] == 1
    reference = r"models\props\bank.ltb"
    assert result["items"][0]["map_text"]["model"] == reference
    assert tools.object_details(3)["map_text"]["model"] == reference

def test_validate_and_finish_job_report_finding_references(tools, monkeypatch):
    from editor_validation import Finding

    actor = tools.session.doc.object(3)
    finding = Finding("warning", "Floating objects", "No floor", ((actor.id, actor.name, None),))
    monkeypatch.setattr(tools.session, "_validate_snapshot", lambda *args, **kwargs: [finding])

    for report in (tools.validate(), tools.finish_job("Checked support")):
        assert report["findings"][0]["refs"] == [
            {"node_id": actor.id, "position": list(actor.position)}]

@pytest.mark.parametrize("tail, valid", [
    ("build/agent-views/view.bmp", True),
    ("build/agent-views/view.bmp 0 10 0 0 0 0", True),
    ("build/agent-views/../view.bmp", False),
    ("build/elsewhere/view.bmp", False),
    ("build/agent-views/CON.bmp", False),
    ("build/agent-views/view.bmp 0 10 0", False),
])
def test_capture_protocol_checks_path_and_camera(tail, valid):
    from edit_protocol import parse_editor_command

    if valid:
        assert parse_editor_command("capture " + tail) == ("capture", tail)
    else:
        with pytest.raises(ValueError):
            parse_editor_command("capture " + tail)


@pytest.mark.parametrize("reply", ["success", "capture-failed device lost", "timeout"])
def test_live_view_capture_result_and_fallback(tools, reply):
    from PIL import Image
    from agent_capture import Capture

    def viewer(line, relative_path):
        assert line == f"capture {relative_path}"
        if reply == "success":
            Image.new("RGB", (8, 4)).save(edit_config.ROOT / relative_path)
            return f"capture-done {relative_path}"
        if reply == "timeout":
            return None
        return reply

    tools.capture = Capture(viewer)
    result = tools.view()
    assert result["ok"]
    if reply == "success":
        assert result["kind"] == "real"
        assert (result["width"], result["height"]) == (8, 4)
    else:
        assert result["kind"] == "drawn"
        assert result["fallback_reason"]

def test_finish_job_keeps_findings_within_reply_cap(tools, monkeypatch):
    from editor_validation import Finding

    finding = Finding("warning", "Floating objects", "No floor under this object " * 5,
                      ((3, "Wall", (16, 32, 48)),))
    monkeypatch.setattr(tools.session, "_validate_snapshot", lambda *args, **kwargs: [finding] * 200)
    result = tools.finish_job("x" * 2048)

    assert result["ok"]
    assert 0 < len(result["findings"]) < result["total"] == 200
    assert len(json.dumps(result)) <= 32768

@pytest.mark.parametrize("method,args", [
    ("move", ([16, 0, 0],)), ("rotate", ("Y", 45)),
    ("duplicate", ([16, 0, 0],)), ("delete", ()),
])
def test_agent_object_edit_preserves_selected_brushes(tools, method, args):
    session = tools.session
    brushes = session.doc.brushes()
    assert len(brushes) >= 2
    session.handle("select-group " + " ".join(str(b.id) for b in brushes))
    selection = session.selected, session.group
    assert selection[1]
    assert getattr(tools, method)([3], *args)["ok"]
    assert session.doc.brushes() == brushes
    assert (session.selected, session.group) == selection


def test_compile_exception_rolls_back_agent_save(tools, tmp_path, monkeypatch):
    session = tools.session
    session.target = tmp_path / "dedit_project/Worlds/user/Room.lta"
    session.base = tmp_path / "dedit_project/Worlds/fomr/Base.lta"
    session.target.parent.mkdir(parents=True)
    before = session.doc.to_bytes()
    session.target.write_bytes(before)
    monkeypatch.setattr(session, "_source_findings", lambda *args: [])

    def broken(*args, **kwargs):
        raise ValueError("compile callback failed")

    monkeypatch.setattr(edit_save, "compile_with_lithedit", broken)
    assert tools.move(3, [16, 0, 0])["ok"]
    assert "compile callback failed" in tools.save()["error"]
    assert session.target.read_bytes() == before


@pytest.mark.parametrize("live", [False, True])
def test_audit_failure_preserves_committed_edit(tools, tmp_path, live):
    tools.log_path = tmp_path  # Opening a directory for append fails.
    if live:
        tools.dispatch = lambda command, payload, line: tools.session.handle_as("agent", line)
    result = tools.move(3, [16, 0, 0])
    assert result["ok"] and result["warnings"]
    assert len(tools.session._undo) == 1
    assert tools.finish_job("done")["ok"]


def test_exact_placement_refreshes_viewer(tools):
    item = tools.list_placeables()["items"][0]["item"]
    replies = []

    def dispatch(command, payload, line):
        replies.extend(tools.session.handle_as("agent", line))
        return replies

    tools.dispatch = dispatch
    assert tools.place_model(item, [1, 2, 3])["ok"]
    assert "object-list-end" in replies
    assert any(reply.startswith("object-status ") for reply in replies)
    assert any(reply.startswith("placement-spawn ") for reply in replies)


def test_validation_retains_only_recent_failed_output(tools, tmp_path, monkeypatch):
    import edit_validation
    from editor_validation import Finding

    tools.session.base = tmp_path / "Base.lta"
    monkeypatch.setattr(tools.session, "_source_findings",
                        lambda *args: [Finding("info", "Source", "Informational finding")])
    monkeypatch.setattr(edit_validation, "validate_dat", lambda *args: [])
    outputs = []

    def compile_run(stem, **kwargs):
        folder = tmp_path / "build/logs" / stem
        folder.mkdir(parents=True)
        (folder / "build.lock").touch()
        dat = folder / "preview.dat"
        dat.touch()
        outputs.append(folder)
        return edit_save.CompileResult(len(outputs) == 1, "failed", dat=dat)

    monkeypatch.setattr(edit_save, "compile_with_lithedit", compile_run)
    assert tools.validate()["ok"]
    assert not outputs[0].exists()
    for _ in range(6):
        assert not tools.finish_job("check")["ok"]
    assert [folder for folder in outputs if folder.exists()] == outputs[-5:]


def test_job_log_caps_arguments_and_rotates(tools, tmp_path):
    tools.log_path = tmp_path / "job.jsonl"
    tools.find_objects(model="x" * 10000)
    args = json.loads(tools.log_path.read_text())["args"]
    assert len(json.dumps(args).encode()) <= 4096
    with tools.log_path.open("ab") as log:
        log.truncate(10_000_000)
    tools.map_status()
    assert tools.log_path.stat().st_size < 4096
    assert len(list(tmp_path.glob("job.jsonl*"))) == 2


def test_capture_and_drawn_share_retention(tools):
    from PIL import Image
    from agent_capture import Capture
    import os

    folder = edit_config.ROOT / "build/agent-views"
    folder.mkdir(parents=True)
    for index in range(200):
        stem = f"{index:032x}" if index % 2 else f"Map-20260101T0000{index//4:02d}.{index:06d}Z-drawn"
        path = folder / (stem + ".png")
        path.touch()
        os.utime(path, (index + 1, index + 1))

    def viewer(line, relative):
        Image.new("RGB", (8, 4)).save(edit_config.ROOT / relative)
        return f"capture-done {relative}"

    tools.capture = Capture(viewer)
    assert tools.view()["kind"] == "real"
    assert len(list(folder.glob("*.png"))) == 200
    assert tools.view(kind="drawn", size=256)["ok"]
    assert len(list(folder.glob("*.png"))) == 200


@pytest.mark.parametrize("failure", [OSError("compiler launch failed"), ImportError("missing checker")])
def test_required_validation_failure_is_incomplete(tools, tmp_path, monkeypatch, failure):
    tools.session.base = tmp_path / "Base.lta"
    monkeypatch.setattr(tools.session, "_source_findings", lambda *args: [])

    def unavailable(*args, **kwargs):
        raise failure

    monkeypatch.setattr(edit_save, "compile_with_lithedit", unavailable)
    for result in (tools.validate(), tools.finish_job("checked")):
        assert not result["ok"]
        assert result["complete"] is False
        assert str(failure) in result["error"]

def test_job_log_rotates_at_size_limit(tools, tmp_path):
    tools.log_path = tmp_path / "job.jsonl"
    with tools.log_path.open("wb") as log:
        log.truncate(10_000_000)
    tools.map_status()
    assert tools.log_path.stat().st_size < 4096
    assert len(list(tmp_path.glob("job.jsonl*"))) == 2


def test_missing_movement_checker_marks_validation_incomplete(tools, tmp_path, monkeypatch):
    import editor_validation
    import source_gates

    tools.session.base = tmp_path / "Base.lta"
    monkeypatch.setattr(tools.session, "_source_findings", lambda *args: [])
    monkeypatch.setattr(source_gates, "render_problems", lambda path: [])
    monkeypatch.setattr(edit_save, "compile_with_lithedit", lambda *a, **kw:
                        edit_save.CompileResult(True, "", dat=tmp_path / "preview.dat"))

    def unavailable(*args):
        raise ImportError("movement dependency missing")

    monkeypatch.setattr(editor_validation, "_movement_findings", unavailable)
    result = tools.finish_job("checked")
    assert not result["ok"]
    assert result["complete"] is False
    assert "movement dependency missing" in result["error"]

def test_job_summary_is_bounded_in_audit_log(tools, tmp_path):
    tools.log_path = tmp_path / "job.jsonl"
    assert tools.finish_job("x" * 10000)["ok"]
    event = json.loads(tools.log_path.read_text().splitlines()[0])
    assert len(json.dumps(event["summary"]).encode()) <= 4096


def test_map_without_base_reports_incomplete_validation(tools, tmp_path):
    tools.session.target = tmp_path / "Room.lta"
    result = tools.validate()
    assert not result["ok"]
    assert result["complete"] is False
    assert "base" in result["error"].casefold()

def test_failed_gate_process_leaves_compiled_validation_incomplete(tools, tmp_path, monkeypatch):
    tools.session.base = tmp_path / "Base.lta"
    monkeypatch.setattr(tools.session, "_source_findings", lambda *args: [])
    monkeypatch.setattr(edit_save, "compile_with_lithedit", lambda *args, **kwargs:
                        edit_save.CompileResult(False, "World checks FAIL. See checks.txt."))
    result = tools.validate()
    assert not result["ok"]
    assert result["complete"] is False
    assert "World checks FAIL" in result["error"]


def test_find_surfaces_pages_and_filters_by_kind_and_box(tools):
    doc = tools.session.doc
    doc._properties[2]["Type"] = "Blocker"
    box = [[-65, -17, -65], [65, 1, 65]]
    first = tools.find_surfaces(kind="blocker", box=box, limit=1)
    second = tools.find_surfaces(kind="blocker", box=box, offset=first["next_offset"])
    assert first["tags"] == "missing"
    assert first["total"] == second["total"] == 6
    assert first["items"][0]["map_text"] == {"brush_name": "Floor"}
    assert [item["face_index"] for item in first["items"] + second["items"]] == list(range(6))
    assert all(item["brush_id"] == 2 and item["kind"] == "blocker" and item["bounds"]
               for item in first["items"] + second["items"])
    assert tools.find_surfaces(kind="never-drawn")["total"] == 0
    assert tools.find_surfaces(box=[[1000] * 3, [1001] * 3])["total"] == 0


def test_clean_validation_reports_surface_info_without_issues(tools, monkeypatch):
    monkeypatch.setattr(tools.session, "_source_findings", lambda *args: [])
    result = tools.validate()
    assert result["ok"]
    assert result["total"] == result["errors"] == 0
    assert [(row["severity"], row["label"]) for row in result["findings"]] == [("info", "Surfaces")]


def test_undo_steps_stop_at_user_step(tools):
    session = tools.session
    session.handle("object-move 3 16 0 0")
    for _ in range(2):
        assert tools.move(3, [16, 0, 0])["ok"]
    for invalid in (0, 51, True, 1.5):
        assert not tools.undo(invalid)["ok"]
    result = tools.undo(3)
    assert not result["ok"]
    assert result["undone"] == 2
    assert session.last_undo_author() == "user"
    assert len(session._redo) == 2


def test_history_targets_keep_individual_steps(tools):
    session = tools.session
    assert tools.move(3, [16, 0, 0])["ok"]
    assert tools.move(3, [16, 0, 0])["ok"]
    first = session.history_rows()[0][0]
    assert any("refused" in line for line in session.handle_as("agent", f"undo-to {first}"))
    session.handle(f"undo-to {first}")
    assert len(session._undo) == 0 and len(session._redo) == 2
    second = session.history_rows()[-1][0]
    session.handle(f"redo-to {second}")
    assert len(session._undo) == 2 and len(session._redo) == 0
    assert all(row[3] == "agent" for row in session.history_rows())
    assert any("history" in line for line in session.handle("undo-to 999"))
    assert len(session._undo) == 2


def test_user_focus_headless_and_live(tools):
    session = tools.session
    session.bookmarks["2"] = [1, 2, 3, 4, 5]
    assert tools.user_focus()["last_pick"] is None
    session.handle("face-ray 0 80 -32 0 -1 0")
    result = tools.user_focus()
    assert result["selection"]["brush_ids"] == [session.selected]
    assert result["selection"]["face"] == session.selected_face
    assert result["last_pick"]["node_id"] == session.selected
    assert result["last_pick"]["point"] == [0, 0, -32]
    assert result["camera"] is None
    assert result["bookmarks"] == {"2": [1, 2, 3, 4, 5]}
    tools.viewer_focus = lambda: ({"eye": [1, 2, 3], "target": [1, 2, 4]}, [3])
    result = tools.user_focus()
    assert result["camera"]["eye"] == [1, 2, 3]
    assert result["selection"]["object_ids"] == [3]


def test_history_is_bounded_and_labels_cannot_inject_commands(tools, monkeypatch):
    session = tools.session
    for index in range(100):
        assert tools.move(3, [16 if index % 2 == 0 else -16, 0, 0])["ok"]
    item = tools.list_placeables()["items"][0]["item"]
    monkeypatch.setattr(session, "_model_reference", lambda actor: 'test"\\\nundo-to 1')
    assert tools.place_model(item, [1, 2, 3])["ok"]

    rows = session.history_rows()
    lines = session.history_lines()
    assert len(rows) == 100 and rows[0][0] == 2
    assert rows[0][2] == "Move 1 object"
    assert len(lines) == 101 and lines[0] == "history-clear"
    _, _, _, owner, token = lines[-1].split()
    assert owner == "agent"
    assert bytes.fromhex(token.strip('"')).decode() == rows[-1][2]
    assert "undo-to 1" in rows[-1][2]
    assert all("\n" not in line for line in lines)


def test_history_stops_after_a_failed_step(tools, monkeypatch):
    session = tools.session
    for _ in range(3):
        assert tools.move(3, [16, 0, 0])["ok"]
    oldest = session.history_rows()[0][0]
    history = session._history

    def fail_second(command):
        if len(session._redo) == 1:
            raise ValueError("test failure")
        return history(command)

    monkeypatch.setattr(session, "_history", fail_second)
    assert "status undo stopped: test failure" in session.handle(f"undo-to {oldest}")
    assert len(session._undo) == 2 and len(session._redo) == 1


def test_viewport_pick_updates_only_from_valid_user_commands(tools):
    session = tools.session
    session.handle("object-pick 3 1 2 3")
    expected = {"node_id": 3, "point": [1, 2, 3]}
    assert tools.user_focus()["last_pick"] == expected
    assert session.handle("object-pick 3 1 nan 3")[0].startswith("status ")
    assert session.handle("undo-to -1")[0].startswith("status malformed")
    session.handle_as("agent", "object-pick 3 4 5 6")
    assert tools.user_focus()["last_pick"] == expected
    session.handle("ray 0 80 -32 0 1 0")
    assert tools.user_focus()["last_pick"] is None


@pytest.mark.parametrize("line", [
    "focus-state 0123456789abcdef 0 0 0 0 0 1 -1",
    "focus-state 0123456789abcdeg 0 0 0 0 0 1",
    "focus-state 0123456789abcdef 0 0 0 0 0",
    "focus-state 0123456789abcdef 0 0 0 0 0 nan",
])
def test_invalid_viewer_focus_reply(line):
    from edit_protocol import parse_editor_command

    with pytest.raises(ValueError, match="malformed editor command: focus-state"):
        parse_editor_command(line)
