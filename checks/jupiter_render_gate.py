r"""Gate: does the GPL Jupiter Ex renderer's loader read FoM:R world .dat files exactly?
Python mirror of CWorldClientBSP::LoadRenderData: CD3D_RenderWorld::Load / CD3D_RenderBlock::Load + light groups (runtime/render_a/src/sys/d3d/d3d_renderworld.cpp:101,
d3d_renderblock.cpp:441) including the engine's index/tri-count asserts. Pass = every block parses, indices in range,
and the render section ends exactly at end of file.
usage: python -I jupiter_render_gate.py <worlds_dir_or_dat>..."""
import glob, os, struct, sys

VERT = 4 * (3 + 2 + 2) + 4 + 4 * 9  # SRBVertex: pos, uv0, uv1, color, normal, tangent, binormal = 68 bytes


class R:
    def __init__(s, d, o): s.d, s.o = d, o
    def u(s, f):
        v = struct.unpack_from(f, s.d, s.o); s.o += struct.calcsize(f); return v if len(v) > 1 else v[0]
    def string(s):
        n = s.u("<H")
        start = s.o
        s.skip(n)
        return s.d[start:s.o]
    def skip(s, n):
        if s.o + n > len(s.d): raise ValueError("read past end")
        s.o += n


def poly(r, occluder=False):
    n = r.u("<B")
    assert n > 2, "Invalid geometry poly found"
    r.skip(12 * n + 16)
    if occluder: r.skip(4)


def block(r, textures=None, lightmapped=None, block_index=0, polygon_ids=None):
    r.skip(24)  # center, halfdims
    tri_total = 0
    sections = []
    polygon_materials = {}
    atlases = []
    for _ in range(r.u("<I")):  # sections
        materials = (r.string(), r.string())  # kNumTextures = 2
        if textures is not None:
            textures.update(name for name in materials if name)
        shader = r.u("<B"); n = r.u("<I"); assert n, "nTriCount != 0"; tri_total += n
        r.string()  # texture effect
        # Jupiter runtime/render_a/src/sys/d3d/d3d_renderblock.cpp:538-544
        width, height, size = r.u("<3I")
        start = r.o
        r.skip(size)
        sections.append((n, width, height, start, size, materials, shader))
    nv = r.u("<I")
    vertices = r.o
    r.skip(nv * VERT)
    nt = r.u("<I")
    assert nt == tri_total, f"block tris {nt} != section tris {tri_total}"
    # Jupiter runtime/render_a/src/sys/d3d/d3d_renderblock.cpp:580-619
    for section_index, (count, width, height, start, size, materials, shader) in enumerate(sections):
        triangles = []
        for _ in range(count):
            a, b, c, _poly = r.u("<4I")
            assert a < nv and b < nv and c < nv, "Invalid index found"
            if polygon_ids is not None:
                polygon_ids.add(_poly)
            if lightmapped is not None:
                if size:
                    triangles.append((a, b, c, _poly))
                if any(materials):
                    polygon_materials.setdefault(_poly, set()).update(filter(None, materials))
        if triangles:
            atlases.append((triangles, width, height, start, size, section_index, shader))
    for triangles, width, height, start, size, section_index, shader in atlases:
        lightmapped(r.d, vertices, triangles, width, height, r.d[start:start + size],
                    (block_index, section_index, shader), polygon_materials)
    for _ in range(r.u("<I")): poly(r)  # sky portals
    for _ in range(r.u("<I")): poly(r, True)  # occluders
    for _ in range(r.u("<I")):  # light groups
        r.skip(r.u("<H")); r.skip(12); r.skip(r.u("<I"))
        for _ in range(r.u("<I")):
            for _ in range(r.u("<I")):
                r.skip(16); r.skip(r.u("<I"))
    r.u("<B"); r.skip(8)  # child flags + 2 child indices
    return nv, nt


def world(r, model_names=None, textures=None, lightmapped=None, polygon_counts=None):
    v = t = 0
    polygon_ids = set() if polygon_counts is not None else None
    for index in range(r.u("<I")):
        a, b = block(r, textures, lightmapped, index, polygon_ids); v += a; t += b
    if polygon_counts is not None:
        polygon_counts.append(len(polygon_ids))
    for _ in range(r.u("<I")):  # world models
        n = r.u("<H")
        name = r.d[r.o:r.o+n]
        r.skip(n)
        if model_names is not None:
            model_names.append(name)
        a, b = world(r, textures=textures, polygon_counts=polygon_counts); v += a; t += b
    return v, t


def check(path, model_names=None, textures=None, lightmapped=None, polygon_counts=None):
    d = open(path, "rb").read()
    ver = struct.unpack_from("<I", d, 0)[0]
    if ver != 85: return f"SKIP version {ver}"
    r = R(d, struct.unpack_from("<6I", d, 4)[5])  # header offset 6 = render data
    try:
        v, t = world(r, model_names, textures, lightmapped, polygon_counts)
        for _ in range(r.u("<I")):  # CWorldClientBSP::LoadRenderData light groups (world_client_bsp.cpp:363, light_table.cpp:234)
            r.skip(r.u("<H")); r.skip(12 + 12)  # id string, color, min
            ex, ey, ez = r.u("<3i"); assert min(ex, ey, ez) >= 0, "negative light group extents"
            r.skip(ex * ey * ez)
    except (AssertionError, ValueError, struct.error) as e:
        return f"FAIL at {r.o:#x}: {e}"
    return ("ok  " if r.o == len(d) else f"FAIL ends {len(d) - r.o} bytes early ") + f"{v} verts {t} tris"


if __name__ == "__main__":
    paths = []
    for a in sys.argv[1:]:
        paths += sorted(glob.glob(os.path.join(a, "**", "*.dat"), recursive=True)) if os.path.isdir(a) else [a]
    res = [(p, check(p)) for p in paths]
    for p, s in res: print(f"{s:60} {os.path.basename(p)}")
    print(f"\n{sum(s.startswith('ok') for _, s in res)} ok, {sum(s.startswith('FAIL') for _, s in res)} fail, "
          f"{sum(s.startswith('SKIP') for _, s in res)} skip")
