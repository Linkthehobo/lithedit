import re
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "build/engine/RelWithDebInfo/Lithtech.exe"


@pytest.mark.skipif(not ENGINE.is_file(), reason="offline engine build is absent")
@pytest.mark.parametrize("forward, yaw", [("0 0 1", 0), ("1 0 0", 1.5707963)])
def test_editor_rebuild_reports_start_pose(forward, yaw):
    proof = ROOT / "build/logs/editor-viewer-test"
    proof.mkdir(parents=True, exist_ok=True)
    start = proof / "start.camera.txt"
    start.write_text(f"position 100 200 300\nforward {forward}\nup 0 1 0\n")
    commands = proof / "commands.txt"
    commands.write_text(
        "select 2 Fixture Brush\noutline 1 90 200 400 110 200 400\n"
        "status checking rebuild\nget-focus 0123456789abcdef\nrebuild\n"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned",
         "-File", str(ROOT / "tools/run_world.ps1"), "-World", "TrainingCenter",
         "-LogDirectory", str(proof), "-EditorInput", str(commands),
         "-StartCam", str(start), "-TimeoutSeconds", "20"],
        cwd=ROOT, capture_output=True, text=True, timeout=40,
    )
    assert result.returncode == 0, result.stderr
    assert re.search(r"Loaded\s*:\s*True", result.stdout), result.stdout
    assert re.search(r"ExitCode\s*:\s*3\s*$", result.stdout, re.MULTILINE), result.stdout
    focus, camera = (proof / "TrainingCenter.stdout.log").read_text().splitlines()
    command, key, *values = focus.split()
    assert (command, key) == ("focus-state", "0123456789abcdef")
    target = [eye + axis for eye, axis in zip((100, 200, 300), map(float, forward.split()))]
    assert list(map(float, values)) == pytest.approx([100, 200, 300, *target])
    command, *pose = camera.split()
    assert command == "camera"
    assert list(map(float, pose)) == pytest.approx([100, 200, 300, yaw, 0])

@pytest.mark.skipif(not ENGINE.is_file(), reason="offline engine build is absent")
@pytest.mark.parametrize("world,expected", [
    ("TrainingCenter", "reload-ready"),
    ("LithEdit_missing_reload_fixture", "reload-failed StartGame failed"),
])
def test_editor_reloads_world_in_same_process(world, expected):
    proof = ROOT / "build/logs/editor-reload-test"
    proof.mkdir(parents=True, exist_ok=True)
    commands = proof / "commands.txt"
    commands.write_bytes(f"reload worlds\\{world}.dat\n".encode("ascii"))
    start = proof / "start.camera.txt"
    start.write_text("position 100 200 300\nforward 1 0 0\nup 0 1 0\n")
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned",
         "-File", str(ROOT / "tools/run_world.ps1"), "-World", "TrainingCenter",
         "-LogDirectory", str(proof), "-EditorInput", str(commands),
         "-StartCam", str(start), "-TimeoutSeconds", "5"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    log = (proof / "TrainingCenter.stdout.log").read_text().splitlines()
    assert log and log[0].startswith(expected), result.stdout
    if world != "TrainingCenter":
        assert re.search(r"ExitCode\s*:\s*3\s*$", result.stdout, re.MULTILINE), result.stdout
        command, *pose = log[1].split()
        assert command == "camera"
        assert list(map(float, pose)) == pytest.approx([100, 200, 300, 1.5707963, 0])


def test_editor_receives_object_catalog():
    if not ENGINE.is_file():
        pytest.skip("offline engine build is absent")
    proof = ROOT / "build/logs/editor-object-test"
    proof.mkdir(parents=True, exist_ok=True)
    commands = proof / "commands.txt"
    commands.write_text("object-list 2\nobject-row 17 466c6f6f72 4c69676874 1 2 3\n"
                        "object-row 22 - 4c69676874 -\nobject-list-end\nrebuild\n")
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned",
         "-File", str(ROOT / "tools/run_world.ps1"), "-World", "TrainingCenter",
         "-LogDirectory", str(proof), "-EditorInput", str(commands),
         "-TimeoutSeconds", "20"],
        cwd=ROOT, capture_output=True, text=True, timeout=40,
    )
    assert result.returncode == 0, result.stderr
    assert "object-list-ready 2" in (proof / "TrainingCenter.stdout.log").read_text().splitlines()
