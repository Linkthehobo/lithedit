from datetime import datetime, timedelta
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "checks"))

import edit_config
import edit_save


def test_prune_keeps_recent_twenty_and_newest_per_day(tmp_path, monkeypatch):
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    folder = tmp_path / "build/editor-backups/Room"
    folder.mkdir(parents=True)
    names = []
    for index in range(30):
        when = datetime(2026, 1, 1) + timedelta(hours=index * 4)
        path = folder / when.strftime("%Y%m%dT%H%M%S.%fZ.lta")
        path.touch()
        names.append(path)
    notes = folder / "notes.txt"
    notes.touch()
    expected = {*names[-20:], names[5], notes}
    assert set(edit_save.prune_backups(folder)) == set(names) - expected
    assert set(folder.iterdir()) == expected

