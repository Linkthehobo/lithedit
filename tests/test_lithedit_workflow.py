import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess

import pytest


TOOLS = Path(__file__).resolve().parents[1] / "tools"


def cli(script, *args):
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-File", str(script), *args],
        cwd=script.parent.parent.parent, capture_output=True, text=True, timeout=30,
    )


def test_help_from_another_directory():
    result = cli(TOOLS / "lithedit.ps1", "-?")
    assert result.returncode == 0
    assert "LithEdit offline map workflow" in result.stdout


@pytest.mark.parametrize(("args", "message"), [
    (("fly", "CloneFac"), "Unknown command"),
    (("compile", "../CloneFac"), "Enter a map name"),
    (("compile", "CloneFac", "-Profile", "Fast"), "Use -Profile Terrain"),
    (("convert", "CloneFac", "-All"), "Choose a map name or -All"),
    (("list", "-Force"), "-All and -Force are only for convert"),
    (("view", "CloneFac", "-Unknown"), "Unknown argument"),
])
def test_bad_arguments(args, message):
    result = cli(TOOLS / "lithedit.ps1", *args)
    assert result.returncode != 0
    assert message in result.stderr


def junction(link, target):
    subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "New-Item -ItemType Junction -Path $env:WORKFLOW_TEST_LINK "
         "-Target $env:WORKFLOW_TEST_TARGET -ErrorAction Stop"],
        env={**os.environ, "WORKFLOW_TEST_LINK": str(link), "WORKFLOW_TEST_TARGET": str(target)},
        check=True, capture_output=True,
    )


@pytest.fixture
def conversion_project(tmp_path):
    root = tmp_path / "LithEdit project"
    tools = root / "tools"
    tools.mkdir(parents=True)
    shutil.copy(TOOLS / "guard.ps1", tools)
    snapshot = tmp_path / "snapshot" / "Worlds"
    snapshot.mkdir(parents=True)
    (snapshot / "CloneFac.dat").write_bytes(b"\x55\0\0\0")
    (root / "run" / "assets").mkdir(parents=True)
    link = root / "run" / "assets" / "Worlds"
    junction(link, snapshot)
    script = tools / "lithedit.ps1"
    lines = (TOOLS / script.name).read_text().splitlines()
    index = next(i for i, line in enumerate(lines) if line.startswith("$snapshot = "))
    quoted_snapshot = str(snapshot).replace("'", "''")
    lines[index] = f"$snapshot = '{quoted_snapshot}'"
    script.write_text("\n".join(lines))
    (tools / "convert_fomr_world.py").write_text(
        "from pathlib import Path\n"
        "import sys\n"
        "if sys.argv[1:] == ['--stamp']:\n"
        "    sys.exit(print('1+0123456789ab'))\n"
        "out = Path(__file__).parents[1] / 'dedit_project/Worlds/fomr/CloneFac.lta'\n"
        "out.parent.mkdir(parents=True, exist_ok=True)\n"
        "out.write_bytes(b'converted')\n"
    )
    try:
        yield root, script, snapshot
    finally:
        link.rmdir()


