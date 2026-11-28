"""Resolve and stage local viewport model resources."""

import json
from functools import lru_cache
from math import cos, isfinite, sin
from struct import calcsize, error as StructError, unpack_from
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from shutil import copyfile

from extract_model_presets import extract_presets
from guard import guard_path, project_path
import edit_config


# Catalog slots follow the reordered seasonal table from extract_model_presets.
SEASONS = ("summer", "fall", "winter", "spring")


def ltb_bounds(data):
    """Read model-space bounds from the highest-detail D3D LTB vertex streams."""
    offset = 0

    def read(fmt):
        nonlocal offset
        values = unpack_from("<" + fmt, data, offset)
        offset += calcsize("<" + fmt)
        return values[0] if len(values) == 1 else values

    def skip(size):
        nonlocal offset
        offset += size
        if size < 0 or offset > len(data):
            raise ValueError("Truncated LTB")

    low = [float("inf")] * 3
    high = [-float("inf")] * 3
    try:
        kind, version = read("BxH")
        skip(16)
        model_version = read("I")
        if kind != 1 or version != 9 or model_version not in {23, 24, 25}:
            return None
        skip(15 * 4)  # ModelAllocations
        skip(read("H"))  # Command string
        skip(4)  # Visibility radius
        skip(read("I") * (68 if model_version >= 24 else 64))
        for _ in range(read("I")):
            skip(read("H"))  # Piece name
            lods = read("I")
            skip(4 * lods + 8)
            for lod in range(lods):
                skip(25)  # Textures, render style and priority
                mesh_type, size = read("II")
                end = offset + size
                if lod == 0 and mesh_type != 7:
                    if mesh_type not in {4, 5, 6}:
                        return None
                    vertices = read("I")
                    if mesh_type == 6:
                        skip(4)  # Unique vertex count
                    polygons, bones_per_tri, bones_per_vertex = read("III")
                    reindexed = read("?") if mesh_type == 5 else False
                    streams = read("4I")
                    blend_bytes = 0
                    if mesh_type == 5:
                        palette = read("?")
                        bones = bones_per_vertex if palette else bones_per_tri
                        if not 1 <= bones <= 4 or (palette and bones == 1):
                            return None
                        blend_bytes = 4 * (bones - 1 + int(palette))
                        if palette:
                            skip(8)
                            if reindexed:
                                skip(read("I") * 4)
                    else:
                        skip(4 if mesh_type == 4 else 8)
                    for flags in streams:
                        if flags & ~0x1ff:
                            return None
                        uv_sets = ((flags >> 4) & 15).bit_length()
                        stride = (12 * bool(flags & 1) + 12 * bool(flags & 2)
                                  + 4 * bool(flags & 4) + 4 * bool(flags & 8)
                                  + 8 * uv_sets + 24 * bool(flags & 256))
                        if flags & 1:
                            stride += blend_bytes
                        start = offset
                        skip(stride * vertices)
                        if offset + polygons * 6 > end:
                            return None
                        if flags & 1:
                            for index in range(vertices):
                                vertex = unpack_from("<3f", data, start + index * stride)
                                if any(not isfinite(value) or abs(value) > 1e7 for value in vertex):
                                    return None
                                for axis, value in enumerate(vertex):
                                    low[axis] = min(low[axis], value)
                                    high[axis] = max(high[axis], value)
                skip(end - offset)
                skip(read("B"))  # Used node list
    except (StructError, ValueError):
        return None
    return tuple(zip(low, high)) if isfinite(low[1]) else None


@lru_cache(maxsize=256)
def _cached_bounds(path, modified, size):
    return ltb_bounds(path.read_bytes())


def model_bottom(bounds, rotation, scale):
    """Lowest Y of the scaled box under the engine's yaw/pitch/roll transform."""
    pitch, _, roll = rotation
    vertical = (sin(roll) * cos(pitch), cos(roll) * cos(pitch), -sin(pitch))
    return sum(min(a * axis * factor, b * axis * factor)
               for (a, b), axis, factor in zip(bounds, vertical, scale))


