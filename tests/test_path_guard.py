import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


@pytest.mark.parametrize("unc", [r"\\invalid\share\x", "//?/UNC/invalid/share/x"])
@pytest.mark.parametrize("powershell", [False, True])
def test_guard_refuses_unc(unc, powershell):
    _assert_refused(unc, powershell, "UNC")


@pytest.mark.parametrize("powershell", [False, True])
def test_guard_refuses_junction(tmp_path, monkeypatch, powershell):
    live = tmp_path / "Fake Live"
    live.mkdir()
    link = tmp_path / "alias"
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-Command",
         "New-Item -ItemType Junction -Path $env:LITHEDIT_TEST_LINK -Target $env:LITHEDIT_FORBIDDEN_ROOT"],
        env={**os.environ, "LITHEDIT_TEST_LINK": str(link), "LITHEDIT_FORBIDDEN_ROOT": str(live)},
        check=True, capture_output=True,
    )
    monkeypatch.setenv("LITHEDIT_FORBIDDEN_ROOT", str(live))
    try:
        _assert_refused((link / "missing" / "new.bmp").as_posix(), powershell, "live install")
    finally:
        link.rmdir()


def _assert_refused(path, powershell, message):
    if powershell:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-Command",
             "$ErrorActionPreference='Stop'; . ./tools/guard.ps1; Assert-LitheditPath $env:LITHEDIT_TEST_PATH"],
            env={**os.environ, "LITHEDIT_TEST_PATH": path}, capture_output=True, text=True,
        )
        assert result.returncode != 0
        assert message in result.stderr
    else:
        from guard import guard_path

        with pytest.raises(PermissionError, match=message):
            guard_path(path)


@pytest.mark.parametrize("tool, arguments", [
    ("gen_stub_classes.py", ["{live}", "unused.inc"]),
    ("gen_stub_classes.py", ["missing.json", "{live}"]),
    ("check_object_counts.py", ["{live}", "unused.json"]),
    ("check_object_counts.py", ["missing.log", "{live}"]),
    ("camera_file.py", ["{live}"]),
    ("compare_shot.py", ["missing.bmp", "unused.bmp", "{live}"]),
    ("which_world.py", ["missing-worlds", "{live}"]),
])
def test_cli_refuses_before_opening_inputs(tmp_path, tool, arguments):
    tools = Path(__file__).resolve().parents[1] / "tools"
    live = tmp_path / "live"
    live.mkdir()
    arguments = [arg.format(live=(live / "forbidden").as_posix()) for arg in arguments]
    result = subprocess.run(
        [sys.executable, "-I", str(tools / tool), *arguments],
        cwd=tmp_path,
        env={**os.environ, "LITHEDIT_FORBIDDEN_ROOT": str(live)},
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "Refusing a path in the live install" in result.stderr