def test_conversion_refuses_overwrite_and_force_preserves_backup(conversion_project):
    root, script, snapshot = conversion_project
    output = root / "dedit_project" / "Worlds" / "fomr" / "CloneFac.lta"
    first = cli(script, "convert", "CloneFac")
    assert first.returncode == 0, first.stderr
    output.write_bytes(b"saved DEdit work")
    refused = cli(script, "convert", "CloneFac")
    assert refused.returncode != 0
    assert "already has an editable source" in refused.stderr
    assert output.read_bytes() == b"saved DEdit work"
    forced = cli(script, "convert", "CloneFac", "-Force")
    assert forced.returncode == 0, forced.stderr
    backups = list((root / "build" / "logs" / "CloneFac").glob("*/CloneFac.backup.lta"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == b"saved DEdit work"
    assert output.read_bytes() == b"converted"
    assert json.loads((root / "build/stamps.json").read_text()) == {
        "fomr/CloneFac": {
            "version": "1+0123456789ab",
            "sha256": hashlib.sha256(b"converted").hexdigest().upper(),
        },
    }
    assert (snapshot / "CloneFac.dat").read_bytes() == b"\x55\0\0\0"


def test_force_refuses_source_directory_link_to_snapshot(conversion_project):
    root, script, snapshot = conversion_project
    worlds = root / "dedit_project" / "Worlds"
    worlds.mkdir(parents=True)
    link = worlds / "fomr"
    junction(link, snapshot)
    try:
        result = cli(script, "convert", "CloneFac", "-Force")
        assert result.returncode != 0
        assert "Expected a local LithEdit path" in result.stderr
        assert list(snapshot.iterdir()) == [snapshot / "CloneFac.dat"]
    finally:
        link.rmdir()


def test_list_warns_about_stale_sources_without_writing(conversion_project):
    root, script, _ = conversion_project
    worlds = root / "dedit_project" / "Worlds" / "fomr"
    worlds.mkdir(parents=True)
    sources = {
        "Fresh": b"edited by DEdit, header gone",
        "Old": b"original bytes",
        "OldEdited": b"edited bytes",
        "Unknown": b'(world (header ((versioncode 2) (comment "LithEdit converter 1+abcdef123456"))))',
    }
    for name, content in sources.items():
        (worlds / f"{name}.lta").write_bytes(content)
    receipts = {
        f"fomr/{name}": {"version": version, "sha256": hashlib.sha256(b"original bytes").hexdigest()}
        for name, version in [("Fresh", "1+0123456789ab"), ("Old", "1+abcdef123456"),
                              ("OldEdited", "1+abcdef123456")]
    }
    receipt = root / "build/stamps.json"
    receipt.parent.mkdir()
    receipt.write_text(json.dumps(receipts))

    result = cli(script, "list")

    assert result.returncode == 0, result.stderr
    output = " ".join(result.stdout.split())
    assert "fomr/Old converted by an older converter (1+abcdef123456), unedited" in output
    assert r".\tools\lithedit.ps1 convert fomr/Old -Force" in output
    assert "fomr/OldEdited converted by an older converter (1+abcdef123456), edited since conversion" in output
    assert "-Force would discard edits" in output
    assert "convert fomr/OldEdited" not in output
    assert "fomr/Fresh converted by" not in output
    assert "fomr/Unknown converted by" not in output
    assert json.loads(receipt.read_text()) == receipts
    assert {p.stem: p.read_bytes() for p in worlds.iterdir()} == sources


def test_list_warns_when_workflow_tools_were_built_from_another_head(conversion_project):
    root, script, _ = conversion_project
    repo = root / "Jupiter"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
         "commit", "--allow-empty", "-qm", "Fixture"], cwd=repo, check=True,
    )
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    lines = script.read_text().splitlines()
    index = next(i for i, line in enumerate(lines) if line.startswith("$engineSource = "))
    lines[index] = "$engineSource = '" + str(repo).replace("'", "''") + "'"
    script.write_text("\n".join(lines))
    build = root / "build" / "workflow-tools"
    packers = build / "RelWithDebInfo" / "packers"
    packers.mkdir(parents=True)
    (packers / "PreProcessor.dll").touch()
    receipt = build / "jupiter-head.txt"
    receipt.write_text("0" * 40, encoding="ascii")

    stale = cli(script, "list")
    assert stale.returncode == 0, stale.stderr
    assert f"Current HEAD is {head}" in " ".join(stale.stdout.split())
    assert r"Run .\tools\lithedit.ps1 setup" in stale.stdout
    assert receipt.read_text(encoding="ascii") == "0" * 40

    receipt.write_text(head, encoding="ascii")
    fresh = cli(script, "list")
    assert fresh.returncode == 0, fresh.stderr
    assert "Workflow tools built from" not in fresh.stdout

