"""Compile a synthetic room edit and compare the delivered DAT sections."""
import hashlib
import json
from pathlib import Path
import re
from shutil import copyfile
from hidden_process import run_hidden
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import handover_report
from make_dedit_room import box, room


def test_summary_reports_exactly_three_source_edits(tmp_path, monkeypatch):
    original = tmp_path / "original.dat"
    stage = tmp_path / "handover"
    stage.mkdir()
    dat = stage / "LithEditRoom.dat"
    source = stage / "LithEditRoom.lta"
    original_source = tmp_path / "original.lta"
    original_source.write_text(room(), encoding="ascii")
    # Lower the ceiling brush and add a second start.
    edited = room().replace(
        box(-144, 144, 160, 176, -144, 144), box(-144, 144, 144, 160, -144, 144)
    ).replace(
        '(worldnode (type object) (nodeid 9)',
        '(worldnode (type object) (nodeid 10) (flags ()) '
        '(properties (name "GameStartPoint") (propid 4)))\n'
        '   (worldnode (type object) (nodeid 9)',
    ).replace(
        '(vector "Pos" () (data (vector (0 64 -72))))))))',
        '(vector "Pos" () (data (vector (0 64 -72))))))\n'
        ' (proplist ((string "Name" () (data "ExtraStart"))'
        ' (vector "Pos" () (data (vector (0 64 72))))))))',
    )
    source.write_text(edited.replace("LithEditRoom.dtx", "Replacement.dtx", 1), encoding="ascii")
    packer = ROOT / "build/workflow-tools/RelWithDebInfo/winpacker.exe"
    for lta, output in ((original_source, original), (source, dat)):
        result = run_hidden(packer, [
            "-file", str(lta), "-ProjectPath", str(ROOT / "dedit_project"),
            "-OutFile", str(output), "-PackerDir", str(packer.parent / "packers"),
            "-SkipPropDlg", "-NoPauseWhenDone", "-CenterWorld", "false", "-ApplyLighting", "false",
        ], tmp_path)
        assert result == 200
    metadata = tmp_path / "handover.json"
    metadata.write_text(json.dumps(dict(
        Name="LithEditRoom", DatName=dat.name, Original=str(original), Folder="package", Note="Staff's note",
        OriginalReference="Test snapshot, Resources/Worlds/LithEditRoom.dat",
        Build=dict(SourcePath=str(source), Profile="Preview", LithEdit="a" * 40, Jupiter="b" * 40,
                   Converter=handover_report.converter_stamp(),
                   OriginalHash=hashlib.sha256(original.read_bytes()).hexdigest(),
                   DatHash=hashlib.sha256(dat.read_bytes()).hexdigest()),
    )))
    checks = tmp_path / "checks.txt"
    checks.write_text("## Delivered DAT\nPASS header\n## Shipped original\nPASS header\n")
    zip_path = tmp_path / "LithEditRoom_handover.zip"
    # The room fixture was authored directly as an LTA. Substitute it for the fresh conversion.
    def convert_fixture(shipped, output, *_):
        assert shipped == original
        assert output != source
        copyfile(original_source, output)
    monkeypatch.setattr(handover_report, "convert", convert_fixture)
    handover_report.main(metadata, stage, checks, zip_path)
    report_path = stage / "HANDOVER.md"
    assert report_path.read_bytes().startswith(b"\xef\xbb\xbf")
    report = report_path.read_text(encoding="utf-8-sig")
    edits = report.split("## Your edits\n", 1)[1].split("\n## ", 1)[0].strip().splitlines()
    assert edits == [
        "- Object added: ExtraStart (GameStartPoint)",
        "- Brush textures changed: centre (0, -8, 0), size (288, 16, 288), "
        "main texture litheditroom.dtx, bounds (-144.0, -16.0, -144.0) to (144.0, 0.0, 144.0). "
        "1 x litheditroom.dtx -> 1 x replacement.dtx",
        "- Brush geometry moved or changed: centre (0, 168, 0), size (288, 16, 288), "
        "main texture litheditroom.dtx, bounds (-144.0, 160.0, -144.0) to (144.0, 176.0, 144.0)"
        " -> (-144.0, 144.0, -144.0) to (144.0, 160.0, 144.0)",
    ]
    assert "Staff's note" in report and "&#x27;" not in report
    assert str(original) not in report
    appendix = stage / "conversion_differences.txt"
    assert "Original-only 6, bounds (-144.0, 160.0, -144.0) to (144.0, 176.0, 144.0)" in appendix.read_text(encoding="utf-8-sig")
    with ZipFile(zip_path) as archive:
        assert set(archive.namelist()) == {f"package/{p.name}" for p in (dat, source, report_path, appendix)}
        assert archive.read(f"package/{dat.name}") == dat.read_bytes()


