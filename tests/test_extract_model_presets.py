from pathlib import Path
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from extract_model_presets import extract_presets
from editor_models import ViewportModels


def test_extracts_adjacent_prop_and_seasonal_rows_from_pe32():
    image = bytearray(0x900)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, 0x80)
    image[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", image, 0x86, 1)
    struct.pack_into("<H", image, 0x94, 96)
    struct.pack_into("<H", image, 0x98, 0x10B)
    struct.pack_into("<I", image, 0xB4, 0x400000)
    struct.pack_into("<8s4I", image, 0xF8, b".rdata", 0x700, 0x2000, 0x700, 0x200)
    cursor = 0x500

    def pointer(value):
        nonlocal cursor
        data = value.encode("ascii") + b"\0"
        address = 0x402000 + cursor - 0x200
        image[cursor:cursor + len(data)] = data
        cursor += len(data)
        return address

    def row(offset, *values):
        struct.pack_into("<" + "I" * len(values), image, offset, *map(pointer, values))

    row(0x200, "Bench A", r"Models\bench.ltb", r"Skins\bench.dtx")
    row(0x230, "Bench B", r"Models\bench.ltb", r"Skins\blue.dtx")
    struct.pack_into("<I", image, 0x23C, pointer(r"RS\transparent.ltb"))
    struct.pack_into("<f", image, 0x248, 2.5)
    row(0x260, "Isolated", r"Models\loose.ltb", r"Skins\loose.dtx")
    # Leave a gap between the adjacent pair and the isolated lookalike.
    image[0x2C0:0x2CC] = image[0x260:0x26C]
    image[0x260:0x26C] = bytes(12)

    models = [r"Models\cold.ltb", r"Models\warm.ltb"] * 2
    skins = [r"Skins\snow.dtx", r"Skins\leaf.dtx;Skins\bark.dtx"] * 2
    row(0x300, "Plant A", *models, *skins)
    row(0x3A8, "Plant B", *models, *skins)
    # Service row: name, small ID, model, skin list, render style, size.
    struct.pack_into("<5If", image, 0x460, pointer("Schematic Market"), 9,
                     pointer(r"Models\market.ltb"), pointer(r"Skins\m1.dtx;Skins\m2.dtx"),
                     pointer(r"RS\default.ltb"), 2.5)

    presets = extract_presets(bytes(image))
    assert set(presets) == {"Bench A", "Bench B", "Plant A", "Plant B", "service:Schematic Market"}
    assert presets["service:Schematic Market"] == {
        "models": [r"Models\market.ltb"], "skins": [[r"Skins\m1.dtx", r"Skins\m2.dtx"]],
        "styles": [[r"RS\default.ltb"]], "scale": 1.0}
    assert presets["Bench A"] == {"models": [r"Models\bench.ltb"], "skins": [[r"Skins\bench.dtx"]],
                                  "styles": [[]], "scale": 1.0}
    assert presets["Bench B"]["styles"] == [[r"RS\transparent.ltb"]]
    assert presets["Bench B"]["scale"] == 2.5
    assert presets["Plant A"]["models"] == [models[i] for i in (1, 2, 3, 0)]
    assert presets["Plant A"]["skins"][0] == [r"Skins\leaf.dtx", r"Skins\bark.dtx"]

    viewport = ViewportModels.__new__(ViewportModels)
    viewport.season = "winter"
    assert viewport.variant(presets["Plant A"]) == (models[3], skins[3].split(";"), [])
    assert viewport.variant(presets["Bench A"]) == (r"Models\bench.ltb", [r"Skins\bench.dtx"], [])


def test_rejects_non_pe():
    with pytest.raises(ValueError, match="Expected a PE"):
        extract_presets(b"plain text")
