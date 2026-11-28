import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from camera_file import parse_camera


def read(name):
    return (Path(__file__).parent / "fixtures" / name).read_bytes().decode("utf-8")


def test_parse_ok():
    c = parse_camera(read("cam_ok.txt"))
    assert c.position == (1730.2310, -128.2151, 2998.7627) and c.screen == (1680, 1050)


def test_crlf_same():
    assert parse_camera(read("cam_crlf.txt")) == parse_camera(read("cam_ok.txt"))


def test_reordered():
    assert parse_camera(read("cam_reordered.txt")) == parse_camera(read("cam_ok.txt"))


def test_missing_up():
    with pytest.raises(ValueError, match="missing key: up"):
        parse_camera(read("cam_missing_up.txt"))


def test_fov():
    assert abs(math.degrees(2 * math.atan(parse_camera(read("cam_ok.txt")).half_size[0])) - 85.3) < 0.1
