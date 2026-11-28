"""Independent synthetic fixtures plus a local read-only shipped-map smoke test."""
from pathlib import Path
from struct import pack
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jupiter_server_gate as gate


def reader(data):
    return gate.Reader(data, 0, len(data))


def test_world_tree_preorder():
    data = pack("<6f2IB", 0, 0, 0, 1, 1, 1, 5, 0, 1)
    r = reader(data)
    assert gate.world_tree(r) == ((0, 0, 0), (1, 1, 1))
    r.finish()
    with pytest.raises(ValueError, match="incomplete tree"):
        gate.world_tree(reader(data[:24] + pack("<2IB", 1, 0, 1)))


@pytest.mark.parametrize("tag", [129, 130])
def test_light_grid_run_extent(tag):
    data = pack("<6f4IB3s", 0, 0, 0, 1, 1, 1, 2, 1, 1, 4, tag, b"rgb")
    if tag == 129:
        gate.light(reader(data))
    else:
        with pytest.raises(ValueError, match="spills"):
            gate.light(reader(data))


def test_blind_chunk_cannot_cross_section_boundary():
    data = pack("<3I", 1, 3, 7) + b"abc"
    with pytest.raises(ValueError, match="section overrun"):
        gate.blind(gate.Reader(data, 0, len(data)-1))


def test_bsp_solid_interval():
    model = gate.BSP(b"physics", 16, (), [(1, 0, 0, 0)], [(0, -1, -2)], 0, 1, 1.)
    assert list(gate.intervals(model, (-2, 0, 0), (2, 0, 0))) == [(0, .5)]
    assert list(gate.intervals(model, (2, 0, 0), (-2, 0, 0))) == [(.5, 1)]


def test_polygon_probe_checks_finite_face_and_direction():
    model = gate.BSP(
        b"physics", 16, (), [(1, 0, 0, 0)], [(0, -1, -2)], 0, 1, 1.,
        (((0, 0, 0), (0, 2, 0), (0, 0, 2)),),
    )
    assert gate.polygon_hit(model, (2, .5, .5), (-2, .5, .5)) == .5
    assert gate.polygon_hit(model, (2, 3, 3), (-2, 3, 3)) is None
    assert gate.polygon_hit(model, (-2, .5, .5), (2, .5, .5)) is None


def test_compare_applies_both_source_offsets():
    def world(offset):
        model = gate.BSP(
            b"physics", 16, ((-2-offset, -2, -2), (2-offset, 2, 2)),
            [(1, 0, 0, -offset)], [(0, -1, -2)], 0, 1, 1.,
        )
        named = gate.BSP(b"door", 2, model.box, [], [], -1, 0, 0.)
        return {
            "world tree": (model.box, (offset, 0, 0), None),
            "world models/BSP": ([model, named], model),
            "objects": (gate.Counter(), None),
            "object bytes": b"",
        }

    result = gate.compare(world(10), world(-20), grid=4, tolerance=0)
    assert result["rays"] == [96, 96]
    assert result["hit_rays"] == [16, 16]
    assert result["model_bounds_changed"] == {}


def test_clonefac():
    path = Path(__file__).resolve().parents[1] / "run/assets/Worlds/CloneFac.dat"
    if not path.is_file():
        pytest.skip("local snapshot unavailable")
    status, result = gate.inspect(path)
    assert not any(status.values()), status
    assert result["world models/BSP"][1].count == 3984
    comparison = gate.compare(result, result, grid=4, polygon_rays=True)
    assert comparison["rays"] == [96, 96]
    hits, total = comparison["polygon_hit_rays"]
    assert hits == total > 0