class ViewportModels:
    season = "summer"

    def variant(self, preset):
        index = SEASONS.index(self.season)
        fields = tuple(preset[key] for key in ("models", "skins", "styles"))
        if any(index >= len(values) for values in fields) or not fields[0][index]:
            index = 0
        return tuple(values[index] for values in fields)

    def __init__(self, source):
        self.source = Path(source)
        self.root = edit_config.ROOT
        self.target = project_path(self.root, self.root / "build/editor-models")
        self.target.mkdir(parents=True, exist_ok=True)
        self.presets = {}
        self.staged = {}
        self.preset_warning = ""
        preset_source = self.source / "Object.lto"
        try:
            guard_path(preset_source)
            self.presets = extract_presets(preset_source.read_bytes())
        except (OSError, ValueError) as error:
            self.preset_warning = " ".join(
                f"Could not load model presets from {preset_source}: {error}".splitlines())
        catalog = project_path(self.root, self.target / "presets.json")
        self._write(catalog, lambda temp: temp.write_text(json.dumps(self.presets, indent=2) + "\n",
                                                         encoding="utf-8"))

    @staticmethod
    def _write(destination, write):
        with NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temp = Path(stream.name)
        try:
            write(temp)
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)

    def stage(self, path, root, extension):
        resource = PureWindowsPath(path)
        if (resource.anchor or ".." in resource.parts or len(resource.parts) < 2
                or any(":" in part for part in resource.parts)
                or resource.parts[0].lower() != root or resource.suffix.lower() != extension):
            return ""
        relative = str(resource).lower()
        if relative not in self.staged:
            source = self.source / relative
            guard_path(source)
            destination = project_path(self.root, self.target / "viewport" / relative)
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                source.stat()
                if not destination.is_file() or destination.read_bytes() != source.read_bytes():
                    self._write(destination, lambda temp: copyfile(source, temp))
                self.staged[relative] = "viewport\\" + relative
            except OSError:
                self.staged[relative] = ""
        return self.staged[relative]

    def resolve(self, actor):
        def value(key):
            prop = actor.properties.get(key)
            return prop.value if prop and prop.kind == "string" else ""

        styles = []
        filename = value("Filename")
        skins = (value("Skins") or value("Skin")).split(";")
        preset = self._preset(actor)
        if preset:
            filename, skins, styles = self.variant(preset)
        if not filename and actor.class_name in ("Plant", "PropType") and value("Type"):
            return "", [], []
        if (actor.class_name == "GameStartPoint"
                or PureWindowsPath(filename).suffix.lower() not in {".abc", ".ltb"}):
            return None
        filename = str(PureWindowsPath(filename).with_suffix(".ltb"))
        model = self.stage(filename, "models", ".ltb")
        if not model and preset and filename.casefold() != preset["models"][0].casefold():
            filename = str(PureWindowsPath(preset["models"][0]).with_suffix(".ltb"))
            model = self.stage(filename, "models", ".ltb")
            skins, styles = preset["skins"][0], preset["styles"][0]
        return (model, [self.stage(skin.strip(), "skins", ".dtx") for skin in skins[:32]],
                [self.stage(style.strip(), "rs", ".ltb") for style in styles[:4]])

    def bounds(self, mesh):
        if not mesh.startswith("viewport\\"):
            return None
        try:
            path = project_path(self.root, self.target / mesh)
            info = path.stat()
            return _cached_bounds(path, info.st_mtime_ns, info.st_size)
        except (OSError, ValueError):
            return None

    def _preset(self, actor):
        # The game picks these models in code by preset name; the map's own
        # Filename/Skin values for services and terminals are editor placeholders.
        key, prefix = {"Plant": ("Type", ""), "PropType": ("Type", ""),
                       "WorldServiceObject": ("Preset", "service:"),
                       "Terminal": ("Type", "service:")}.get(actor.class_name, (None, ""))
        prop = actor.properties.get(key) if key else None
        if prop and prop.kind == "string" and prop.value:
            return self.presets.get(prefix + prop.value)
        return None

    def scale(self, actor):
        return (self._preset(actor) or {}).get("scale", 1.0)
