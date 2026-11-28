"""project_path is the containment check behind saves, backups, tags and agent views."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from guard import project_path  # noqa: E402


@pytest.fixture
def root(tmp_path):
    root = (tmp_path / "project").resolve()
    (root / "build").mkdir(parents=True)
    return root


def test_accepts_a_path_inside_the_root(root):
    assert project_path(root, root / "build" / "new.json") == root / "build" / "new.json"


@pytest.mark.parametrize("escape", [
    lambda root: root.parent / "outside.json",
    lambda root: root / "build" / ".." / ".." / "outside.json",
    lambda root: Path(str(root) + "-sibling") / "x.json",
])
def test_refuses_paths_outside_the_root(root, escape):
    with pytest.raises(ValueError, match="outside the project"):
        project_path(root, escape(root))


def test_refuses_an_alternate_data_stream(root):
    with pytest.raises(ValueError, match="stream name"):
        project_path(root, root / "build" / "map.json:hidden")


def test_refuses_a_junction_inside_the_root(root, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = root / "build" / "alias"
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-Command",
         "New-Item -ItemType Junction -Path $env:LITHEDIT_TEST_LINK -Target $env:LITHEDIT_TEST_TARGET"],
        env={**os.environ, "LITHEDIT_TEST_LINK": str(link), "LITHEDIT_TEST_TARGET": str(target)},
        check=True, capture_output=True,
    )
    try:
        with pytest.raises(ValueError, match="reparse point"):
            project_path(root, link / "new.json")
    finally:
        link.rmdir()
