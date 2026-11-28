from PIL import Image
from test_edit_session import LtaDocument, placement_fixture_with_floor


def draw(tmp_path, **kwargs):
    from agent_view import draw_view
    return draw_view(LtaDocument(placement_fixture_with_floor()),
                     out_dir=tmp_path, mode="top", size=256, **kwargs)


def test_top_view_png_dimensions_and_not_blank(tmp_path):
    result = draw(tmp_path)
    with Image.open(result["path"]) as image:
        assert image.size == (256, 256)
        assert len(image.getcolors(65536)) > 2


def test_highlight_colour_present_only_when_requested(tmp_path):
    from agent_view import HIGHLIGHT
    with Image.open(draw(tmp_path)["path"]) as image:
        assert HIGHLIGHT not in image.get_flattened_data()
    with Image.open(draw(tmp_path, highlight_ids=(3,))["path"]) as image:
        assert HIGHLIGHT in image.get_flattened_data()


def test_frame_ids_centres_the_object(tmp_path):
    from agent_view import HIGHLIGHT
    with Image.open(draw(tmp_path, frame_ids=(3,), highlight_ids=(3,))["path"]) as image:
        pixels = [(x, y) for y in range(256) for x in range(256)
                  if image.getpixel((x, y)) == HIGHLIGHT]
    assert pixels
    for axis in (0, 1):
        assert abs(sum(point[axis] for point in pixels) / len(pixels) - 128) < 25.6


def test_view_folder_keeps_newest_200(tmp_path):
    for index in range(200):
        (tmp_path / f"Room-20260101T000000.{index:06}Z-drawn.png").touch()
    unrelated = tmp_path / "notes.txt"
    unrelated.touch()
    draw(tmp_path)
    assert len(list(tmp_path.glob("*.png"))) == 200
    assert not list(tmp_path.glob("*000000.000000Z*"))
    assert unrelated.is_file()


def test_top_view_omits_enclosure_and_draws_markers_over_roof(tmp_path):
    from types import SimpleNamespace
    from agent_view import ACTOR_COLORS, draw_view

    def plane(node, y, radius):
        a, b = (-radius, y, -radius), (radius, y, -radius)
        c, d = (radius, y, radius), (-radius, y, radius)
        return SimpleNamespace(id=node, triangles=[(a, c, b), (a, d, c)])

    floor, roof, sky = plane(1, 0, 64), plane(2, 20, 128), plane(3, 40, 10000)
    actors = [SimpleNamespace(id=node, position=(x, 8, 0), class_name="PropType")
              for node, x in [(4, -24), (5, 24)]]
    doc = SimpleNamespace(brushes=lambda: [floor, roof, sky], objects=lambda: actors,
                          _properties={1: {}, 2: {}, 3: {"Type": "SkyPortal"}})

    def render(**options):
        result = draw_view(doc, out_dir=tmp_path, mode="top", size=256, **options)
        with Image.open(result["path"]) as image:
            return image.copy()

    whole = render()
    assert sum(count for count, color in whole.getcolors(65536) if color in ACTOR_COLORS) == 72
    assert whole.tobytes() == render(clip_above=10).tobytes()
    framed = (1, 2, 4, 5)
    with_roof = render(frame_ids=framed)
    assert sum(count for count, color in with_roof.getcolors(65536) if color in ACTOR_COLORS) == 72
    assert with_roof.tobytes() != render(frame_ids=framed, clip_above=10).tobytes()
    angled = dict(out_dir=tmp_path, mode="angled", size=256, eye=[0, 180, 180], target=[0, 0, 0])
    with Image.open(draw_view(doc, **angled)["path"]) as uncut:
        with Image.open(draw_view(doc, clip_above=10, **angled)["path"]) as cut:
            assert uncut.tobytes() != cut.tobytes()


def test_drawn_stamp_uses_ascii_hyphen(tmp_path, monkeypatch):
    from PIL import ImageDraw

    labels = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        labels.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    draw(tmp_path)
    assert "DRAWN VIEW - not the in-game look" in labels