def test_unedited_training_center_reports_no_edits(tmp_path):
    original = Path("C:/FoM-RE/fomr/samples/live_2026-11-18/Resources/Worlds/TrainingCenter.dat")
    source = tmp_path / "TrainingCenter.lta"
    sys.path.insert(0, str(handover_report.PARSER))
    from kaitai_lithtech_dat_struct import LithtechDat

    handover_report.convert(original, source, LithtechDat, handover_report.World)
    stamp = handover_report.converter_stamp()
    # DEdit can remove the converter comment without changing objects or brushes.
    source.write_bytes(source.read_bytes().replace(f' (comment "LithEdit converter {stamp}")'.encode(), b""))
    assert handover_report.your_edits(original, source, stamp) == ["No edits."]


def test_mismatched_converter_falls_back_without_regenerating(tmp_path):
    missing = tmp_path / "unavailable.dat"
    message, = handover_report.your_edits(missing, missing, "old-version")
    assert "Source comparison unavailable" in message and "old-version" in message
    assert "DAT comparison below" in message


def test_source_comparison_ignores_null_containers_and_regrouping(tmp_path):
    from handover_source import source_changes

    flat = tmp_path / "flat.lta"
    terrain = tmp_path / "terrain.lta"
    regrouped = tmp_path / "regrouped.lta"
    text = room()
    original = '(childlist ((worldnode (type brush)'
    grouped = text.replace(
        original,
        '(childlist ((worldnode (type null) (label "Terrain") (nodeid 100) '
        '(flags ()) (properties (propid 0)) ' + original,
        1,
    ).replace('(propid 1)))', '(propid 1))))))', 1)
    assert grouped != text
    flat.write_text(text, encoding="ascii")
    terrain.write_text(grouped, encoding="ascii")
    regrouped.write_text(grouped.replace(
        '(label "Terrain") (nodeid 100) (flags ()) (properties (propid 0)) ',
        '(label "Terrain") (nodeid 100) (flags ()) (properties (propid 0))) '
        '(worldnode (type null) (label "Custom area") (nodeid 101) '
        '(flags ()) (properties (propid 0)) ',
    ), encoding="ascii")
    assert source_changes(flat, terrain) == []
    assert source_changes(terrain, regrouped) == []


def test_report_script_imports_under_isolated_python():
    # lithedit.ps1 runs it with python -I, which leaves the script's folder off sys.path.
    import subprocess, sys
    script = Path(__file__).resolve().parents[1] / "tools" / "handover_report.py"
    result = subprocess.run([sys.executable, "-I", str(script)], capture_output=True, text=True)
    assert "ModuleNotFoundError" not in result.stderr


def test_dedit_resave_preserves_training_center_objects_and_brushes(tmp_path):
    from handover_source import source_changes

    original = ROOT / "dedit_project/Worlds/fomr/TrainingCenter.lta"
    if not original.is_file():
        import pytest
        pytest.skip("Convert TrainingCenter first to test the native save")
    copy = tmp_path / "copy.lta"
    saved = tmp_path / "saved.lta"
    copyfile(original, copy)
    editor = ROOT / "build/workflow-tools/RelWithDebInfo/DEdit.exe"
    assert run_hidden(editor, ["--roundtrip-lta-de-DE", copy, saved], tmp_path) == 0
    assert source_changes(copy, saved) == []
    order = re.compile(rb"\(\s*litheditorder\s+(\d+)\s*\)")
    assert order.findall(copy.read_bytes()) == order.findall(saved.read_bytes())



def test_brush_description_names_enclosing_world_model(tmp_path):
    from handover_source import source_changes

    original = tmp_path / "original.lta"
    edited = tmp_path / "edited.lta"
    text = room().replace(
        '(childlist ((worldnode (type brush)',
        '(childlist ((worldnode (type object) (nodeid 10) (flags ()) '
        '(properties (name "WorldModel") (propid 3)) (childlist ((worldnode (type brush)',
        1,
    ).replace('(propid 1)))', '(propid 1))))))', 1)
    original.write_text(text, encoding="ascii")
    edited.write_text(text.replace("LithEditRoom.dtx", "Replacement.dtx", 1), encoding="ascii")
    change, = source_changes(original, edited)
    assert "parent RoomStart (WorldModel)" in change
