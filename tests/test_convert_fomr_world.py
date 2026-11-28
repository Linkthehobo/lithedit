from pathlib import Path
import io
import math
import struct
import sys

import pytest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from convert_fomr_world import blocker_faces, derive_uv, dot, merge_polygons, model_children, numbers, object_property, sub, surface_type


def test_merge_adjacent_triangles_into_quad():
    a, b, c, d = (0,0,0), (2,0,0), (2,2,0), (0,2,0)
    assert merge_polygons((a,b,c), (a,c,d), (0,0,1)) == (a,b,c,d)


def test_merge_refuses_fold_or_concave_union():
    a, b, c, d = (0,0,0), (2,0,0), (2,2,0), (0,2,1)
    assert merge_polygons((a,b,c), (a,c,d), (0,0,1)) is None
    assert merge_polygons((a,b,c), (a,c,(-1,-2,0)), (0,0,1)) is None


def test_uv_reconstructs_texels_on_an_oblique_plane():
    points = ((7,4,1), (10,4,4), (8,8,2))
    uvs = ((1.25,-1.75), (1.75,-1.25), (1.125,-1.0))
    size = (128, 256)
    origin, p, q = derive_uv(points, uvs, size)
    for point, uv in zip(points, uvs):
        for axis, dimension, value in zip((p,q), size, uv):
            actual = dot(sub(point,origin), axis)/dimension
            assert math.isclose(actual-value, round(actual-value), abs_tol=1e-10)


def test_passthrough_uses_native_lta_types():
    def prop(type, name, value, raw=b"", flags=0):
        return SimpleNamespace(type=type, name=name, value=value, raw=raw, flags=flags)
    assert object_property(prop(0,"Texture",r"Tex\stone.dtx")) == r'(string "Texture" () (data "Tex\stone.dtx"))'
    assert object_property(prop(1,"Pos",[1,2,3])) == '(vector "Pos" () (data (vector (1 2 3))))'
    assert object_property(prop(7,"Rotation",[0,.5,-1,0])) == '(rotation "Rotation" () (data (eulerangles (0 0.5 -1))))'
    assert object_property(prop(4,"Mask",None,struct.pack("<f",42))) == '(flags "Mask" () (data 42))'
    assert object_property(prop(0, "Target", "Gate", flags=0x2040)) == '(string "Target" (objectlink group1) (data "Gate"))'


def test_model_children_only_routes_main_geometry_to_root():
    roots, door = [], []
    assert model_children("PhysicsBSP", True, {}, roots) is roots
    assert model_children("Door", False, {"door": [door]}, roots) is door
    for owners in ({}, {"door": [door, []]}):
        with pytest.raises(ValueError, match="world-model owner"):
            model_children("Door", False, owners, roots)

@pytest.mark.parametrize(("flags", "kind"), [
    (0, "NonSolid"), (1, "Normal"), (4, "NonSolid"), (5, "Normal"),
    (17, "SkyPortal"), (2, "RenderOnly"), ((1 << 17) | 6, "Blocker"),
    ((1 << 10) | 6, "ParticleBlocker"), ((1 << 21) | 6, "Occluder"),
])
def test_surface_type_uses_flags(flags, kind):
    assert surface_type(flags) == kind


def test_blocker_sections_are_imported_separately():
    polygon = struct.pack("<I4fI9fI", 1, 0, 0, 1, 0, 3,
                          0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
    header = bytes(16) + struct.pack("<3I", 28, 28+len(polygon), 28+2*len(polygon))
    faces = list(blocker_faces(io.BytesIO(header + polygon * 2)))
    assert [face.brush_type for face in faces] == ["Blocker", "ParticleBlocker"]
    assert all(face.normal == (0, 0, 1) for face in faces)


@pytest.mark.parametrize("bits", [0x80000000, 0x3CCCCCCD, 0x380204AA, 0x00000001, 0x7F7FFFFF])
def test_float32_text_round_trips(bits):
    raw = struct.pack("<I", bits)
    value, = struct.unpack("<f", raw)
    assert struct.pack("<f", float(numbers((value,)))) == raw


def test_longint_uses_jupiter_float_payload_and_preserves_signed_zero_position():
    longint = SimpleNamespace(type=6, name="Volume", raw=struct.pack("<f", 100.0), flags=0)
    assert object_property(longint) == '(longint "Volume" () (data 100))'
    position = SimpleNamespace(type=1, name="Pos", value=[-0.0, 0.0, -0.0], flags=0)
    assert object_property(position, (0, 1, 0)) == '(vector "Pos" () (data (vector (-0 1 -0))))'


def test_converted_world_header_records_converter_version(tmp_path, monkeypatch):
    import convert_fomr_world as converter

    source = tmp_path / "source.dat"
    source.touch()
    output = tmp_path / "converted.lta"
    model = SimpleNamespace(world_info_flag=16, world_name=SimpleNamespace(data="MainWorld"))
    data = SimpleNamespace(
        world_tree=SimpleNamespace(world_models=[model]),
        render_data=SimpleNamespace(render_nodes=[]),
        world=SimpleNamespace(world_info_string=SimpleNamespace(data="original info"),
                              world_offset=SimpleNamespace(x=0, y=0, z=0)),
    )
    monkeypatch.setattr(converter, "reconstruct", lambda *args: iter(()))
    monkeypatch.setattr(converter, "blocker_faces", lambda stream: iter(()))
    parser = SimpleNamespace(from_io=lambda stream: data)
    world = SimpleNamespace(load=lambda path: SimpleNamespace(objects=[]))

    converter.convert(source, output, parser, world)

    header = output.read_text().splitlines()[0]
    assert f'(comment "LithEdit converter {converter.converter_stamp()}")' in header
    assert '(infostring "original info")' in header


def test_invisible_bsp_faces_with_different_clipping_get_separate_brushes(tmp_path, monkeypatch):
    import convert_fomr_world as converter

    def vec(x, y, z):
        return SimpleNamespace(x=x, y=y, z=z)

    model = SimpleNamespace(
        world_info_flag=16,
        world_name=SimpleNamespace(data="PhysicsBSP"),
        polygons=[
            SimpleNamespace(vertices_indices=(0, 1, 2), surface_index=0, plane_index=0),
            SimpleNamespace(vertices_indices=(0, 2, 3), surface_index=1, plane_index=0),
        ],
        points=[vec(0, 0, 0), vec(1, 0, 0), vec(1, 1, 0), vec(0, 1, 0)],
        surfaces=[
            SimpleNamespace(flags=0x1005, texture_index=0),
            SimpleNamespace(flags=0x40001005, texture_index=0),
        ],
        texture_names=[""],
        planes=[SimpleNamespace(normal=vec(0, 0, 1), dist=0)],
    )
    data = SimpleNamespace(
        world_tree=SimpleNamespace(world_models=[model]),
        render_data=SimpleNamespace(render_nodes=[]),
        world=SimpleNamespace(world_info_string=None, world_offset=vec(0, 0, 0)),
    )
    monkeypatch.setattr(converter, "blocker_faces", lambda stream: iter(()))
    parser = SimpleNamespace(from_io=lambda stream: data)
    world = SimpleNamespace(load=lambda path: SimpleNamespace(objects=[]))
    source = tmp_path / "source.dat"
    output = tmp_path / "converted.lta"
    source.touch()

    result = converter.convert(source, output, parser, world)

    assert output.read_text().count('(bool "ClipLight" () (data 0))') == 1
    assert result["brushes"] == 2
    assert result["polygons"] == 2
