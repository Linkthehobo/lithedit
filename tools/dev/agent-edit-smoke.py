from pathlib import Path
import sys
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root / folder) for folder in ("tools", "checks", "tests")]

from agent_tools import AgentTools
import edit_config
from test_edit_session import EditSession, LtaDocument, placement_fixture_with_floor

with TemporaryDirectory(dir=root / "build") as folder:
    edit_config.ROOT = Path(folder)
    textures = edit_config.ROOT / "textures"
    (textures / "Tex").mkdir(parents=True)
    (textures / "Tex/Box.dtx").touch()
    session = EditSession(LtaDocument(placement_fixture_with_floor(), texture_root=textures))
    tools = AgentTools(session, None)
    result = tools.add_box([11, 23, 35], [23, 37, 51], r"Tex\Box.dtx")
    assert result["ok"], result
    assert tuple(session.doc.bounds(session.selected)) == ((11, 23), (23, 37), (35, 51))
    assert tools.undo()["ok"]
    assert tools.redo()["ok"]
    assert tools.rename(2, "Ground")["ok"]
    assert tools.rename(3, "Spawn")["ok"]
    assert tools.set_property(3, "Pos", [32, 32, 32])["ok"]
    assert tools.rotate(3, "Y", 90)["ok"]
    result = tools.duplicate(3, [64, 0, 0])
    assert result["ok"], result
    assert tools.delete(session.doc.objects()[-1].id)["ok"]
    print("Fixture smoke: exact box, undo/redo, rename, properties, rotate, duplicate, delete passed")

