from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from count_missing_classes import count_missing_classes


def test_counts_missing_classes():
    log = """LoadObjects - Server is missing class Foo
LoadObjects - Server is missing class Bar
LoadObjects - Server is missing class Foo
Unrelated message
"""
    assert count_missing_classes(log) == {"Foo": 2, "Bar": 1}


def test_empty_log():
    assert count_missing_classes("") == {}
