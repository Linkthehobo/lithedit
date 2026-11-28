from pathlib import Path
import sys

from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


def test_guard():
    from guard import guard_path

    with pytest.raises(PermissionError):
        guard_path(r"D:\Games\Community of Mankind\FoMR\fomr\release\fom\x.bmp")
    guard_path("C:/FoM-RE/fomr/samples/live_2026-11-18/Screenshot0.bmp")


@pytest.mark.parametrize("identical", [True, False])
def test_compare(tmp_path, identical):
    from compare_shot import compare

    real = Image.new("RGB", (64, 64))
    ImageDraw.Draw(real).rectangle((12, 12, 40, 40), fill="white")
    ours = real.copy() if identical else Image.new("RGB", real.size)
    output = tmp_path / "out.png"
    score = compare(real, ours, output)["edge_iou"]
    if identical:
        assert score == 1.0
    else:
        assert score < 0.05
    with Image.open(output) as panel:
        assert panel.size == (192, 64)


def test_world_box(tmp_path, monkeypatch):
    import numpy as np
    import which_world as worlds

    (tmp_path / "Box.dat").touch()
    (tmp_path / "Farther.dat").touch()
    box = np.array([(x, y, z) for x in (0, 2) for y in (0, 2) for z in (0, 2)])
    monkeypatch.setattr(worlds, "_read_world", lambda path: (
        box * (1 if path.stem == "Box" else 4) - (0 if path.stem == "Box" else 3),
        {"Room": ((0, 0, 0), (2, 2, 2))} if path.stem == "Box" else {},
    ))
    assert worlds.which_world((1, 1, 1), tmp_path) == ["Box", "Farther"]
    assert worlds.which_world((10, 10, 10), tmp_path) == []
    assert worlds.rank_worlds([(1, 1, 1)], tmp_path)[0][0].visibility_areas == ("Room",)


@pytest.mark.parametrize("as_array", [False, True])
def test_mask_excludes_difference(tmp_path, as_array):
    import numpy as np
    from compare_shot import compare

    real = Image.new("L", (64, 64))
    ImageDraw.Draw(real).rectangle((30, 12, 50, 40), fill=96)
    ours = real.copy()
    ImageDraw.Draw(ours).rectangle((0, 4, 19, 59), fill=255)
    mask = [(0, 0, 20, 64)]
    if as_array:
        mask = np.zeros((64, 64), dtype=bool)
        mask[:, :20] = True

    assert compare(real, ours, tmp_path / "unmasked.png")["edge_iou"] < 1.0
    assert compare(real, ours, tmp_path / "masked.png", mask=mask)["edge_iou"] == 1.0


def test_empty_edge_union_is_unscorable():
    from compare_shot import compare

    blank = Image.new("L", (16, 16))
    assert compare(blank, blank, out=None)["edge_iou"] is None


def test_ranking_omits_unscorable_worlds():
    from compare_shot import rank_scores

    assert rank_scores({"Blank": None, "Second": 0.1, "First": 0.4}) == [
        ("First", 0.4), ("Second", 0.1),
    ]


def test_ranking_table_shows_na_for_empty_scores():
    from rank_shots import ranking_table

    assert "| Screenshot0 | n/a | n/a | n/a |" in ranking_table({
        "Screenshot0": {"results": [{"world": "Blank", "edge_iou": None, "nearest_vertex_rank": 1}]},
    })


def test_fully_masked_image_is_unscorable():
    from compare_shot import compare

    image = Image.new("RGB", (16, 16))
    ImageDraw.Draw(image).rectangle((2, 2, 10, 10), fill="white")
    assert compare(image, image, out=None, mask=[(0, 0, 16, 16)])["edge_iou"] is None
