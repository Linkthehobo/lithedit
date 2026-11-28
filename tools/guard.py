import ntpath
import os
from pathlib import Path
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_ISLNK


LIVE_GAME = r"D:\Games\Community of Mankind\FoMR"


def _local_path(path):
    path = os.fspath(path).replace("/", "\\")
    if path.startswith("\\\\?\\") and path[5:7] == ":\\":
        path = path[4:]
    if path.startswith("\\\\"):
        raise PermissionError(f"Refusing UNC or device path: {path}")
    return ntpath.normcase(ntpath.normpath(path))


def guard_path(p: str | os.PathLike) -> None:
    requested = Path(os.path.abspath(_local_path(p)))
    live = _local_path(os.path.abspath(_local_path(os.environ.get("LITHEDIT_FORBIDDEN_ROOT") or LIVE_GAME)))
    real_live = _local_path(os.path.realpath(live, strict=False))

    def reject(path):
        local = _local_path(path)
        if any(local == root or local.startswith(root.rstrip("\\") + "\\")
               for root in (live, real_live)):
            raise PermissionError(f"Refusing a path in the live install: {path}")

    reject(requested)
    for part in (*reversed(requested.parents), requested):
        reject(os.path.realpath(part, strict=False))


def project_path(root: Path, path: Path) -> Path:
    """Check a path below a trusted canonical root before accessing it."""
    path = Path(os.path.abspath(path))
    if not path.is_relative_to(root) or any(":" in part for part in path.relative_to(root).parts):
        raise ValueError(f"Path is outside the project or contains a stream name: {path}")
    # Best effort: path-based opens cannot make this check atomic with a junction swap.
    for part in (*reversed(path.parents), path):
        if not part.is_relative_to(root):
            continue
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        if S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"Refusing a reparse point: {part}")
    guard_path(path)
    return path
