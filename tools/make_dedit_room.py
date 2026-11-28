"""Write the synthetic room used to check the DEdit terrain pipeline."""

import argparse
import struct
from pathlib import Path


def box(x0, x1, y0, y1, z0, z1):
    points = (
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    )
    faces = (
        ("3 2 1 0", "0 0 -1", -z0, "1 0 0", "0 1 0"),
        ("4 5 6 7", "0 0 1", z1, "1 0 0", "0 1 0"),
        ("0 4 7 3", "-1 0 0", -x0, "0 0 1", "0 1 0"),
        ("5 1 2 6", "1 0 0", x1, "0 0 1", "0 1 0"),
        ("0 1 5 4", "0 -1 0", -y0, "1 0 0", "0 0 1"),
        ("7 6 2 3", "0 1 0", y1, "1 0 0", "0 0 1"),
    )
    vertices = " ".join(f"({x} {y} {z} 255 255 255 255)" for x, y, z in points)
    polygons = "\n".join(
        f'(editpoly (f {indices}) (n {normal}) (dist {distance}) '
        f'(textureinfo (0 0 0) ({u}) ({v}) (sticktopoly 1) (name "LithEditRoom.dtx")) '
        '(flags) (shade 0 0 0) (physicsmaterial "Default") (surfacekey "") (textures ()))'
        for indices, normal, distance, u, v in faces
    )
    return f"(polyhedron ((color 128 128 128) (pointlist {vertices}) (polylist ({polygons}))))"


def room():
    walls = (
        (-144, 144, -16, 0, -144, 144),
        (-144, 144, 160, 176, -144, 144),
        (-144, -128, 0, 160, -144, 144),
        (128, 144, 0, 160, -144, 144),
        (-128, 128, 0, 160, -144, -128),
        (-128, 128, 0, 160, 128, 144),
    )
    brushes = "\n".join(box(*wall) for wall in walls)
    nodes = "\n".join(
        f'(worldnode (type brush) (brushindex {index}) (nodeid {index + 2}) '
        '(flags ()) (properties (name "Brush") (propid 1)))'
        for index in range(len(walls))
    )
    return f"""(world
(header ((versioncode 2) (infostring "AmbientLight 48 48 48")))
(polyhedronlist ({brushes}))
(nodehierarchy
 (worldnode (type null) (label "Room") (nodeid 1) (flags (worldroot expanded))
  (properties (propid 0))
  (childlist ({nodes}
   (worldnode (type object) (nodeid 8) (flags ()) (properties (name "Light") (propid 2)))
   (worldnode (type object) (nodeid 9) (flags ()) (properties (name "GameStartPoint") (propid 3)))))))
(globalproplist (
 (proplist ())
 (proplist ((string "Type" () (data "Normal")) (string "Lighting" () (data "Lightmap"))))
 (proplist ((string "Name" () (data "RoomLight"))
            (vector "Pos" () (data (vector (0 96 0))))
            (color "LightColor" () (data (vector (255 220 175))))
            (real "LightRadius" () (data 384))
            (real "BrightScale" () (data 1))))
 (proplist ((string "Name" () (data "RoomStart"))
            (vector "Pos" () (data (vector (0 64 -72))))))))
)
"""


def texture():
    """A 32-bit DTX v-5 header followed by four BGRA mip levels."""
    pixels = bytearray()
    for size in (32, 16, 8, 4):
        for y in range(size):
            for x in range(size):
                shade = 192 if ((x * 4 // size) + (y * 4 // size)) % 2 else 160
                pixels.extend((shade, shade, shade, 255))
    return struct.pack("<Ii4Hii12s128s", 0, -5, 32, 32, 4, 0, 8, 0, b"\0\4", b"") + pixels


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--texture", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("x", encoding="ascii") as output:
        output.write(room())

    with args.texture.open("xb") as output:
        output.write(texture())
