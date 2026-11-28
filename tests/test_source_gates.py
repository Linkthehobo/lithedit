from pathlib import Path
import re
import struct
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "checks"))
import source_gates


@pytest.fixture(params=["compact", "dedit"])
def room(request):
    return ROOT / "tests" / "fixtures" / f"lta_room_{request.param}.lta"


def test_unchanged_has_no_problems(room):
    assert source_gates.brush_property_problems(room, room) == []


def test_zeroed_visibility_is_reported(room, tmp_path):
    edited = tmp_path / room.name
    edited.write_bytes(re.sub(rb'("(?:Visible|ReceiveLight)" \(\) \(data )1', rb'\g<1>0', room.read_bytes()))
    problems = source_gates.brush_property_problems(room, edited)
    assert len(problems) == 3
    for name in ("Floor", "Wall", "Ramp"):
        assert any(name in row and "Visible" in row and "ReceiveLight" in row for row in problems)


def test_dropped_property_is_reported(room, tmp_path):
    edited = tmp_path / room.name
    edited.write_bytes(room.read_bytes().replace(b'(bool "Visible" () (data 1)) ', b'', 1))
    (problem,) = source_gates.brush_property_problems(room, edited)
    assert "Floor" in problem and "Visible" in problem


def test_moved_brush_is_not_a_problem(room, tmp_path):
    edited = tmp_path / room.name
    def move(match):
        return match[1] + str(float(match[2]) + 16).encode()
    data, count = re.subn(rb'(\(-?\d+(?:\.\d+)? )(-?\d+(?:\.\d+)?)(?= -?\d+(?:\.\d+)? 255)', move,
                          room.read_bytes(), count=8)
    assert count == 8
    edited.write_bytes(data)
    assert source_gates.brush_property_problems(room, edited) == []


def write_lightmap_dat(path, colours):
    # One render block and one atlas with a texel per polygon.
    pack = struct.pack
    count = len(colours)
    raw = bytes([count - 1]) + bytes(channel for rgb in colours for channel in rgb)
    section = pack("<HHBIHIII", 0, 0, 2, count, 0, count, 1, len(raw)) + raw
    pitch = 1 << (count - 1).bit_length()
    vertices = b"".join(
        pack("<5f48x", x, y, 0, (i + 0.5) / pitch, 0.5)
        for i in range(count) for x, y in ((0, 0), (1, 0), (0, 1))
    )
    triangles = b"".join(pack("<4I", 3*i, 3*i+1, 3*i+2, i) for i in range(count))
    path.write_bytes(
        pack("<7I", 85, 0, 0, 0, 0, 0, 28)
        + pack("<I24xI", 1, 1) + section + pack("<I", 3 * count) + vertices
        + pack("<I", count) + triangles + bytes(29)
    )


def test_render_problems_flags_unlit_build(tmp_path):
    good = tmp_path / "good.dat"
    bad = tmp_path / "bad.dat"
    write_lightmap_dat(good, [(32, 32, 32), (16, 16, 16), (0, 0, 0)])
    write_lightmap_dat(bad, [(1, 1, 1), (0, 0, 0), (0, 0, 0)])
    assert source_gates.lighting_coverage(good) == (2, 3)
    assert source_gates.lighting_coverage(bad) == (0, 3)
    assert source_gates.render_problems(good) == []
    assert len(source_gates.render_problems(bad)) == 1
    assert source_gates.render_problems(good, good) == []
    assert len(source_gates.render_problems(bad, good)) == 1


def test_object_property_gate_only_allows_the_named_value(room, tmp_path):
    data = room.read_bytes().replace(b"(type brush) (brushindex 0)", b"(type object)", 1)
    base, edited = tmp_path / "base.lta", tmp_path / "edited.lta"
    base.write_bytes(data)
    edited.write_bytes(data.replace(b'(bool "Visible" () (data 1))',
                                    b'(bool "Visible" () (data 0))', 1))
    assert source_gates.object_property_problems(base, edited)
    allowed = {2: {"Visible"}}
    assert source_gates.object_property_problems(base, edited, allowed=allowed) == []
    edited.write_bytes(data.replace(b'(bool "Visible" () (data 1))',
                                    b'(longint "Visible" () (data 1))', 1))
    assert source_gates.object_property_problems(base, edited, allowed=allowed)
    edited.write_bytes(data.replace(b'(bool "ReceiveLight" () (data 1))', b'', 1))
    assert source_gates.object_property_problems(base, edited, allowed=allowed)
