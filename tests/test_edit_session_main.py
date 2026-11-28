from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "checks")]
import edit_config
import edit_save
import edit_session


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    worlds = tmp_path / "dedit_project/Worlds"
    original = (ROOT / "tests/fixtures/lta_room_compact.lta").read_bytes()
    base = worlds / "fomr/Room.lta"
    target = worlds / "user/RoomEdit.lta"
    for path in (base, target):
        path.parent.mkdir(parents=True)
        path.write_bytes(original)
    return target, base, original


def fake_launcher(tmp_path, *scripts):
    commands = iter(scripts)

    def launch(start, reload_root):
        return [sys.executable, "-I", "-u", "-c", next(commands),
                str(start) if start else ""], tmp_path

    return launch


MOVE = '''
print("ray 0 80 -32 0 -1 0")
assert input().startswith("select 2 ")
assert input().startswith("outline ")
print("move +1")
assert input().startswith("outline ")
'''


def test_relaunch_after_rebuild_keeps_pose_and_undo(world, tmp_path, monkeypatch, capsys):
    from edit_lock import read_lock
    import viewer_pump

    target, base, original = world
    published_pipes = []
    pump = viewer_pump._pump_viewer

    def inspect_pipe(*args, link):
        info = read_lock(target.stem)
        assert info["pipe"] == link.info["pipe"]
        assert info["authkey"] == link.info["authkey"]
        published_pipes.append(info["pipe"])
        return pump(*args, link=link)

    monkeypatch.setattr(viewer_pump, "_pump_viewer", inspect_pipe)
    monkeypatch.setattr(edit_save, "compile_with_lithedit",
                        lambda *args, **kwargs: edit_session.CompileResult(True, ""))
    launch = fake_launcher(tmp_path, MOVE + '''
print("rotation-snap 45")
assert input() == "rotation-snap 45"
print("scale-snap 25")
assert input() == "scale-snap 25"
print("save")
assert input() == "status saved"
assert input() == "rebuild"
print("camera 10 20 30 0 0")
raise SystemExit(3)
''', '''
from pathlib import Path
import sys
assert Path(sys.argv[1]).read_text().splitlines() == [
    "position 10 20 30", "forward 0 0 1", "up 0 1 0"]
assert input() == "step 16"
assert input() == "rotation-snap 45"
assert input() == "scale-snap 25"
assert input().startswith("select 2 ")
assert input().startswith("outline ")
print("undo")
assert input().startswith("outline ")
''')
    assert edit_session.run_session(target, base, launch, tmp_path) == 0
    assert len(set(published_pipes)) == len(published_pipes) == 2
    assert read_lock(target.stem) is None
    expected = edit_session.LtaDocument(original)
    expected.move_brush(2, 16)
    assert target.read_bytes() == expected.to_bytes()
    assert "unsaved edits" in capsys.readouterr().err


def test_viewer_closed_without_save_writes_nothing(world, tmp_path, capsys):
    target, base, original = world
    before = target.stat().st_mtime_ns
    assert edit_session.run_session(target, base, fake_launcher(tmp_path, MOVE), tmp_path) == 0
    assert target.read_bytes() == original
    assert target.stat().st_mtime_ns == before
    assert not (tmp_path / "build/editor-backups").exists()
    assert "unsaved edits" in capsys.readouterr().err


def test_viewer_crash_exits_session_cleanly(world, tmp_path, capsys):
    target, base, original = world
    launch = fake_launcher(tmp_path, MOVE + """
import os
from pathlib import Path
import sys
Path(os.environ["LITHEDIT_DUMP_PATH"]).write_bytes(b"MDMP")
print("Unhandled exception, viewer minidump written", file=sys.stderr)
raise SystemExit(42)
""")
    assert edit_session.run_session(target, base, launch, tmp_path) == 42
    assert target.read_bytes() == original
    diagnostic = capsys.readouterr().err
    assert "unsaved edits" in diagnostic
    assert "Viewer exited with code 42. Unhandled exception, viewer minidump written" in diagnostic
    log = Path(diagnostic.split("Viewer log: ", 1)[1].splitlines()[0])
    assert "Unhandled exception" in log.read_text()
    dump = log.with_suffix(".dmp")
    assert f"Viewer dump: {dump}" in diagnostic
    assert dump.read_bytes() == b"MDMP"


