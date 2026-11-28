import hashlib
import json
import os
from pathlib import Path
import subprocess


def test_staging_recreates_game_and_hashes_modules(tmp_path):
    built = tmp_path / "game_modules"
    built.mkdir()
    module = built / "CShell.dll"
    module.write_bytes(b"from the build")
    staged = tmp_path / "game"
    staged.mkdir()
    (staged / "CShell.dll").write_bytes(b"old module")
    (staged / "stale.dll").touch()
    manifest = tmp_path / "staged_modules.json"
    script = Path(__file__).resolve().parents[1] / "tools" / "stage_modules.ps1"
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-Command",
         "$ErrorActionPreference='Stop'; . $env:LITHEDIT_TEST_SCRIPT; "
         "Stage-LitheditModules $env:LITHEDIT_TEST_OUTPUT $env:LITHEDIT_TEST_MANIFEST CShell.dll"],
        env={
            **os.environ,
            "LITHEDIT_TEST_SCRIPT": str(script),
            "LITHEDIT_TEST_OUTPUT": str(tmp_path),
            "LITHEDIT_TEST_MANIFEST": str(manifest),
        },
        check=True, capture_output=True, text=True,
    )
    assert list(staged.iterdir()) == [staged / module.name]
    assert (staged / module.name).read_bytes() == module.read_bytes()
    assert json.loads(manifest.read_text()) == {
        module.name: hashlib.sha256(module.read_bytes()).hexdigest(),
    }
