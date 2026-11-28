"""Extract editor model presets from a local Object.lto copy without loading it."""

import argparse
import json
import math
import struct
from pathlib import Path, PureWindowsPath


def _resource(path, extension):
    resource = PureWindowsPath(path)
    return (not resource.anchor and ".." not in resource.parts
            and resource.suffix.lower() == extension)


def extract_presets(data):
    if len(data) < 64 or data[:2] != b"MZ":
        raise ValueError("Expected a PE file")
    pe, = struct.unpack_from("<I", data, 60)
    if pe + 24 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Invalid PE signature")
    count, = struct.unpack_from("<H", data, pe + 6)
    size, = struct.unpack_from("<H", data, pe + 20)
    optional = pe + 24
    if size < 96 or data[optional:optional + 2] != b"\x0b\x01":
        raise ValueError("Expected PE32")
    if optional + size + 40 * count > len(data):
        raise ValueError("Truncated PE headers")
    base, = struct.unpack_from("<I", data, optional + 28)
    for index in range(count):
        name, _, rva, length, offset = struct.unpack_from(
            "<8s4I", data, optional + size + 40 * index)
        if name.rstrip(b"\0") == b".rdata":
            if offset + length > len(data):
                raise ValueError("Truncated .rdata")
            return _extract_rows(data[offset:offset + length], base + rva)
    raise ValueError("Missing .rdata")


def _extract_rows(section, address):
    def string(pointer):
        start = pointer - address
        if not 0 <= start < len(section):
            return ""
        end = section.find(b"\0", start, start + 4096)
        if end < 0:
            return ""
        value = section[start:end]
        return value.decode("ascii") if value and all(32 <= c < 127 for c in value) else ""

    presets = {}
    # Name, model pointers, skin-list pointers, then class-specific fields.
    for stride, variants in ((0x30, 1), (0xA8, 4)):
        fields = struct.Struct("<" + "I" * (1 + variants * 2))
        rows = {}
        for offset in range(0, len(section) - stride + 1, 4):
            pointers = fields.unpack_from(section, offset)
            if not all(address <= p < address + len(section) for p in pointers):
                continue
            name = string(pointers[0])
            models = [string(p) for p in pointers[1:1 + variants]]
            skins = [string(p).split(";") for p in pointers[1 + variants:]]
            if (not name or any(c in name for c in "\\/:;")
                    or not all(_resource(model, ".ltb") for model in models)
                    or not all(_resource(skin, ".dtx") for group in skins for skin in group)):
                continue
            styles = []
            for variant in range(variants):
                pointer, = struct.unpack_from("<I", section, offset + fields.size + 4 * variant)
                group = string(pointer).split(";") if pointer else []
                styles.append(group if all(_resource(path, ".ltb") for path in group) else [])
            # The prop record carries a base-size multiplier at +0x18.
            scale = struct.unpack_from("<f", section, offset + 0x18)[0] if variants == 1 else 1.0
            if not math.isfinite(scale) or scale <= 0:
                scale = 1.0
            rows[offset] = (name, models, skins, styles, scale)

        for offset, (name, models, skins, styles, scale) in rows.items():
            if offset - stride not in rows and offset + stride not in rows:
                continue
            # The seasonal table stores winter first and summer in slot one.
            if variants == 4:
                order = (1, 2, 3, 0)
                models = [models[i] for i in order]
                skins = [skins[i] for i in order]
                styles = [styles[i] for i in order]
            entry = {"models": models, "skins": skins, "styles": styles, "scale": scale}
            if presets.setdefault(name, entry) != entry:
                raise ValueError(f"Conflicting model presets for {name}")

    # Service and terminal rows: name, small ID, model, skin list, render styles, size.
    # Stored as "service:<name>" so WorldServiceObject Preset / Terminal Type never
    # collide with prop Type names.
    for offset in range(0, len(section) - 24 + 1, 4):
        name_pointer, ident, model_pointer, skins_pointer, styles_pointer = struct.unpack_from(
            "<5I", section, offset)
        if ident > 0xFFFF:
            continue
        name, model = string(name_pointer), string(model_pointer)
        skins = string(skins_pointer).split(";")
        styles = string(styles_pointer).split(";") if styles_pointer else []
        if (not name or any(c in name for c in "\\/:;") or not _resource(model, ".ltb")
                or not all(_resource(skin, ".dtx") for skin in skins)
                or not all(_resource(style, ".ltb") for style in styles)):
            continue
        # The row's float at +20 is the preset's default size, which the map already
        # stores as the object's own Scale; multiplying again made terminals 6x too big.
        entry = {"models": [model], "skins": [skins], "styles": [styles], "scale": 1.0}
        if presets.setdefault(f"service:{name}", entry) != entry:
            raise ValueError(f"Conflicting service presets for {name}")
    if not presets:
        raise ValueError("No model preset rows found")
    return presets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("copy", type=Path, help="Local copy of Object.lto")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    presets = extract_presets(args.copy.read_bytes())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(presets, indent=2) + "\n", encoding="utf-8")
    print(f"Extracted {len(presets)} model presets")


if __name__ == "__main__":
    main()
