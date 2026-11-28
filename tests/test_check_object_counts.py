from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_object_counts import compare


def test_match():
    ok, counts = compare("lithedit: objects Light 2\nlithedit: objects total 2", [{"class": "Light"}] * 2)
    assert ok
    assert counts["Light"] == {"expected": 2, "got": 2}


def test_mismatch():
    ok, counts = compare("lithedit: objects total 0", [{"class": "Light"}])
    assert not ok
    assert counts["Light"] == {"expected": 1, "got": 0}


def test_missing_total():
    assert not compare("", [])[0]