def test_fomr_map_opens_user_copy(world, tmp_path, monkeypatch):
    target, base, original = world
    target.unlink()
    launch = fake_launcher(tmp_path, MOVE)
    monkeypatch.setattr(edit_session, "viewer_launch", lambda *args: launch)
    assert edit_session.main(["fomr/Room", "--snapshot-resources", str(tmp_path)]) == 0
    assert target.read_bytes() == base.read_bytes() == original
    target.write_bytes(b"existing edits")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert edit_session.main(["fomr/Room", "--snapshot-resources", str(tmp_path)]) == 1
    assert target.read_bytes() == b"existing edits"



@pytest.mark.parametrize("invalid", [False, True], ids=["missing", "invalid"])
def test_model_preset_source_warning_once(world, tmp_path, invalid):
    target, base, _ = world
    source = tmp_path / "Object.lto"
    if invalid:
        source.write_bytes(b"invalid PE")
    launch = fake_launcher(tmp_path, """
print("ui-state")
assert input() == "dirty 0"
assert input() == "details none"
warning = input()
assert warning.startswith("status-error Could not load model presets from ")
assert "Object.lto" in warning
print("ui-state")
assert input() == "dirty 0"
assert input() == "details none"
print("ui-state")
assert input() == "dirty 0"
""")
    assert edit_session.run_session(target, base, launch, tmp_path) == 0


def test_ui_pipe_reports_details_dirty_state_and_save_completion(world, tmp_path, monkeypatch):
    target, base, original = world
    monkeypatch.setattr(edit_save, "compile_with_lithedit",
                        lambda *args, **kwargs: edit_session.CompileResult(False, "Build failed", rollback=True))
    launch = fake_launcher(tmp_path, '''
print("ui-state")
assert input() == "dirty 0"
assert input() == "details none"
assert input().startswith("status-error Could not load model presets from ")
print("ray 0 80 -32 0 -1 0")
assert input() == "status-clear"
assert input() == "select 2 Floor"
assert input().startswith("outline ")
assert input() == "details 0 -8 0 128 16 128"
assert input() == 'type "Normal"'
assert input() == 'lighting "Lightmap"'
assert input().startswith("texture ")
assert input() == "preview 12 0 0 0"
for _ in range(12):
    assert input().startswith("preview-triangle ")
print("set-centre 16 16 32")
assert input() == "dirty 1"
assert input().startswith("outline ")
assert input() == "details 16 16 32 128 16 128"
assert input().startswith("type ")
assert input().startswith("lighting ")
assert input().startswith("texture ")
assert input() == "preview 12 16 24 32"
for _ in range(12):
    assert input().startswith("preview-triangle ")
assert input() == "history-clear"
assert input() == 'history-row 1 undo you "5365742063656e747265"'
print("save")
assert input() == "save-complete"
assert input() == "status-error Build failed"
print("undo")
assert input() == "status-clear"
assert input() == "dirty 0"
assert input().startswith("outline ")
''')
    assert edit_session.run_session(target, base, launch, tmp_path) == 0
    assert target.read_bytes() == original


def test_save_waits_for_reload_ack_before_clearing_preview(world, tmp_path, monkeypatch):
    target, base, original = world
    dat = tmp_path / "checked.dat"
    dat.write_bytes(b"compiled world")
    monkeypatch.setattr(edit_save, "compile_with_lithedit",
                        lambda *args, **kwargs: edit_session.CompileResult(True, "", dat=dat))
    launch = fake_launcher(tmp_path, MOVE + """
print("save")
assert input().startswith("reload worlds\\\\lithedit_reload_")
print("reload-ready")
reply = input()
assert reply == "preview none", reply
assert input() == "save-complete"
reply = input()
assert reply == "status saved", reply
print("list-brushes")
assert input() == "brush-list 3"
while input() != "brush-list-end":
    pass
print("brush-list-ready 3")
print("undo")
assert input().startswith("outline ")
""")
    assert edit_session.run_session(target, base, launch, tmp_path) == 0
    assert target.read_bytes() != original

