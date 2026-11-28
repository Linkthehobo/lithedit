from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "checks"))
from movement_quality import Geometry


def floor(y, width=64):
    return ((0, 1, 0, y),
            [(-width, y, -width), (width, y, -width), (width, y, width), (-width, y, width)])


def wall(z):
    return ((0, 0, 1, z), [(-64, 0, z), (64, 0, z), (64, 80, z), (-64, 80, z)])


def geometry(*faces):
    return Geometry(SimpleNamespace(polygons=faces), np.zeros(3))


def test_cancelled_tangent_move_requires_clear_sweep_and_near_wall():
    step = dict(start=(0, 36.1, 0), target=(8, 36.1, 0), horizontal=(0, 36.1, 0),
                end=(0, 36.1, 0), support={"face": (1, 0)})
    assert set(geometry(floor(0), wall(-16)).judge(step)) == {"snag"}
    assert geometry(floor(0), wall(-15)).judge(step) == {}
    assert geometry(floor(0)).judge(step) == {}
    blocker = ((-1, 0, 0, -23), [(23, 0, -8), (23, 80, -8), (23, 80, 8), (23, 0, 8)])
    assert geometry(floor(0), wall(-16), blocker).judge(step) == {}


def test_drop_through_floor_requires_full_footprint():
    step = dict(start=(0, 36.1, 0), target=(8, 36.1, 0), horizontal=(8, 36.1, 0),
                end=(8, 28.1, 0), support=None)
    assert set(geometry(floor(0)).judge(step)) == {"fall_through"}
    assert geometry(floor(0, width=10)).judge(step) == {}
    step["end"] = (40, 28.1, 0)
    assert geometry(floor(0, width=32)).judge(step) == {}


def test_support_can_be_real_on_partial_footprint():
    step = dict(start=(0, 36.1, 0), target=(8, 36.1, 0), horizontal=(8, 36.1, 0),
                end=(8, 36.1, 0), support={"face": (1, 0)})
    assert geometry(floor(0, width=10)).judge(step) == {}
    assert set(geometry(floor(-4)).judge(step)) == {"phantom_support"}


def test_slide_down_slope_that_lands_at_geometry_height():
    slope = ((-0.4472135955, 0.894427191, 0, 0),
             [(-64, -32, -64), (64, 32, -64), (64, 32, 64), (-64, -32, 64)])
    step = dict(start=(8, 48.1, -8), target=(8, 48.1, 0), horizontal=(8, 48.1, 0),
                end=(4, 46.1, 0), support={"face": (1, 0)})
    assert geometry(slope).judge(step) == {}

def test_full_report_intervals_resample_routes_and_bound_unseen_defects():
    from report_movement_all import intervals

    # Repeated defects on one route must stay together in each resample.
    rates = intervals([[64, 64, 0, 0], [64, 0, 0, 0]])
    assert rates[0] == (500, 0, 1000)
    assert rates[1][:2] == (0, 0)
    assert 800 < rates[1][2] < 850
    assert intervals([]) == [None, None, None]
