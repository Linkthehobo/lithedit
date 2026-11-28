"""Handle the viewer's line-based editing commands."""
import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
# python -I omits the script's own folder from sys.path; the launcher runs us that way.
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "checks")]

from agent_link import AgentLink
from lta_edit import LtaDocument
from edit_brushes import cross, dot, subtract
from edit_config import POWERSHELL
from edit_document import EditSession
from edit_protocol import PROTOCOL_LINE_LIMIT, parse_editor_command, read_editor_lines
from edit_lock import SessionBusy, SessionLock
from edit_save import CompileResult, editor_map_stem, editor_paths
from viewer_pump import run_session, viewer_launch


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map")
    parser.add_argument("--base")
    parser.add_argument("--snapshot-resources", type=Path, required=True)
    parser.add_argument("--hidden", action="store_true")
    args = parser.parse_args(argv)
    if args.base and (not re.fullmatch(r"[A-Za-z0-9_-]+", args.base)
                      or not re.match(r"user[/\\]", args.map, re.IGNORECASE)):
        parser.error("--base requires a shipped map name and a user/ map")
    try:
        stem = editor_map_stem(args.map)
        link = AgentLink(stem)
        with SessionLock(stem, "editor", **link.info) as lock:
            target, base = editor_paths(args.map, args.base)
            return run_session(target, base, viewer_launch(target, base, args.hidden),
                               args.snapshot_resources, link=link, lock=lock)
    except SessionBusy as busy:
        owner = busy.info
        print(f"Error: {stem} is open in another LithEdit session "
              f"(pid {owner['pid']}, mode {owner['mode']})")
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
