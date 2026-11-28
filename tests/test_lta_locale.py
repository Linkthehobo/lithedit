from pathlib import Path
import re

from hidden_process import run_hidden


ROOT = Path(__file__).resolve().parents[1]
EDITOR = ROOT / "build" / "workflow-tools" / "RelWithDebInfo" / "DEdit.exe"


def test_world_round_trips_under_comma_decimal_locale(tmp_path):
    source = tmp_path / "source.lta"
    source.write_text(
        """
(world (header ((versioncode 2) (infostring "Test")))
 (polyhedronlist ())
 (nodehierarchy
  (worldnode (type null) (label "Root") (nodeid 1) (flags (worldroot))
   (properties (propid 0))))
 (globalproplist (
  (proplist (
   (vector "Pos" (distance) (data (vector (1.25 -2.5 3.75))))
   (rotation "Rotation" () (data (eulerangles (0.125 -0.25 0.5))))
   (real "Radius" () (data 6.25e1))
   (real "SignedZero" () (data -0))
   (real "Comma" () (data 1,5))
   (real "Trailing" () (data 2.5foo))
   (real "Hex" () (data 0x1p4))
   (real "NaN" () (data nan))
   (real "Infinity" () (data inf)))))))
""",
        encoding="ascii",
    )
    for pass_number in (1, 2):
        output = tmp_path / f"pass-{pass_number}.lta"
        assert run_hidden(EDITOR, ["--roundtrip-lta-de-DE", source, output], tmp_path) == 0
        saved = " ".join(output.read_text(encoding="ascii").split())
        assert "( vector (1.25 -2.5 3.75) )" in saved
        assert "(eulerangles (0.125 -0.25 0.5) )" in saved
        for name, value in {
            "Radius": "62.5",
            "SignedZero": "-0",
            "Comma": "0",
            "Trailing": "0",
            "Hex": "0",
            "NaN": "0",
            "Infinity": "0",
        }.items():
            assert re.search(rf'"{name}"[^()]*\([^()]*\)\s*\( data {value} \)', saved)
        source = output


def test_native_save_roundtrips_small_uv_components(tmp_path):
    import struct
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    from make_dedit_room import room

    source = tmp_path / "source.lta"
    saved = tmp_path / "saved.lta"
    tiny = "1.23456789e-7"
    source.write_text(room().replace(
        '(textureinfo (0 0 0) (1 0 0) (0 1 0)',
        f'(textureinfo (0 0 0) (1 {tiny} 0) ({tiny} 1 0)', 1,
    ), encoding="ascii")
    assert run_hidden(EDITOR, ["--roundtrip-lta-de-DE", source, saved], tmp_path) == 0
    match = re.search(r"\(\s*textureinfo\s*\([^)]*\)\s*\(\s*1 (\S+) 0\s*\)\s*\(\s*(\S+) 1 0\s*\)",
                      saved.read_text(encoding="ascii"))
    assert match
    assert all(struct.pack("<f", float(component)) == struct.pack("<f", float(tiny))
               for component in match.groups())
