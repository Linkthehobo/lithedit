from decimal import Decimal
from editor_models import SEASONS
import re




PROTOCOL_LINE_LIMIT = 1024 * 1024
PROTOCOL_QUEUE_LIMIT = 128
_OVERSIZED_LINE = object()
_ID = re.compile(r"[0-9]{1,10}")
CAPTURE_PATH = re.compile(
    r"build/agent-views/(?!(?i:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.)[A-Za-z0-9_-]{1,120}\.bmp")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_NO_ARGUMENTS = set("""list-validation list-brushes list-textures list-objects list-placement
    clear-face select-clear delete snap-floor preview details focus undo redo save bye
    ui-state validate reload-ready""".split())
_ID_COMMANDS = set("""select-brush focus-brush toggle-brush object-details focus-finding
    object-delete object-duplicate object-snap-floor brush-list-ready texture-list-ready
    object-list-ready placement-model undo-to redo-to""".split())
_NUMERIC_COMMANDS = {
    "paste-ray": (6, 1e7), "paste-at": (3, 1e7),
    "camera": (5, 1e9), "ray": (6, 1e7), "face-ray": (6, 1e7), "toggle-ray": (6, 1e7),
    "toggle-face-ray": (6, 1e7), "context-ray": (6, 1e7), "focus-position": (3, 1e7), "translate": (3, 1e9), "set-centre": (3, 1e9),
}
MAX_SELECTED_FACES = 4096
TEXTURE_ALIGN_VALUES = {"shift_u", "shift_v", "rotate", "scale"}
TEXTURE_ALIGN_ACTIONS = TEXTURE_ALIGN_VALUES | {"flip_u", "flip_v", "fit", "reset"}
_AXES = {"X", "Y", "Z", "uniform"}


