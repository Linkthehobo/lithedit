import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "checks"))
import engine_collision_oracle as oracle  # noqa: E402


def test_floor_gate_compares_box_contacts_in_source_frame(monkeypatch, tmp_path):
    def model(y, offset):
        polygon = [(x, y, z) for x, z in ((8, -20), (20, -20), (20, 20), (8, 20))]
        return SimpleNamespace(box=None, polygons=[((0, 1, 0, y), polygon)]), np.array(offset)

    worlds = {"reference": model(10, (0, 0, 0)), "candidate": model(-90, (0, 100, 0))}
    monkeypatch.setattr(oracle, "load", worlds.__getitem__)
    monkeypatch.setattr(oracle, "rays", lambda *_: [
        (1, np.array([0., 200., 0.]), np.array([0., -200., 0.])),
    ])
    monkeypatch.setattr(oracle, "run", lambda *_: [(0., 0., 0.)])
    monkeypatch.setattr(oracle, "compare_engine_floors", lambda *_: ([0, 0, 0], {}, []))
    assert oracle.compare("reference", "candidate", tmp_path)["floors_geometry"] == [1, 1, 1]

    # A raised floor still within the box's footprint must fail the same gate.
    worlds["candidate"] = model(-88, (0, 100, 0))
    assert oracle.compare("reference", "candidate", tmp_path)["floors_geometry"] == [0, 1, 1]


def test_start_blocked_in_only_one_map_fails_floor_gate(monkeypatch, tmp_path):
    floor = ((0, 1, 0, 0), [(-20, 0, -20), (20, 0, -20), (20, 0, 20), (-20, 0, 20)])
    ceiling = ((0, -1, 0, -50), [(-20, 50, -20), (20, 50, -20), (20, 50, 20), (-20, 50, 20)])
    reference = SimpleNamespace(box=None, polygons=[floor])
    candidate = SimpleNamespace(box=None, polygons=[floor, ceiling])
    worlds = {"reference": reference, "candidate": candidate}
    monkeypatch.setattr(oracle, "load", lambda name: (worlds[name], np.zeros(3)))
    monkeypatch.setattr(oracle, "rays", lambda *_: [
        (1, np.array([0., 200., 0.]), np.array([0., -200., 0.])),
    ])
    monkeypatch.setattr(oracle, "run", lambda *_: [(0., 0., 0.)])
    monkeypatch.setattr(oracle, "compare_engine_floors", lambda *_: ([0, 0, 0], {}, []))
    result = oracle.compare("reference", "candidate", tmp_path)
    assert result["floors_geometry"] == [0, 1, 0]
    assert result["mismatches"][0]["kind"] == "geometry_start"

@pytest.mark.parametrize("self_differences, expected_label", [(0, "FAIL"), (1, "INFO")])
def test_cli_reports_both_floor_labels(monkeypatch, capsys, self_differences, expected_label):
    monkeypatch.setattr(sys, "argv", ["oracle", "reference", "candidate", "--gate"])
    monkeypatch.setattr(oracle, "compare", lambda *_: {
        "ray_hits": [1, 1, 1],
        "floors_geometry": [1, 1, 1],
        "floors_engine": [0, 1, 1],
        "engine_replay": {"reference": [self_differences, 2], "candidate": [0, 2]},
        "invalid_starts": [],
    })
    assert oracle.main() == (self_differences == 0)
    output = capsys.readouterr().out
    assert "PASS floors_geometry:" in output
    assert f"{expected_label} floors_engine:" in output
    assert f"reference {self_differences}/2" in output


@pytest.mark.parametrize("blocked", ["protected", "input"])
def test_oracle_rejects_unsafe_output_before_running(monkeypatch, tmp_path, capsys, blocked):
    protected = tmp_path / "protected"
    monkeypatch.setenv("LITHEDIT_FORBIDDEN_ROOT", str(protected))
    reference = tmp_path / "reference.dat"
    output = protected / "result.json" if blocked == "protected" else reference
    monkeypatch.setattr(sys, "argv", ["oracle", str(reference), "candidate.dat", "--output", str(output)])
    monkeypatch.setattr(oracle, "compare", lambda *_: pytest.fail("launched before checking --output"))
    with pytest.raises(SystemExit, match="2"):
        oracle.main()
    assert "--output:" in capsys.readouterr().err