@pytest.mark.parametrize(("state", "message"), [
    ("edited", "Source is stale"),
    ("resaved", "Source is stale"),
    ("failed", "latest build failed"),
])
def test_handover_refuses_stale_or_failed_build(conversion_project, state, message):
    root, script, _ = conversion_project
    assert cli(script, "convert", "CloneFac").returncode == 0
    source = root / "dedit_project/Worlds/fomr/CloneFac.lta"
    log = root / "build/logs/CloneFac/20200101T000000.0000000Z-1"
    dat = log / "Worlds/LithEdit_fomr_CloneFac.dat"
    dat.parent.mkdir(parents=True)
    dat.write_bytes(b"checked build")
    record = dict(SourcePath=str(source), SourceHash=hashlib.sha256(source.read_bytes()).hexdigest(),
                  Profile="Preview")
    receipt = log / "compiled.json"
    receipt.write_text(json.dumps(record))
    if state == "failed":
        failed = log.with_name("20200102T000000.0000000Z-1")
        failed.mkdir()
        (failed / "compiling.json").write_text(json.dumps(record))
    elif state == "edited":
        source.write_bytes(b"saved edit")
    else:
        later = receipt.stat().st_mtime + 1
        os.utime(source, (later, later))
    result = cli(script, "handover", "fomr/CloneFac", "-Profile", "Preview")
    assert result.returncode != 0
    assert message in result.stderr
    assert not (root / "build/handover").exists()


@pytest.mark.parametrize("force", [(), ("-Force",)])
def test_convert_protects_compressed_save(conversion_project, force):
    root, script, _ = conversion_project
    saved = root / "dedit_project/Worlds/fomr/CloneFac.ltc"
    saved.parent.mkdir(parents=True)
    saved.write_bytes(b"compressed edits")
    result = cli(script, "convert", "CloneFac", *force)
    assert result.returncode != 0
    assert "compressed editable source" in result.stderr
    assert saved.read_bytes() == b"compressed edits"
    assert not saved.with_suffix(".lta").exists()

@pytest.mark.parametrize("checked", [False, True])
def test_sdk_check_does_not_compare_to_matching_shipped_map(conversion_project, checked):
    root, script, _ = conversion_project
    source = root / "dedit_project/Worlds/sdk/CloneFac.lta"
    source.parent.mkdir(parents=True)
    source.touch()
    if checked:
        log = root / "build/logs/CloneFac/20200101T000000.0000000Z-1"
        dat = log / "Worlds/LithEdit_sdk_CloneFac.dat"
        dat.parent.mkdir(parents=True)
        dat.touch()
        (log / "compiled.json").write_text(json.dumps(dict(SourcePath=str(source), Profile="Terrain")))
        shutil.copy(TOOLS / "check_world.ps1", script.parent)
        checks = root / "checks"
        checks.mkdir()
        for filename, output in [("jupiter_server_gate.py", "PASS structure"),
                                 ("movement_quality.py", "INFO movement_quality")]:
            (checks / filename).write_text(
                f"import sys\nassert 'LithEdit_sdk_CloneFac.dat' in sys.argv[1]\nprint({output!r})\n"
            )
    result = cli(script, "check", "sdk/CloneFac")
    if checked:
        assert result.returncode == 0, result.stderr
        assert "PASS structure" in result.stdout
        assert "INFO movement_quality" in result.stdout
        assert result.stdout.count("INFO comparison skipped") == 1
    else:
        assert result.returncode != 0
        assert "There is no checked SDK build" in result.stderr


@pytest.mark.parametrize("broken", [False, True])
def test_quick_checks_keep_lighting_gate(tmp_path, broken):
    tools = tmp_path / "tools"
    checks = tmp_path / "checks"
    tools.mkdir()
    checks.mkdir()
    script = tools / "check_world.ps1"
    shutil.copy(TOOLS / script.name, script)
    (checks / "source_gates.py").write_text(
        "import sys\nassert '--dat' in sys.argv\n"
        + ("print('lighting coverage: broken fixture')\nsys.exit(1)\n" if broken else "")
    )
    (checks / "jupiter_server_gate.py").write_text("print('PASS structure')\n")
    result = cli(script, "candidate.dat", "-Quick", "-Against", "original.dat",
                 "-BaseSource", "base.lta", "-EditedSource", "edited.lta")
    assert result.returncode == int(broken), result.stderr
    if broken:
        assert "FAIL lighting coverage" in result.stdout
    else:
        assert "PASS source gates: brush properties and lighting coverage" in result.stdout
        assert result.stdout.count("PASS structure") == 1
        assert "can't open file" not in result.stdout + result.stderr
