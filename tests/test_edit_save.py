import os
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "checks")]  # as edit_session.py does

import edit_config
import edit_save
from edit_document import EditSession
from edit_save import CompileResult
from lta_edit import LtaDocument


@pytest.fixture
def edit(tmp_path, monkeypatch):
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    worlds = tmp_path / "dedit_project" / "Worlds"
    base = worlds / "fomr" / "Room.lta"
    target = worlds / "user" / "Copy.lta"
    original = (ROOT / "tests/fixtures/lta_room_compact.lta").read_bytes()
    for path in (base, target):
        path.parent.mkdir(parents=True)
        path.write_bytes(original)
    session = EditSession(LtaDocument(original), target=target, base=base)
    session.selected = 2
    session.handle("move +1")
    return session, target, base, original


def test_save_refuses_outside_user_worlds(edit):
    session, _, base, original = edit
    compile = Mock()
    assert session.save(base, base, compile)[0].startswith("status Refusing")
    assert base.read_bytes() == original
    compile.assert_not_called()


def test_save_writes_atomically_and_backs_up(edit, tmp_path, monkeypatch):
    session, target, base, original = edit
    expected = session.doc.to_bytes()
    replace = os.replace
    backups = tmp_path / "build/editor-backups/Copy"
    staged_path = tmp_path / "build/editor-state/staged/Copy.lta"

    def observe(source, destination):
        if Path(destination) == staged_path:
            replace(source, destination)
            return
        if Path(destination).parent == backups:
            assert Path(source).read_bytes() == original
            replace(source, destination)
            return
        assert Path(source).parent == target.parent
        assert Path(source).read_bytes() == expected
        assert Path(destination) == target
        assert target.read_bytes() == original
        (backup,) = backups.glob("*.lta")
        assert backup.stem.endswith("Z")
        assert backup.read_bytes() == original
        replace(source, destination)

    monkeypatch.setattr(edit_save.os, "replace", observe)

    def compile(staged):
        assert staged == staged_path
        assert staged.read_bytes() == expected
        assert target.read_bytes() == original
        assert not list(backups.glob("*.lta"))
        return CompileResult(True, "")

    assert session.save(target, base, compile)[-1] == "rebuild"
    assert target.read_bytes() == expected
    assert [path.read_bytes() for path in backups.glob("*.lta")] == [original]
    assert not staged_path.exists()


def test_save_blocked_by_gate(edit, monkeypatch):
    session, target, base, original = edit
    moved = session.doc
    edited = session.doc.to_bytes()
    session.doc = LtaDocument(edited.replace(b'"Visible" () (data 1)',
                                             b'"Visible" () (data 0)', 1))
    compile = Mock()
    assert session.save(target, base, compile) == [
        "status brush properties: Floor: changed Visible"
    ]
    assert target.read_bytes() == original
    compile.assert_not_called()

    session.doc = moved

    def bad_lighting(args, **kwargs):
        assert target.read_bytes() == original
        assert (edit_config.ROOT / "build/editor-state/staged/Copy.lta").read_bytes() == edited
        assert args[-7:] == ["-Profile", "Preview", "-Base", "Room", "-Quick",
                             "-EditorLock", "-StagedSource"]
        return edit_save.subprocess.CompletedProcess(
            args, 1, "FAIL lighting coverage: 0% lit\n"
                     "Error: World checks FAIL. See checks.txt.\n")

    monkeypatch.setattr(edit_save.subprocess, "run", bad_lighting)
    assert session.handle("save") == ["status World checks FAIL. See checks.txt."]
    assert target.read_bytes() == original
    assert session.dirty
    assert not list((edit_config.ROOT / "build/editor-backups").rglob("*.lta"))
    assert not (edit_config.ROOT / "build/editor-state/staged/Copy.lta").exists()


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit, ValueError])
def test_aborted_compile_leaves_original_source(edit, tmp_path, error):
    session, target, base, original = edit

    def compile(*args):
        raise error

    with pytest.raises(error):
        session.save(target, base, compile)
    assert target.read_bytes() == original
    assert not list((tmp_path / "build/editor-backups").rglob("*.lta"))
    assert not (tmp_path / "build/editor-state/staged/Copy.lta").exists()


def test_save_preserves_external_change_and_staged_copy(edit, tmp_path):
    session, target, base, _ = edit
    staged = tmp_path / "build/editor-state/staged/Copy.lta"

    def compile(*args):
        target.write_bytes(b"external edit")
        return CompileResult(True, "")

    assert session.save(target, base, compile) == [
        f"status map changed on disk during compile; nothing was saved. Staged copy: {staged}"
    ]
    assert target.read_bytes() == b"external edit"
    assert staged.read_bytes() == session.doc.to_bytes()
    assert not list((tmp_path / "build/editor-backups").rglob("*.lta"))


def test_compile_failure_keeps_source_saved_and_reports(edit, tmp_path):
    session, target, base, original = edit
    expected = session.doc.to_bytes()
    assert session.save(target, base, lambda staged: CompileResult(False, "packer failed")) == [
        "status saved source, build failed: viewer still shows the previous build"
    ]
    assert target.read_bytes() == expected
    assert [path.read_bytes() for path in (tmp_path / "build/editor-backups").rglob("*.lta")] == [original]
    assert not (tmp_path / "build/editor-state/staged/Copy.lta").exists()


def test_build_lock_busy(edit):
    session, target, base, _ = edit
    compile = Mock()
    with edit_save._build_lock(target.stem):
        assert session.save(target, base, compile) == [
            "status Another compile or handover is running for Copy."
        ]
    compile.assert_not_called()
    assert target.read_bytes() != session.doc.to_bytes()
    assert session.dirty


def test_success_emits_rebuild(edit, monkeypatch):
    session, target, _, _ = edit
    compile = Mock(return_value=CompileResult(True, ""))
    monkeypatch.setattr(edit_save, "compile_with_lithedit", compile)
    assert session.handle("save") == ["status saved", "rebuild"]
    compile.assert_called_once_with(
        "Copy", base_name="Room", editor_lock=True,
        staged_source=edit_config.ROOT / "build/editor-state/staged/Copy.lta",
    )
    assert target.read_bytes() == session.doc.to_bytes()
    assert not session.dirty


def test_editor_compile_requests_quick_checks(monkeypatch):
    run = Mock(return_value=edit_save.subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(edit_save.subprocess, "run", run)
    assert edit_save.compile_with_lithedit("Copy", base_name="Room").ok
    assert "-Quick" in run.call_args.args[0]


def test_compile_rejects_wrong_staged_source(edit, monkeypatch):
    _, target, _, _ = edit
    run = Mock()
    monkeypatch.setattr(edit_save.subprocess, "run", run)
    with pytest.raises(ValueError, match="Expected a staged save source"):
        edit_save.compile_with_lithedit("Copy", base_name="Room", editor_lock=True,
                                        staged_source=target)
    run.assert_not_called()
