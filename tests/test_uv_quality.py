import sys
from pathlib import Path
from collections import Counter
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import convert_fomr_world as cv  # noqa: E402

POINTS = ((0.0, 0.0, 0.0), (64.0, 0.0, 0.0), (0.0, 0.0, 32.0))
UVS = ((0.0, 0.0), (0.25, 0.0), (0.0, 0.125))
SIZE = (256, 256)


def test_self_derived_mapping_reprojects_exactly():
    mapping = cv.derive_uv(POINTS, UVS, SIZE)
    assert cv.mapping_error(mapping, POINTS, UVS, SIZE) < 1e-9


def test_differently_aligned_triangle_is_flagged():
    mapping = cv.derive_uv(POINTS, UVS, SIZE)
    shifted_scale = ((0.0, 0.0), (0.5, 0.0), (0.0, 0.125))  # same face, texture twice as dense along u
    assert cv.mapping_error(mapping, POINTS, shifted_scale, SIZE) == 64.0


def test_cluster_preserves_scale_and_phase(monkeypatch):
    monkeypatch.setattr(cv, "texture_size", lambda _: SIZE)
    wrapped = tuple((u + 2, v - 1) for u, v in UVS)
    shifted = tuple((u + 0.125, v) for u, v in UVS)
    scaled = tuple((u * 2, v) for u, v in UVS)
    samples = [("stone.dtx", POINTS, uv) for uv in (UVS, wrapped, shifted, scaled)]
    clusters = cv.cluster_uv(samples)
    assert [len(members) for _, members in clusters] == [2, 1, 1]


@pytest.mark.parametrize("complete", [True, False])
def test_reconstruct_only_splits_when_render_triangles_cover_bsp(monkeypatch, complete):
    monkeypatch.setattr(cv, "texture_size", lambda _: SIZE)
    a, b, c, d = (0, 0, 0), (64, 0, 0), (64, 64, 0), (0, 64, 0)
    end = d if complete else (0, 32, 0)
    texture = "stone.dtx"
    samples = [
        (0, texture, (a, b, c), ((0, 0), (0.25, 0), (0.25, 0.25))),
        (0, texture, (a, c, end), ((0, 0), (0.5, 0.25), (0, end[1] / 256))),
    ]
    monkeypatch.setattr(cv, "render_faces", lambda _: iter(samples))

    def vector(point):
        return SimpleNamespace(**dict(zip(("x", "y", "z"), point)))

    model = SimpleNamespace(
        polygons=[SimpleNamespace(vertices_indices=(0, 1, 2, 3), plane_index=0, surface_index=0)],
        points=[vector(p) for p in (a, b, c, d)],
        planes=[SimpleNamespace(normal=vector((0, 0, 1)), dist=0)],
        surfaces=[SimpleNamespace(texture_index=0, flags=cv.SURF_SOLID | cv.SURF_LIGHTMAP)],
        texture_names=[texture],
    )
    stats = Counter()
    original, *overlays = cv.reconstruct(model, [], stats)
    assert original.points == (a, b, c, d)
    assert original.brush_type == "Normal"
    if complete:
        assert stats["uv_split_faces"] == stats["bsp_hidden_for_render"] == 1
        assert original.texture == r"Tex\invisible.dtx"
        assert len(overlays) == 2
        for _, _, vertices, uvs in samples:
            overlay = next(face for face in overlays if face.points == vertices)
            assert (overlay.brush_type, overlay.lighting, overlay.texture) == ("RenderOnly", "Lightmap", texture)
            assert cv.mapping_error(overlay.mapping, vertices, uvs, SIZE) <= 0.5
    else:
        assert stats["uv_coverage_fallback"] == 1
        assert original.texture == texture
        assert overlays == []


@pytest.mark.parametrize("uvs", [
    ((0.125, 0.25), (0.125, 0.25), (0.125, 0.75)),
    ((0.125, 0.25), (0.125, 0.25), (0.125, 0.25)),
    ((0.125, 0.25), (0.25, 0.5), (0.5, 1.0)),
])
def test_rank_deficient_render_uvs_are_representable(uvs):
    mapping = cv.derive_uv(POINTS, uvs, SIZE)
    assert cv.mapping_error(mapping, POINTS, uvs, SIZE) < 0.02


def test_duplicate_triangles_do_not_count_as_full_coverage():
    a, b, c, d = (0, 0, 0), (64, 0, 0), (64, 64, 0), (0, 64, 0)
    sample = ("stone.dtx", (a, b, c), UVS)
    assert not cv.covers_face((a, b, c, d), (0, 0, 1), [sample, sample])
