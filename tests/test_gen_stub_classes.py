import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from gen_stub_classes import generate

SCHEMA = Path(r"C:\FoM-RE\fomr\mapedit\schema.json")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_every_schema_class_emitted():
    schema = load(SCHEMA)
    out = generate(schema)
    for name in schema:
        assert f"LITHEDIT_STUB_CLASS({name})" in out


def test_terminal_props():
    out = generate({
        "Terminal": {
            "count": 1,
            "props": {"Pos": "vector", "Name": "string", "UseType": "int"},
            "worlds": [],
        },
    })
    assert "LITHEDIT_PROP_VECTOR(Pos)" in out
    assert "LITHEDIT_PROP_LONG(UseType)" in out


def test_unknown_type_falls_back_to_string():
    out = generate({"X": {"count": 1, "props": {"Odd": "matrix"}, "worlds": []}})
    assert "LITHEDIT_PROP_STRING(Odd)" in out
    assert "unknown type matrix" in out


def test_output_is_deterministic():
    schema = load(SCHEMA)
    assert generate(schema) == generate(schema)
