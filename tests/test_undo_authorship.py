import json

import pytest

from test_edit_session import EditSession, LtaDocument, placement_fixture_with_floor


@pytest.fixture
def session():
    return EditSession(LtaDocument(placement_fixture_with_floor()))


MOVE = "object-selection-edit 3 translate 16 0 0"


def test_agent_cannot_undo_user_step(session):
    session.handle(MOVE)
    edited = session.doc.to_bytes()
    assert session.handle_as("agent", "undo") == [
        "status undo refused: the last step was made by user"]
    assert session.doc.to_bytes() == edited


def test_agent_undoes_own_step(session):
    original = session.doc.to_bytes()
    session.handle_as("agent", MOVE)
    assert session.doc.to_bytes() != original
    session.handle_as("agent", "undo")
    assert session.doc.to_bytes() == original


def test_user_can_undo_agent_step_and_author_is_reported(session):
    original = session.doc.to_bytes()
    session.handle_as("agent", MOVE)
    assert session.last_undo_author() == "agent"
    session.handle("undo")
    assert session.doc.to_bytes() == original


def test_authors_survive_snapshot_restore(session):
    session.handle_as("agent", MOVE)
    edited = session.doc.to_bytes()
    session.handle(MOVE)
    session.handle("undo")
    restored = EditSession.restore(LtaDocument(edited), json.loads(json.dumps(session.snapshot())))
    assert restored.last_undo_author() == "agent"
    assert restored.handle_as("agent", "redo") == [
        "status redo refused: the last step was made by user"]
    restored.handle_as("agent", "undo")
    assert restored.last_undo_author() is None
