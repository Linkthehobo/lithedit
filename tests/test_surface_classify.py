from dataclasses import replace
import hashlib
import json

import pytest

from test_edit_session import ROOM, LtaDocument
from surface_classify import classify, load_tags
from surface_tags import face_key

INVISIBLE = r"Tex\invisible.dtx"


@pytest.fixture
def brush():
    doc = LtaDocument.load(ROOM)
    node = doc.brushes()[0].id
    name, original = doc._brushes[node]
    geom = replace(original, mappings=original.mappings.copy())
    doc._brushes[node] = name, geom
    key = face_key(geom.points[index] for index in geom.faces[0])
    return doc, node, geom, frozenset({key})


def invisible(geom):
    geom.mappings[0] = (INVISIBLE, *geom.mappings[0][1:])


def test_invisible_face_is_blocker_even_in_mixed_brush(brush):
    doc, node, geom, _ = brush
    invisible(geom)
    assert [(f.brush_id, f.face_index, f.kind) for f in classify(doc, frozenset(), "missing").faces] == [
        (node, 0, "blocker")
    ]


@pytest.mark.parametrize("kind", ["Blocker", "ParticleBlocker", "Occluder"])
def test_blocker_type_brush_all_faces_blocker(brush, kind):
    doc, node, geom, _ = brush
    doc._properties[node]["Type"] = kind
    faces = classify(doc, frozenset(), "missing").faces
    assert [(f.brush_id, f.face_index, f.kind) for f in faces] == [
        (node, index, "blocker") for index in range(len(geom.faces))
    ]


def test_skyportal_never_tinted(brush):
    doc, node, geom, keys = brush
    invisible(geom)
    doc._properties[node]["Type"] = "SkyPortal"
    assert not classify(doc, keys, "current").faces


def test_red_beats_orange(brush):
    doc, _, geom, keys = brush
    invisible(geom)
    assert [f.kind for f in classify(doc, keys, "current").faces] == ["blocker"]


def test_tagged_face_is_never_drawn(brush):
    doc, _, _, keys = brush
    assert [f.kind for f in classify(doc, keys, "current").faces] == ["never-drawn"]


def test_stale_tags_show_no_orange(brush, tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    base = tmp_path / "Map.lta"
    base.write_bytes(b"base")
    doc, _, _, keys = brush
    tag = tmp_path / "build/surface-tags/Map.json"
    tag.parent.mkdir(parents=True)
    tag.write_text(json.dumps({"base_sha256": hashlib.sha256(b"previous").hexdigest(),
                               "never_drawn": [sorted(key) for key in keys]}))
    loaded, state = load_tags(base)
    assert (loaded, state) == (frozenset(), "stale")
    assert not classify(doc, keys, state).faces


def test_missing_tags_red_only(brush, tmp_path, monkeypatch):
    import edit_config

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    doc, _, geom, _ = brush
    invisible(geom)
    keys, state = load_tags(tmp_path / "Map.lta")
    report = classify(doc, keys, state)
    assert report.tags == "missing"
    assert [f.kind for f in report.faces] == ["blocker"]


@pytest.mark.parametrize("legacy", [False, True])
def test_sidecar_stale_for_changed_dat_or_missing_source_hash(tmp_path, monkeypatch, legacy):
    import edit_config
    import surface_tags

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    monkeypatch.setattr(surface_tags, "ROOT", tmp_path)
    base = tmp_path / "dedit_project/Worlds/fomr/Map.lta"
    base.parent.mkdir(parents=True)
    base.write_bytes(b"base")
    source = tmp_path / "run/assets/Worlds/Map.dat"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"original")
    tag = tmp_path / "build/surface-tags/Map.json"
    tag.parent.mkdir(parents=True)
    payload = {"base_sha256": hashlib.sha256(b"base").hexdigest(),
               "never_drawn": [[[0, 0, 0]]]}
    if not legacy:
        payload["source_sha256"] = hashlib.sha256(b"original").hexdigest()
    tag.write_text(json.dumps(payload))
    if not legacy:
        assert load_tags(base)[1] == "current"
        source.write_bytes(b"changed")

        def convert(_source, output, *_):
            output.write_bytes(b"changed conversion")

        monkeypatch.setattr(surface_tags.converter, "convert", convert)
        with pytest.raises(ValueError, match="base LTA differs"):
            surface_tags.build_tags("Map")
        assert json.loads(tag.read_text()) == payload
    assert load_tags(base) == (frozenset(), "stale")