def parse_editor_command(line):
    if line is _OVERSIZED_LINE or len(line) >= PROTOCOL_LINE_LIMIT:
        raise ValueError("editor protocol line is too long")
    line = line.strip()
    command, payload = (line.split(maxsplit=1) + [""])[:2] if line.strip() else ("", "")
    fields = payload.split()

    def valid_id(value):
        return _ID.fullmatch(value) and int(value) <= 0xffffffff

    def numbers(values, count, limit):
        return len(values) == count and all(
            len(value) <= 32 and _NUMBER.fullmatch(value) and abs(float(value)) <= limit
            for value in values)

    valid = True
    if command == "clipboard-copy":
        valid = len(fields) == 2 and all(value == "-" or (
            len(value.split(",")) <= 2048 and all(map(valid_id, value.split(",")))) for value in fields)
    elif command == "set-hidden":
        valid = bool(fields) and fields[0] in {"hide", "show", "isolate", "clear"} and (
            len(fields) == 1 if fields[0] == "clear" else 1 < len(fields) <= 100001
            and all(map(valid_id, fields[1:])))
    elif command in _NO_ARGUMENTS:
        valid = not fields
    elif command == "capture":
        valid = (bool(fields) and CAPTURE_PATH.fullmatch(fields[0])
                 and (len(fields) == 1 or numbers(fields[1:], 6, 1e7)))
    elif command == "capture-done":
        valid = len(fields) == 1 and CAPTURE_PATH.fullmatch(fields[0])
    elif command == "capture-failed":
        valid = 0 < len(payload) <= 2048
    elif command in _ID_COMMANDS:
        valid = len(fields) == 1 and valid_id(fields[0])
    elif command in {"bookmark-set", "bookmark-jump"}:
        valid = bool(fields) and re.fullmatch(r"[0-9]", fields[0]) and (
            numbers(fields[1:], 5, 1e9) if command == "bookmark-set" else len(fields) == 1)
    elif command == "surfaces":
        valid = payload in {"on", "off"}
    elif command in {"texture-align", "set-texture-at"}:
        selector = fields[0] if fields else ""
        brush, _, face = selector.partition("/")
        selections = selector.split(",")
        explicit = valid_id(brush) and (face == "*" or valid_id(face))
        if not explicit and len(selections) <= MAX_SELECTED_FACES:
            explicit = all(valid_id(b) and valid_id(f)
                           for b, _, f in (pair.partition("/") for pair in selections))
        if command == "set-texture-at":
            valid = explicit and len(payload.split(maxsplit=1)) == 2
        else:
            action = fields[1] if len(fields) > 1 else ""
            valid = (explicit or selector in {"brush", "face"}) and action in TEXTURE_ALIGN_ACTIONS
            if action in TEXTURE_ALIGN_VALUES:
                valid = valid and numbers(fields[2:], 1, 1e9)
                if valid and action == "scale":
                    valid = 1e-9 <= float(fields[2])
            else:
                valid = valid and len(fields) == 2
    elif command in {"replace-texture", "count-replace-texture"}:
        valid = len(fields) >= 2 and fields[0] in {"selection", "map"}
    elif command == "viewport-season":
        valid = len(fields) == 1 and fields[0] in SEASONS
    elif command == "select-same-class":
        valid = len(fields) == 2 and fields[0] in {"brush", "object"} and valid_id(fields[1])
    elif command == "brush-rename":
        brush, _, name = payload.partition(" ")
        valid = valid_id(brush) and 0 < len(name) <= 2048
    elif command in _NUMERIC_COMMANDS:
        valid = numbers(fields, *_NUMERIC_COMMANDS[command])
    elif command in {"object-place", "placement-preview", "object-move", "object-rotate"}:
        count = 6 if command in {"object-place", "placement-preview"} else 3
        valid = len(fields) == count + 1 and valid_id(fields[0]) and numbers(fields[1:], count, 1e7)
    elif command in {"rotate", "scale"}:
        valid = len(fields) == 2 and fields[0] in _AXES and numbers(fields[1:], 1, 1e9)
    elif command == "duplicate":
        valid = not fields or numbers(fields, 3, 1e9)
    elif command == "focus-state":
        valid = (len(fields) >= 7 and re.fullmatch(r"[0-9a-f]{16}", fields[0])
                 and numbers(fields[1:7], 6, 1e9) and all(map(valid_id, fields[7:])))
    elif command == "object-pick":
        valid = (len(fields) == 4 and valid_id(fields[0]) and numbers(fields[1:], 3, 1e9))
    elif command == "select-group":
        valid = all(map(valid_id, fields))
    elif command == "object-place-at":
        valid = (len(fields) == 8 and valid_id(fields[0])
                 and numbers(fields[1:7], 6, 1e7) and fields[7] in {"exact", "surface-snap"})
    elif command in {"add-shape", "add-shape-at"}:
        count = 6 if command.endswith("-at") else 9
        args = payload.split(maxsplit=count + 3)
        valid = (len(args) >= count + 3 and numbers(args[3:3 + count], count, 1e7))
    elif command == "add-box-at":
        args = payload.split(maxsplit=6)
        valid = len(args) == 7 and numbers(args[:6], 6, 1e7)
    elif command == "object-selection-edit":
        if len(fields) < 2 or not all(map(valid_id, fields[0].split(","))):
            valid = False
        else:
            _, action, *args = fields
            if action in {"rotate", "scale"}:
                valid = bool(args) and args[0] in _AXES and numbers(args[1:], 1 if action == "rotate" else 2, 1e9)
            elif action in {"translate", "duplicate"}:
                delta = args[:-1] if args and args[-1] == "surface-snap" else args
                valid = numbers(delta, 3, 1e9) or (action == "duplicate" and not args)
            else:
                valid = action in {"delete", "snap-floor"} and not args
    elif command == "add-box":
        args = payload.split(maxsplit=9)
        valid = numbers(args[:9], 9, 1e7)
    elif command == "object-set":
        actor, _, value = payload.partition(" ")
        valid = valid_id(actor) and bool(value)
    if not valid:
        message = {"translate": "invalid translation", "set-centre": "invalid brush centre"}
        raise ValueError(message.get(command, f"malformed editor command: {command}"))
    return command, payload


def read_editor_lines(stream):
    while line := stream.readline(PROTOCOL_LINE_LIMIT):
        if len(line) == PROTOCOL_LINE_LIMIT:
            while line and not line.endswith(b"\n"):
                line = stream.readline(PROTOCOL_LINE_LIMIT)
            yield _OVERSIZED_LINE
        else:
            try:
                yield line.decode("utf-8")
            except UnicodeDecodeError:
                yield "invalid-editor-encoding"


def object_token(value):
    return value.encode("utf-8").hex() or "-"


def decimal_line(command, values):
    return " ".join([command, *(format(Decimal(str(value)), "f").removesuffix(".0")
                                for value in values)])
