$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
@'
from contextlib import ExitStack
import json
from math import isclose
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

root = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(root / "tools"), str(root / "checks")]
from edit_session import EditSession, CompileResult, LtaDocument, POWERSHELL
from engine_collision_oracle import load, run
from guard import guard_path
from handover_source import source_changes
import numpy as np

name = "TC_EditorProof"
base = root / "dedit_project/Worlds/fomr/TrainingCenter.lta"
target = root / f"dedit_project/Worlds/user/{name}.lta"
evidence = root / "build/editorproof"
for path in (base, target, evidence):
    guard_path(path)
    if path.resolve() != path:
        raise ValueError(f"Redirected proof path: {path}")
evidence.mkdir(parents=True, exist_ok=True)
rows = ["# LithEdit milestone 1 proof", "",
        "LithEditProbe cannot create a D3D device, so on-screen checks are manual. "
        "Checked by hand on 2026-11-21: outlines visible, keys work, and a floor in "
        "user/andromedatest was lowered, saved and walked on.", ""]

def command(label, *args):
    result = subprocess.run([*POWERSHELL, str(root / "tools/lithedit.ps1"), *args],
                            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace")
    (evidence / f"{label}.log").write_bytes(result.stdout.encode("utf-8"))
    print(result.stdout, end="", flush=True)
    return result

def require(condition, message):
    if not condition:
        raise RuntimeError(message)

def reported_path(result, prefix):
    for line in reversed(result.stdout.splitlines()):
        if line.startswith(prefix):
            return Path(line.removeprefix(prefix))
    raise RuntimeError(f"Missing {prefix.strip()} in workflow output")

def remove_directory(path, parent):
    guard_path(path)
    if path.parent != parent or path.resolve() != path:
        raise ValueError(f"Unexpected disposable output: {path}")
    shutil.rmtree(path)

def proof(source, cleanup):
    map_logs = root / "build/logs" / name
    backups = root / "build/editor-backups" / name
    previous_backups = set(backups.glob("*.lta"))
    x, y, z = 768, -72, -3776
    session = EditSession(LtaDocument(source), target=target, base=base)
    require(session.handle(f"ray {x} {y+72} {z} 0 -1 0")[0] == "select 1164 DAT_254",
            "Main room floor ray did not select DAT_254")
    geometry = session.doc._brushes[1164][1]
    session.handle("move +1")
    edited = session.doc.to_bytes()
    left = right = 0
    for token in sorted((point[1] for point in geometry.coordinates), key=lambda token: token.start):
        unchanged = source[left:token.start]
        require(edited[right:right+len(unchanged)] == unchanged, "Unexpected source byte change")
        right += len(unchanged)
        match = re.compile(rb"-?[\d.]+(?:[eE][+-]?\d+)?").match(edited, right)
        require(match is not None and isclose(float(match[0]), token.value + 16,
                rel_tol=0, abs_tol=1e-6), "Point or texture origin did not move +16 Y")
        left, right = token.end, match.end()
    require(source[left:] == edited[right:], "Unexpected change after last token")
    rows.append(f"- PASS source diff. Only {len(geometry.coordinates)} Y coordinates on DAT_254 moved by 16.")

    base_build = command("base", "compile", "fomr/TrainingCenter", "-Profile", "Preview", "-Quick")
    require(base_build.returncode == 0, "Base Preview compile failed")
    edit_build = None
    def compile_edit():
        nonlocal edit_build
        edit_build = command("edit", "compile", f"user/{name}", "-Profile", "Preview",
                             "-Base", "TrainingCenter", "-Quick", "-EditorLock")
        cleanup.callback(remove_directory, reported_path(edit_build, "Logs: "), map_logs)
        return CompileResult(edit_build.returncode == 0, "Edited Preview compile failed")
    try:
        reply = session.save(target, base, compile_edit)
    finally:
        for backup in set(backups.glob("*.lta")) - previous_backups:
            guard_path(backup)
            require(backup.resolve() == backup, f"Unexpected editor backup: {backup}")
            cleanup.callback(backup.unlink)
    require(reply == ["status saved", "rebuild"], f"EditSession.save returned {reply}")
    require(target.read_bytes() == edited, "Saved source differs from validated source bytes")
    edit_dat = reported_path(edit_build, "Checked build: ")
    require("World checks PASS." in edit_build.stdout, "Edited world checks failed")
    checks = (edit_dat.parent.parent / "checks.txt").read_bytes()
    (evidence / "checks.txt").write_bytes(checks)
    rows.append("- PASS edited Preview check_world. See checks.txt for the source and render gates.")

    points = [("f", np.array([x, y+84, z]), np.array([x, y-12, z]))]
    with TemporaryDirectory(prefix="probe_", dir=evidence) as temporary:
        heights = []
        for kind, dat in (("before", reported_path(base_build, "Checked build: ")), ("after", edit_dat)):
            _, offset = load(dat)
            directory = Path(temporary)
            try:
                (result,) = run(dat, directory, kind, offset, points)
            finally:
                for suffix in (".log", ".stdout.log"):
                    log = root / "run" / f"{directory.name}_{kind}{suffix}"
                    if log.is_file():
                        (evidence / f"{kind}-engine{suffix}").write_bytes(log.read_bytes())
                        log.unlink()
            (evidence / f"{kind}.json").write_bytes((json.dumps(result, indent=2) + "\n").encode())
            require(result and result["landed"], f"{kind} collision probe did not land")
            heights.append(result["bottom"][1])
    require(isclose(heights[1] - heights[0], 16, rel_tol=0, abs_tol=0.05), f"Landing heights: {heights}")
    rows.append(f"- PASS native collision landing at X={x}, Z={z}. Y {heights[0]:g} -> {heights[1]:g}.")

    handover = command("handover", "handover", f"user/{name}", "-Base", "TrainingCenter",
                       "-Profile", "Preview")
    cleanup.callback(remove_directory, reported_path(handover, "Logs: "), map_logs)
    require(handover.returncode == 0, "Handover failed")
    folder = reported_path(handover, "Handover: ")
    cleanup.callback(remove_directory, folder, root / "build/handover")
    data = next(folder.glob("*.md")).read_bytes()
    (evidence / "handover.md").write_bytes(data)
    changes = source_changes(base, target)
    require(len(changes) == 1 and changes[0].startswith("Brush geometry moved or changed:"),
            f"Unexpected handover source changes: {changes}")
    require(changes[0] in data.decode("utf-8"), "Handover report omitted the move")
    rows.append(f"- PASS handover reports one brush geometry change. {changes[0]}")

try:
    if target.with_suffix(".ltc").exists():
        raise FileExistsError(target.with_suffix(".ltc"))
    source = base.read_bytes()
    copy = target.open("xb")
    try:
        with copy:
            copy.write(source)
        with ExitStack() as cleanup:
            proof(source, cleanup)
    finally:
        target.unlink()
except Exception as error:
    rows.append(f"- FAIL {error}")
    raise
finally:
    (evidence / "REPORT.md").write_bytes(("\n".join(rows) + "\n").encode("utf-8"))
'@ | python -I - $root
exit $LASTEXITCODE