def test_stale_session_cannot_overwrite_saved_source(world):
    target, base, original = world
    first = edit_session.EditSession(edit_session.LtaDocument(original), target=target, base=base)
    stale = edit_session.EditSession(edit_session.LtaDocument(original), target=target, base=base)
    first.doc.move_brush(2, 16)
    stale.doc.move_brush(2, 32)
    assert first.save(target, base, lambda staged: edit_session.CompileResult(True, ""))[0] == "status saved"
    assert stale.save(target, base, lambda staged: pytest.fail("compiled stale source")) == [
        "status map changed on disk since you opened it; reload or save as"
    ]
    assert target.read_bytes() == first.doc.to_bytes()


@pytest.mark.parametrize("boundary", ["gate", "backup", "replace", "compile"])
def test_save_fault_boundaries(world, monkeypatch, boundary):
    target, base, original = world
    session = edit_session.EditSession(edit_session.LtaDocument(original), target=target, base=base)
    session.doc.move_brush(2, 16)
    if boundary == "gate":
        monkeypatch.setattr(edit_save, "brush_property_problems", lambda *_: ["rejected candidate"])
    replace = edit_save.os.replace

    def fail_replace(source, destination):
        if (boundary == "backup" and destination.parent == edit_config.ROOT / "build/editor-backups/RoomEdit"
                or boundary == "replace" and destination == target):
            raise OSError(boundary + " failed")
        replace(source, destination)

    monkeypatch.setattr(edit_save.os, "replace", fail_replace)

    def compile_candidate(staged):
        raise OSError("compiler failed")

    replies = session.save(target, base, compile_candidate)
    assert session.dirty
    if boundary == "compile":
        assert replies == ["status saved source, build failed: viewer still shows the previous build"]
        assert target.read_bytes() == session.doc.to_bytes()
    else:
        assert target.read_bytes() == original

def test_oversized_pipe_line_is_drained_before_next_command():
    from io import BytesIO

    stream = BytesIO(b"x" * (edit_session.PROTOCOL_LINE_LIMIT + 12) + b"\nstep 16\n")
    oversized, next_line = edit_session.read_editor_lines(stream)
    with pytest.raises(ValueError, match="too long"):
        edit_session.parse_editor_command(oversized)
    assert edit_session.parse_editor_command(next_line) == ("step", "16")

def test_save_gates_degenerate_candidate_before_publish(world):
    target, base, original = world
    session = edit_session.EditSession(edit_session.LtaDocument(original), target=target, base=base)
    session.doc = edit_session.LtaDocument(original.replace(b"(f 3 2 1 0)", b"(f 1 1 1)", 1))
    reply = session.save(target, base, lambda staged: pytest.fail("compiled a degenerate candidate"))
    assert reply == ["status 1 face(s) have no usable area"]
    assert target.read_bytes() == original

def test_save_and_validate_refuse_worlds_user_junction(world, monkeypatch):
    import subprocess

    target, base, original = world
    outside = target.parent.with_name("redirected")
    target.parent.rename(outside)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(target.parent), str(outside)],
                   check=True, capture_output=True)
    session = edit_session.EditSession(edit_session.LtaDocument(original), target=target, base=base)
    session.doc.move_brush(2, 16)
    assert "reparse point" in session.save(target, base, lambda staged: pytest.fail("compiled junction"))[0]

    def no_compile(*args, **kwargs):
        pytest.fail("compiled through junction")

    monkeypatch.setattr(edit_save, "compile_with_lithedit", no_compile)
    findings = session._validate_snapshot(session.doc.to_bytes(), original, base, None)
    assert len(findings) == 1 and "reparse point" in findings[0].message
    assert [path.name for path in outside.iterdir()] == [target.name]
    assert (outside / target.name).read_bytes() == original


def test_invalid_bookmark_warning_is_sent_only_once(world, tmp_path):
    target, base, _ = world
    bookmarks = tmp_path / "build/editor-state/RoomEdit.bookmarks.json"
    bookmarks.parent.mkdir(parents=True)
    bookmarks.write_text('{"3": [0, 0, 0, 0, Infinity]}')
    launch = fake_launcher(tmp_path, """print("ui-state")
assert input() == "dirty 0"
assert input() == "details none"
assert input().startswith("status-error Could not load model presets from ")
assert input() == "status-error Ignored invalid camera bookmarks"
print("ui-state")
assert input() == "dirty 0"
assert input() == "details none"
print("bookmark-jump 3")
assert input() == "status-clear"
assert input() == "editor-notice No bookmark 3"
""")
    assert edit_session.run_session(target, base, launch, tmp_path) == 0

