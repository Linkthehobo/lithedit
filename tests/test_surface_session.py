from types import SimpleNamespace

import pytest

from test_edit_session import ROOM, EditSession, LtaDocument, placement_fixture_with_floor
from edit_protocol import PROTOCOL_LINE_LIMIT, object_token, parse_editor_command


@pytest.fixture
def session():
    source = ROOM.read_bytes().replace(b"LithEditRoom.dtx", rb"Tex\invisible.dtx", 1)
    return EditSession(LtaDocument(source))


def test_surfaces_on_streams_clear_chunks_done(session):
    lines = session.handle("surfaces on")
    assert lines[0] == "surfaces-clear"
    assert lines[1].startswith("surfaces blocker 1 4 ")
    assert lines[-1] == "surfaces-done 1 0 missing"
    assert session.handle("surfaces off") == ["surfaces-clear", "surfaces-done 0 0 off"]


def test_surface_messages_chunk_under_limit(session):
    coordinates = [(123456789.123456, -987654321.123456, 123456789.987654)] * 4
    geometry = SimpleNamespace(points=coordinates, faces=[(0, 1, 2, 3)] * 10000,
                               mappings=[("default", None)] * 10000)
    session.doc._brushes[2] = ("Floor", geometry)
    session.doc._properties[2]["Type"] = "Blocker"
    lines = session.handle("surfaces on")
    chunks = lines[1:-1]
    assert len(chunks) > 1
    total = 0
    for line in chunks:
        command, kind, count, *vertices = line.split()
        assert (command, kind) == ("surfaces", "blocker")
        assert len(line.encode("ascii")) + 1 < PROTOCOL_LINE_LIMIT
        assert len(vertices) == int(count) * 13
        assert all(value == "4" for value in vertices[::13])
        total += int(count)
    assert total == 10000
    assert lines[-1] == "surfaces-done 10000 0 missing"


def test_resend_starts_with_clear(session):
    first = session.handle("surfaces on")
    assert first[0] == "surfaces-clear"
    assert session.handle("surfaces on") == first


def test_geometry_edit_resends_surfaces(session):
    session.handle("surfaces on")
    session.handle("select-brush 2")
    moved = [line for line in session.handle("translate 0 16 0") if line.startswith("surfaces")]
    assert moved[0] == "surfaces-clear"
    assert moved[-1] == "surfaces-done 1 0 missing"
    assert [line for line in session.handle("delete") if line.startswith("surfaces")] == [
        "surfaces-clear", "surfaces-done 0 0 missing"
    ]
    session.handle("surfaces off")
    assert not any(line.startswith("surfaces") for line in session.handle("undo"))


def test_protocol_accepts_surfaces_on_off_only():
    for mode in ("on", "off"):
        assert parse_editor_command(f"surfaces {mode}") == ("surfaces", mode)
    for payload in ("", "ON", "on off", "1"):
        with pytest.raises(ValueError, match="malformed editor command: surfaces"):
            parse_editor_command(f"surfaces {payload}")


def test_validate_reports_surface_counts(session):
    assert f"validation-row info {object_token('Surfaces')} {object_token('1 blocker faces, 0 never-drawn faces (tags missing)')}" in session.handle("list-validation")


def test_object_only_edit_keeps_cached_surfaces():
    session = EditSession(LtaDocument(placement_fixture_with_floor()))
    session.handle("surfaces on")
    report = session.surface_report()
    replies = session.handle("object-move 3 0 16 0")
    assert session.doc.object(3).position == (0, 32, 0)
    assert not any(line.startswith("surfaces") for line in replies)
    assert session.surface_report() is report


def test_oversized_surface_reply_has_terminal_line(session, monkeypatch):
    monkeypatch.setattr("edit_commands.PROTOCOL_LINE_LIMIT", 32)
    assert session.handle("surfaces on") == ["surfaces-clear", "surfaces-done 0 0 too-large"]
