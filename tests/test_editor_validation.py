from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from editor_validation import validate_source
from edit_session import EditSession
from lta_edit import LtaDocument
from test_edit_session import placement_fixture


@pytest.mark.parametrize("check", [
    "Duplicate names", "World bounds", "PropType model", "Missing textures", "Degenerate faces",
])
def test_source_findings(check, tmp_path):
    source = placement_fixture("lta_room_compact.lta",
                               b"PropType" if check == "PropType model" else b"GameStartPoint")
    source = source.replace(b'(0 16 0)', b'(0 0 0)', 1)
    if check == "PropType model":
        source = source.replace(b'(string "Name" () (data "Floor"))',
                                b'(string "Name" () (data "Floor")) '
                                b'(string "Filename" () (data "present.abc"))', 1)
    (tmp_path / "LithEditRoom.dtx").touch()
    (tmp_path / "present.ltb").touch()

    doc = LtaDocument(source)
    assert validate_source(doc, tmp_path) == []
    actor, = doc.objects()
    if check == "Duplicate names":
        source, duplicate = doc.duplicate_object(actor.id)
        doc = LtaDocument(source)
        doc.set_object_property(duplicate, "Name", actor.name.lower())
    elif check == "World bounds":
        doc.set_object_property(actor.id, "Pos", (10000, 0, 0))
    elif check == "PropType model":
        doc.set_object_property(actor.id, "Filename", "missing.abc")
    elif check == "Missing textures":
        doc = LtaDocument(source.replace(b'LithEditRoom.dtx', b'missing.dtx'))
    elif check == "Degenerate faces":
        doc = LtaDocument(source.replace(b'(f 3 2 1 0)', b'(f 1 1 1)'))
    issues = validate_source(doc, tmp_path)
    assert {item.check for item in issues} == {check}
    assert all(item.refs for item in issues)


def test_session_refreshes_findings_after_object_edit(tmp_path):
    doc = LtaDocument(placement_fixture("lta_room_compact.lta"), texture_root=tmp_path)
    session = EditSession(doc)
    actor, = doc.objects()
    duplicate = session.place_object((None, actor.id), actor.position, actor.rotation)
    session.handle(f'object-set {duplicate} ["Name", "{actor.name}"]')
    replies = session.handle("list-validation")
    assert any(line.startswith(f"validation-ref {duplicate} ") for line in replies)
    session.handle(f'object-set {duplicate} ["Name", "A unique name"]')
    assert not any(line.startswith(f"validation-ref {duplicate} ")
                   for line in session.handle("list-validation"))

@pytest.mark.parametrize(("class_name", "expected"), [
    (b"GameStartPoint", ["warning"]),
    (b"Terminal", []),
    (b"WorldServiceObject", []),
    (b"AINode", []),
    (b"Light", []),
    (b"SoundFX", []),
    (b"PropType", []),
])
def test_duplicate_names_are_advisory_or_suppressed(class_name, expected, tmp_path):
    doc = LtaDocument(placement_fixture("lta_room_compact.lta", class_name))
    actor, = doc.objects()
    source, duplicate = doc.duplicate_object(actor.id)
    doc = LtaDocument(source)
    doc.set_object_property(duplicate, "Name", actor.name)
    assert [f.severity for f in validate_source(doc, tmp_path) if f.check == "Duplicate names"] == expected


def test_support_checks_exclude_navigation_and_scene_helpers():
    from editor_validation import support_actors

    for cls in (b"Light", b"DirLight", b"Corona", b"SoundFX", b"AINode", b"SkyPointer",
                b"VisibilityArea", b"LightGroup", b"WorldProperties", b"ObjectLight"):
        doc = LtaDocument(placement_fixture("lta_room_compact.lta", cls))
        assert not support_actors(doc)
    doc = LtaDocument(placement_fixture("lta_room_compact.lta", b"GameStartPoint"))
    assert len(support_actors(doc)) == 1

def test_source_gate_cli_checks_object_properties(tmp_path):
    import subprocess

    source = placement_fixture("lta_room_compact.lta")
    original = tmp_path / "base.lta"
    edited = tmp_path / "edited.lta"
    original.write_bytes(source)
    doc = LtaDocument(source)
    actor, = doc.objects()
    doc.set_object_property(actor.id, "Pos", (32, 32, 32))
    edited.write_bytes(doc.to_bytes())
    result = subprocess.run([sys.executable, "-I", str(ROOT / "checks/source_gates.py"),
                             "--base", str(original), "--edited", str(edited)],
                            capture_output=True, text=True)
    assert result.returncode == 1
    assert f"object properties: {actor.id}: Pos changed" in result.stdout
