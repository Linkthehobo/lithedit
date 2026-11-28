import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import surface_tags as tags


def face(points=(), texture=r"Tex\stone.dtx"):
    return SimpleNamespace(points=points, texture=texture, normal=(0, 0, 1))


def test_face_key_is_order_independent_and_rounds_to_sixteenth():
    assert tags.face_key([(0, 0, 0), (1.0001, 0, 0), (0, 2, 0)]) == tags.face_key(
        [(0, 2, 0), (0, 0, 0), (1, 0, 0)]
    )
    assert tags.face_key([(0.03, 0, 0)]) == frozenset({(0, 0, 0)})


def test_track_marks_only_faces_after_bsp_without_uv():
    stats = Counter()

    def reconstruct():
        yield face()
        stats["bsp_without_uv"] += 1
        yield face()
        yield face()

    faces, marked = tags.track_never_drawn(reconstruct(), stats)
    assert [id(item) in marked for item in faces] == [False, True, False]


def test_track_ignores_invisible_faces():
    stats = Counter()

    def reconstruct():
        stats["bsp_without_uv"] += 1
        yield face(texture=r"TEX\INVISIBLE.DTX")

    assert tags.track_never_drawn(reconstruct(), stats)[1] == set()


def test_merged_face_containing_marked_face_is_orange():
    a, b, c, d = (0, 0, 0), (2, 0, 0), (2, 2, 0), (0, 2, 0)
    merged = face((a, b, c, d))
    assert tags.orange_after_compact([merged], [face((a, b, c))]) == [merged]


def test_build_tags_refuses_when_rerun_differs(tmp_path, monkeypatch):
    monkeypatch.setattr(tags, "ROOT", tmp_path)
    base = tmp_path / "dedit_project/Worlds/fomr/Test.lta"
    base.parent.mkdir(parents=True)
    base.write_bytes(b"base")
    source = tmp_path / "run/assets/Worlds/Test.dat"
    source.parent.mkdir(parents=True)
    source.touch()

    def convert(source, output, *_):
        output.write_bytes(b"different")
        return {"source_offset": (0, 0, 0)}

    monkeypatch.setattr(tags.converter, "convert", convert)
    with pytest.raises(ValueError, match="base LTA differs"):
        tags.build_tags("Test")
    assert not list((tmp_path / "build/surface-tags").rglob("*.*"))


@pytest.mark.skipif(not (ROOT / "run/assets/Worlds/Aurelia.dat").exists(), reason="needs shipped DAT")
def test_aurelia_tags_match_base():
    data = json.loads(tags.build_tags("Aurelia").read_text())
    expected = hashlib.sha256((ROOT / "dedit_project/Worlds/fomr/Aurelia.lta").read_bytes())
    assert data["base_sha256"] == expected.hexdigest()
    source = ROOT / "run/assets/Worlds/Aurelia.dat"
    assert data["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert data["never_drawn"]


@pytest.mark.parametrize(("texture", "tagged"), [("TEX/STONE.DTX", True), ("Tex/metal.dtx", False)])
def test_centroid_match_requires_same_texture(texture, tagged):
    marked = face(((1, 1, 0), (2, 1, 0), (1, 2, 0)))
    quad = face(((0, 0, 0), (3, 0, 0), (3, 3, 0), (0, 3, 0)), texture)
    assert tags.orange_after_compact([marked, quad], [marked]) == ([marked, quad] if tagged else [marked])
