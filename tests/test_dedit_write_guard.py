import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from hidden_process import run_hidden


ROOT = Path(__file__).resolve().parents[1]
EDITOR = ROOT / "build" / "workflow-tools" / "RelWithDebInfo" / "DEdit.exe"


def check_write_path(path, protected):
    return run_hidden(EDITOR, ["--check-write-path", path, protected], protected.parent)


def test_native_guard_blocks_junction_and_allows_user_world():
    assert EDITOR.is_file(), "Run tools/lithedit.ps1 setup to build DEdit first"
    user_worlds = ROOT / "dedit_project" / "Worlds" / "user"
    assert user_worlds.is_dir()

    with tempfile.TemporaryDirectory(prefix="c1-guard-", dir=ROOT / "build") as tmp:
        sandbox = Path(tmp)
        protected = sandbox / "protected"
        protected.mkdir()
        link = sandbox / "junction"
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "New-Item -ItemType Junction -Path $env:C1_LINK "
             "-Target $env:C1_TARGET -ErrorAction Stop"],
            env={**os.environ, "C1_LINK": str(link), "C1_TARGET": str(protected)},
            capture_output=True,
            check=True,
            timeout=15,
        )
        try:
            assert link.resolve() == protected
            assert check_write_path(link / "new.lta", protected) == 1
            assert check_write_path(user_worlds / f"{sandbox.name}.lta", protected) == 0
        finally:
            link.rmdir()


def test_edit_refuses_class_icons_junction_outside_project():
    with tempfile.TemporaryDirectory(prefix="c1-icons-", dir=ROOT / "build") as tmp:
        sandbox = Path(tmp)
        tools = sandbox / "tools"
        tools.mkdir()
        for name in ("lithedit.ps1", "guard.ps1"):
            shutil.copyfile(ROOT / "tools" / name, tools / name)
        project = sandbox / "dedit_project"
        worlds = project / "Worlds" / "user"
        worlds.mkdir(parents=True)
        (worlds / "Test.lta").touch()
        (project / "LithEdit.dep").touch()
        editor = sandbox / EDITOR.relative_to(ROOT)
        editor.parent.mkdir(parents=True)
        editor.touch()
        outside = sandbox / "outside"
        outside.mkdir()
        icons = project / "ClassIcons"

        # Stub the registry read in the child shell so the user's settings stay intact.
        # A sentinel editor file makes a missed refusal fail without opening a window.
        script = """
New-Item -ItemType Junction -Path $env:C1_LINK -Target $env:C1_TARGET -ErrorAction Stop | Out-Null
function Get-ItemProperty { [pscustomobject]@{ ClassIconsDir = 'ClassIcons' } }
& $env:C1_SCRIPT edit user/Test
exit $LASTEXITCODE
"""
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned",
                 "-Command", script],
                env={**os.environ, "C1_LINK": str(icons), "C1_TARGET": str(outside),
                     "C1_SCRIPT": str(tools / "lithedit.ps1")},
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert result.returncode == 1
            assert "ClassIconsDir resolves outside the DEdit project" in result.stderr
        finally:
            if icons.exists():
                icons.rmdir()

def test_native_guard_blocks_shipped_world_roots():
    assert EDITOR.is_file(), "Run tools/build_tools.ps1 -Workflow first"
    worlds = ROOT / "dedit_project" / "Worlds"
    with tempfile.TemporaryDirectory(prefix="world-guard-", dir=ROOT / "build") as tmp:
        results = {
            group: check_write_path(worlds / group / "GuardProbe.lta", Path(tmp))
            for group in ("fomr", "sdk", "user")
        }
    assert results == {"fomr": 1, "sdk": 1, "user": 0}
