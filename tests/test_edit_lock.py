import json
import subprocess
import sys

import pytest

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

import edit_config


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)


def test_second_lock_is_refused():
    from edit_lock import SessionBusy, SessionLock

    with SessionLock("Room", "editor"):
        with pytest.raises(SessionBusy) as busy:
            with SessionLock("Room", "agent"):
                pytest.fail("acquired a second writer")
    assert busy.value.info["mode"] == "editor"


def test_dead_owner_lock_is_reclaimed():
    from edit_lock import SessionLock

    with subprocess.Popen([sys.executable, "-c", "pass"]) as process:
        process.wait()
        pid = process.pid
    lock = SessionLock("Room", "agent")
    lock.path.parent.mkdir(parents=True)
    lock.path.write_text(json.dumps(dict(lock.info, pid=pid)))
    with lock:
        assert json.loads(lock.path.read_text()) == lock.info


def test_release_keeps_foreign_lock():
    from edit_lock import SessionLock

    with SessionLock("Room", "editor") as lock:
        lock.path.write_text(json.dumps(dict(lock.info, pid=lock.info["pid"] + 1)))
    assert lock.path.exists()


def test_map_stem_must_be_plain():
    from edit_lock import SessionLock

    with pytest.raises(ValueError):
        SessionLock("../x", "agent")



def test_interrupted_lock_publication_is_reclaimed():
    from edit_lock import SessionLock

    lock = SessionLock("Room", "agent")
    lock.path.parent.mkdir(parents=True)
    lock.path.write_text('{"pid":')
    with lock:
        assert json.loads(lock.path.read_text()) == lock.info

def test_recycled_pid_lock_is_reclaimed():
    from edit_lock import SessionLock

    lock = SessionLock("Room", "agent")
    lock.path.parent.mkdir(parents=True)
    lock.path.write_text(json.dumps(dict(lock.info, created=1)))
    with lock:
        assert json.loads(lock.path.read_text()) == lock.info
        assert lock.info["created"] > 1