def test_live_pump_shares_viewer_replies_and_protects_user_undo(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from agent_link import AgentLink, LiveClient
    from edit_document import EditSession
    from editor_models import ViewportModels
    from lta_edit import LtaDocument
    from test_edit_session import placement_fixture_with_floor
    from viewer_pump import _pump_viewer

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    session = EditSession(LtaDocument(placement_fixture_with_floor()))
    session.viewport_models = ViewportModels(tmp_path)
    script = """
import sys
from pathlib import Path
print("ui-state")
print("object-pick 3 16 32 48")
print("object-selection-edit 3 translate 16 0 0")
with Path(sys.argv[1]).open("w", buffering=1) as transcript:
    for line in sys.stdin:
        transcript.write(line)
        if line.startswith("get-focus "):
            key = line.split()[1]
            print("focus-state " + "0" * 16 + " 9 9 9 9 9 9")
            print(f"focus-state {key} 1 2 3 1 2 4 3")
        if line.startswith("status Agent: move"):
            print("undo")
        if line.startswith("status Undo (agent):"):
            print("undo")
        if line.startswith("status Undo (you):"):
            break
"""
    transcript = tmp_path / "transcript.txt"
    args = [sys.executable, "-I", "-u", "-c", script, str(transcript)]
    with AgentLink("Room") as link, ThreadPoolExecutor() as pool:
        pump = pool.submit(_pump_viewer, args, tmp_path, session, tmp_path, "",
                           tmp_path / "viewer.log", link=link)
        if pump.done():
            pump.result()
        client = LiveClient(link.info, "Room")
        try:
            # Wait for the user edit reply before requesting agent undo.
            from time import monotonic, sleep
            deadline = monotonic() + 3
            while not transcript.exists() or not any(
                "object-pose " in row for row in transcript.read_text().splitlines()
            ):
                if pump.done():
                    pump.result()
                assert monotonic() < deadline
                sleep(0.01)
            focus = client.call("user_focus", {})
            assert focus["camera"] == {"eye": [1, 2, 3], "target": [1, 2, 4]}
            assert focus["last_pick"] == {"node_id": 3, "point": [16, 32, 48]}
            assert focus["selection"] == {"brush_ids": [], "object_ids": [3], "face": None, "faces": []}
            assert "refused" in client.call("undo", {})["error"]
            assert client.call("move", {"ids": [3], "delta": [16, 0, 0]})["ok"]
        finally:
            client.close()
        assert pump.result(timeout=3)[0] == 0
    viewer_replies = transcript.read_text().splitlines()
    assert sum(row.startswith("object-pose 3 ") for row in viewer_replies) == 4
    assert viewer_replies.count("dirty 1") == 1
    assert "status Undo (agent): moved 1 object" in viewer_replies
    assert "status Undo (you): moved 1 object" in viewer_replies
    assert session.last_undo_author() is None

@pytest.mark.parametrize("late", [False, True], ids=["within-deadline", "after-deadline"])
def test_live_save_waits_for_viewer_reload_ack(world, tmp_path, monkeypatch, late):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic, sleep
    from agent_link import AgentLink, LiveClient
    from edit_document import EditSession
    from editor_models import ViewportModels
    from viewer_pump import _pump_viewer

    target, base, original = world
    session = EditSession(edit_session.LtaDocument(original), target=target, base=base)
    session.viewport_models = ViewportModels(tmp_path)
    session.handle("ray 0 80 -32 0 -1 0")
    session.handle("move +1")
    packed = tmp_path / "checked.dat"
    packed.write_bytes(b"compiled world")
    release_compile = Event()

    def compile_world(*args, **kwargs):
        if late:
            assert release_compile.wait(5)
        return edit_session.CompileResult(True, "", dat=packed)

    monkeypatch.setattr(edit_save, "compile_with_lithedit", compile_world)

    acknowledge = tmp_path / "ack"
    script = """
from pathlib import Path
import sys
from time import monotonic, sleep
assert input().startswith("reload worlds\\\\lithedit_reload_")
assert input() == "status Agent: save compiled; viewer reload pending"
deadline = monotonic() + 5
while not Path(sys.argv[1]).exists():
    assert monotonic() < deadline
    sleep(0.01)
print("reload-ready")
assert input() == "preview none"
assert input() == "save-complete"
assert input() == "status saved"
"""
    args = [sys.executable, "-I", "-u", "-c", script, str(acknowledge)]
    with AgentLink("RoomEdit", **({"timeout": 0.15} if late else {})) as link, ThreadPoolExecutor() as pool:
        pump = pool.submit(_pump_viewer, args, tmp_path, session, tmp_path, "",
                           tmp_path / "viewer.log", link=link)
        client = LiveClient(link.info, "RoomEdit", timeout=5)
        try:
            result = client.call("save", {})
            if late:
                assert result["error"] == "editor did not answer"
                key = result["request_id"]
                assert client.call("request_status", {"request_id": key})["status"] == "running"
                release_compile.set()
                deadline = monotonic() + 3
                while (status := client.call("request_status", {"request_id": key}))["status"] != "done":
                    assert monotonic() < deadline
                    sleep(0.01)
                result = status["result"]
            assert result["ok"]
            assert result["status"] == "save compiled; viewer reload pending"
            assert client.call("map_status", {})["reload_pending"]
        finally:
            release_compile.set()
            acknowledge.touch()
            client.close()
        assert pump.result(timeout=5)[0] == 0
    assert session.pending_dat is None
    assert not session.dirty

def test_exact_box_sends_viewer_dirty_update(tmp_path, monkeypatch):
    from edit_document import EditSession
    from editor_models import ViewportModels
    from lta_edit import LtaDocument
    from test_edit_session import placement_fixture_with_floor
    from viewer_pump import _pump_viewer

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    (tmp_path / "Tex").mkdir()
    (tmp_path / "Tex/LithEditRoom.dtx").touch()
    session = EditSession(LtaDocument(placement_fixture_with_floor(), texture_root=tmp_path))
    session.viewport_models = ViewportModels(tmp_path)
    script = """
import json
import sys
from pathlib import Path
print("ui-state")
print("add-box-at 32 32 32 64 64 64 " + json.dumps("Tex" + chr(92) + "LithEditRoom.dtx"))
print("list-brushes")
with Path(sys.argv[1]).open("w", buffering=1) as transcript:
    for line in sys.stdin:
        transcript.write(line)
        if line.strip() == "brush-list-end":
            break
"""
    output = tmp_path / "transcript.txt"
    args = [sys.executable, "-I", "-u", "-c", script, str(output)]
    assert _pump_viewer(args, tmp_path, session, tmp_path, "", tmp_path / "viewer.log")[0] == 0
    assert session.dirty
    assert "dirty 1" in output.read_text().splitlines()


@pytest.mark.parametrize(("mode", "terminal"), [("on", "missing"), ("off", "off")])
def test_surfaces_toggle_replies_during_pending_reload(world, tmp_path, monkeypatch, mode, terminal):
    target, base, _ = world
    dat = tmp_path / "checked.dat"
    dat.write_bytes(b"compiled world")
    monkeypatch.setattr(edit_save, "compile_with_lithedit",
                        lambda *args, **kwargs: edit_session.CompileResult(True, "", dat=dat))
    launch = fake_launcher(tmp_path, MOVE + f"""
if "{mode}" == "off":
    print("surfaces on")
    assert input() == "surfaces-clear"
    assert input() == "surfaces-done 0 0 missing"
print("save")
assert input().startswith(r"reload worlds\\lithedit_reload_")
print("surfaces {mode}")
print("reload-ready")
reply = input()
assert reply == "surfaces-clear", reply
assert input() == "surfaces-done 0 0 {terminal}"
assert input() == "preview none"
assert input() == "save-complete"
assert input() == "status saved"
if "{mode}" == "on":
    assert input() == "surfaces-clear"
    assert input() == "surfaces-done 0 0 missing"
print("list-brushes")
assert input() == "brush-list 3"
""")
    assert edit_session.run_session(target, base, launch, tmp_path) == 0
