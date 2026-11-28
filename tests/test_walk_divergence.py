import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "checks"))
from walk_divergence import first_difference


def step(x, y=0, support=True):
    return {
        "start": (0, 0, 0), "target": (8, 0, 0), "horizontal": (x, 0, 0),
        "end": (x, y, 0), "support": {"normal": (0, 1, 0), "face": (0, 1)} if support else None,
    }


@pytest.mark.parametrize("candidate, category", [
    (step(7.5), "a"),
    (step(0), "b"),
    (step(8, -8, False), "c"),
    (step(8, -2), "d"),
])
def test_first_difference_includes_transient_divergence(candidate, category):
    reference = {"steps": [step(8), step(8), step(8)]}
    repack = {"steps": [step(7.995), candidate, step(8)]}
    result = first_difference(reference, repack)
    assert (result["step"], result["category"]) == (2, category)
