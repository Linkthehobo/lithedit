import struct

import pytest

from checks.lightmap_compare import compare, read_surfaces


def render_dat(path, colours, *, swapped_uv=False):
    # Non-square 3x2 atlas padded to 4x2 by the renderer. Geometry spans
    # x=100..132 and z=200..216, with the UV axes scaled independently.
    coords = [(100, 7, 200), (100, 7, 216), (132, 7, 200)]
    uv = [(0, 0), (0, 1), (1, 0)]
    if swapped_uv:
        uv = [(v, u) for u, v in uv]
    verts = b"".join(
        struct.pack("<5f", *pos, *tex) + bytes(48)
        for pos, tex in zip(coords, uv)
    )
    if len(set(colours)) == 1:
        encoded = bytes([0x85, *colours[0]])
    else:
        encoded = bytes([5, *(channel for rgb in colours for channel in rgb)])
    block = bytes(24) + struct.pack("<I", 1)
    block += struct.pack("<HHBIHIII", 0, 0, 2, 1, 0, 3, 2, len(encoded)) + encoded
    block += struct.pack("<I", 3) + verts
    block += struct.pack("<5I", 1, 0, 1, 2, 0)
    block += bytes(21)  # portal, occluder, and group counts, then child flags/indices
    path.write_bytes(struct.pack("<7I", 85, 0, 0, 0, 0, 0, 28)
                     + struct.pack("<I", 1) + block + bytes(8))
    return path


def test_identical_lightmaps(tmp_path):
    shipped = render_dat(tmp_path / "shipped.dat", [(120, 90, 60)] * 6)
    rebuilt = render_dat(tmp_path / "rebuilt.dat", [(120, 90, 60)] * 6)
    result = compare(shipped, rebuilt, spacing=8)
    assert result["compared"] > 0
    assert result["unmatched"] == 0
    assert result["median"] == result["p95"] == result["signed"] == 0
    assert result["rgb"] == (0, 0, 0)


def test_uniformly_darkened_lightmap(tmp_path):
    shipped = render_dat(tmp_path / "shipped.dat", [(120, 90, 60)] * 6)
    rebuilt = render_dat(tmp_path / "rebuilt.dat", [(100, 70, 40)] * 6)
    result = compare(shipped, rebuilt, spacing=8)
    assert result["compared"] > 0
    assert result["unmatched"] == 0
    assert result["median"] == result["p95"] == pytest.approx(20)
    assert result["signed"] == pytest.approx(-20)
    assert result["rgb"] == (-20, -20, -20)


def test_known_world_point_selects_column_two_row_zero(tmp_path):
    colours = [(10 * i + 1, 10 * i + 2, 10 * i + 3) for i in range(6)]
    path = render_dat(tmp_path / "mapped.dat", colours)
    surface, = read_surfaces(path)
    # UV=(0.625, 0.25). Using the unpadded width, transposing UV,
    # or omitting barycentric interpolation selects a different texel.
    weights = surface.weights(120, 204)
    assert surface.height(weights) == 7
    assert surface.colour(weights) == (21, 22, 23)
    path = render_dat(tmp_path / "rotated.dat", colours, swapped_uv=True)
    rotated, = read_surfaces(path)
    assert rotated.colour(rotated.weights(120, 204)) == (41, 42, 43)
