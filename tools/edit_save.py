from collections.abc import Callable
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

import edit_config
from editor_validation import Finding, validate_source
from guard import project_path
from lta_edit import LtaDocument
from source_gates import brush_property_problems, object_property_problems
from edit_config import POWERSHELL


@dataclass
class CompileResult:
    ok: bool
    message: str
    rollback: bool = False
    dat: Path | None = None


@dataclass
class _SourceBytes:
    data: bytes

    def read_text(self, *, encoding: str) -> str:
        return self.data.decode(encoding)


def _lock_message(map_name: str) -> str:
    return f"Another compile or handover is running for {map_name}."


_SAVE_STAGE = Path("build/editor-state/staged")


def compile_with_lithedit(map_name: str, *, base_name: str, editor_lock=False,
                         validation_source: Path | None = None,
                         staged_source: Path | None = None) -> CompileResult:
    script = edit_config.ROOT / "tools/lithedit.ps1"
    if validation_source is not None:
        expected = edit_config.ROOT / "build/editor-state/validation" / f"{map_name}.lta"
        if project_path(edit_config.ROOT, validation_source) != expected:
            raise ValueError("Expected a staged validation source")
    if staged_source is not None:
        expected = edit_config.ROOT / _SAVE_STAGE / f"{map_name}.lta"
        if project_path(edit_config.ROOT, staged_source) != expected:
            raise ValueError("Expected a staged save source")
    result = subprocess.run(
        [*POWERSHELL, str(script), "compile", f"user/{map_name}",
         "-Profile", "Preview", "-Base", base_name, "-Quick",
         *(["-EditorLock"] if editor_lock else []),
         *(["-ValidationSource"] if validation_source is not None else []),
         *(["-StagedSource"] if staged_source is not None else [])],
        cwd=edit_config.ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, errors="replace",
    )
    output = (result.stdout or "").splitlines()
    if result.returncode == 0:
        dat = next((Path(line.removeprefix("Checked build: ")) for line in reversed(output)
                    if line.startswith("Checked build: ")), None)
        return CompileResult(True, "", dat=dat)
    message = next((line.removeprefix("Error: ") for line in reversed(output)
                    if line.startswith("Error: ")), "Compile failed")
    return CompileResult(False, message, rollback=(
        message.startswith("World checks FAIL.") or message == _lock_message(map_name)
    ))


@contextmanager
def _build_lock(map_name: str):
    lock = edit_config.ROOT / "build/logs" / map_name / "build.lock"
    project_path(edit_config.ROOT, lock)
    lock.parent.mkdir(parents=True, exist_ok=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    handle = create(str(lock), 0xC0000000, 0, None, 4, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        error = ctypes.get_last_error()
        if error == 32:
            raise PermissionError(_lock_message(map_name))
        raise ctypes.WinError(error)
    try:
        yield
    finally:
        close(handle)


@contextmanager
def _staged_source(target: Path, data: bytes):
    project_path(edit_config.ROOT, target)
    with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as file:
        pending = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
            file.close()
            yield pending
        finally:
            file.close()
            pending.unlink(missing_ok=True)


def _replace_source(target: Path, data: bytes, *, first_copy=False) -> None:
    with _staged_source(target, data) as pending:
        if first_copy:
            os.rename(pending, project_path(edit_config.ROOT, target))
        else:
            os.replace(pending, project_path(edit_config.ROOT, target))


def prune_backups(directory: Path, keep_recent: int = 20) -> list[Path]:
    directory = project_path(edit_config.ROOT, directory)
    root = project_path(edit_config.ROOT, edit_config.ROOT / "build/editor-backups")
    if directory.parent != root:
        raise ValueError("Expected a map backup directory")
    backup_format = "%Y%m%dT%H%M%S.%fZ.lta"
    candidates = []
    for path in directory.iterdir():
        if path.is_symlink() or not path.is_file():
            continue
        try:
            timestamp = datetime.strptime(path.name, backup_format)
        except ValueError:
            continue
        if timestamp.strftime(backup_format) == path.name:
            candidates.append((timestamp, path))

    days = set()
    deleted = []
    for index, (timestamp, path) in enumerate(sorted(candidates, reverse=True)):
        day = timestamp.date()
        if index >= keep_recent and day in days:
            project_path(edit_config.ROOT, path).unlink(missing_ok=True)
            deleted.append(path)
        days.add(day)
    return deleted


def _backup_source(target: Path, data: bytes) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = project_path(edit_config.ROOT, edit_config.ROOT / "build/editor-backups" / target.stem / f"{timestamp}.lta")
    backup.parent.mkdir(parents=True, exist_ok=True)
    _replace_source(backup, data)
    prune_backups(backup.parent)
    return backup


def _editor_selector(selector):
    match = re.fullmatch(r"(user|fomr)[/\\]([A-Za-z0-9_-]+)", selector, re.IGNORECASE)
    if not match:
        raise ValueError("Use editor user/<map> or editor fomr/<map>.")
    source, name = match.groups()
    return source.lower() == "fomr", name


def editor_map_stem(selector):
    from_fomr, name = _editor_selector(selector)
    return f"{name}Edit" if from_fomr else name


def editor_paths(selector, base_name, *, interactive=True):
    from_fomr, name = _editor_selector(selector)
    if base_name is not None and (from_fomr or not re.fullmatch(r"[A-Za-z0-9_-]+", base_name)):
        raise ValueError("Base requires a shipped map name and a user/ map")
    worlds = edit_config.ROOT / "dedit_project/Worlds"
    target = worlds / "user" / f"{name}{'Edit' if from_fomr else ''}.lta"
    project_path(edit_config.ROOT, target)
    if target.with_suffix(".ltc").exists():
        raise ValueError(f"Move the same-name LTC out of Worlds/user before editing {target.name}.")

    # The hands-on map predates the <map>Edit convention.
    candidate = {"andromedatest": "AndromedaCity"}.get(name.lower(), re.sub(r"Edit$", "", name, flags=re.I))
    base = worlds / "fomr" / f"{name if from_fomr else base_name or candidate}.lta"
    project_path(edit_config.ROOT, base)
    if not base.is_file():
        if from_fomr or base_name:
            raise ValueError(f"Converted FoM:R base is missing: {base}")
        base = None

    if from_fomr:
        data = base.read_bytes()
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with _build_lock(target.stem):
                _replace_source(target, data, first_copy=True)
        except FileExistsError:
            if not interactive or not sys.stdin.isatty():
                raise ValueError(f"Editor copy already exists: {target}. Open user/{target.stem} directly.")
            previous = project_path(edit_config.ROOT, target).read_bytes()
            if input(f"Replace existing {target.name} with a fresh copy? [y/N] ").strip().lower() != "y":
                raise ValueError(f"Kept {target}. Open user/{target.stem} directly.")
            with _build_lock(target.stem):
                if project_path(edit_config.ROOT, target).read_bytes() != previous:
                    raise ValueError("map changed on disk since you opened it; reload or save as")
                _backup_source(target, previous)
                _replace_source(target, data)
    elif not target.is_file():
        raise ValueError(f"Editable LTA is missing: {target}")
    return target, base


class SaveEdits:
    def _source_findings(self, candidate, verified, base, doc):
        findings = []
        for label, problems in (
                ("Brush properties", brush_property_problems(base, candidate) if base else []),
                ("Object properties", object_property_problems(_SourceBytes(verified), candidate))):
            findings.extend(Finding("error", label, message) for message in problems)
        if not findings:
            findings.extend(validate_source(doc, edit_config.ROOT / "dedit_project", blocking_only=True))
        return findings

    def save(self, target: Path, base: Path,
             compile: Callable[[Path], CompileResult], *, rollback_on_failure=False) -> list[str]:
        target = Path(os.path.abspath(target))
        user_worlds = edit_config.ROOT / "dedit_project/Worlds/user"
        compiling = False
        try:
            project_path(edit_config.ROOT, target)
            project_path(edit_config.ROOT, base)
            if (target.parent != user_worlds
                    or target.suffix.lower() != ".lta"
                    or not re.fullmatch(r"[a-zA-Z0-9_-]+", target.stem)):
                return ["status Refusing to save outside editable Worlds/user LTA files"]
            with _build_lock(target.stem):
                previous = target.read_bytes() if target.exists() else None
                previous_hash = sha256(previous).digest() if previous is not None else None
                if previous is None or previous_hash != self._disk_hash:
                    return ["status map changed on disk since you opened it; reload or save as"]

                data = self.doc.to_bytes()
                staged = project_path(
                    edit_config.ROOT, edit_config.ROOT / _SAVE_STAGE / f"{target.stem}.lta",
                )
                staged.parent.mkdir(parents=True, exist_ok=True)
                keep_staged = False
                try:
                    _replace_source(staged, data)
                    findings = self._source_findings(staged, self._verified_object_source, base,
                                                     LtaDocument(data))
                    if findings:
                        return [f"status {finding.message}" for finding in findings]

                    compiling = True
                    try:
                        result = compile(staged)
                    except Exception as error:
                        if not rollback_on_failure and not isinstance(error, (OSError, RuntimeError)):
                            raise
                        result = CompileResult(False, str(error) or type(error).__name__)
                    compiling = False
                    if not result.ok and (rollback_on_failure or result.rollback):
                        return [f"status {result.message}"]

                    try:
                        current_hash = sha256(project_path(edit_config.ROOT, target).read_bytes()).digest()
                    except FileNotFoundError:
                        current_hash = None
                    if current_hash != previous_hash:
                        keep_staged = True
                        return [
                            "status map changed on disk during compile; nothing was saved. "
                            f"Staged copy: {staged}"
                        ]

                    _backup_source(target, previous)
                    _replace_source(target, data)
                    self._disk_hash = sha256(data).digest()
                    self._build_outdated = True
                    self._checked_source = data if result.ok else None
                finally:
                    if not keep_staged:
                        project_path(edit_config.ROOT, staged).unlink(missing_ok=True)
        except (OSError, ValueError, IndexError) as error:
            if compiling:
                raise
            return [f"status {error}"]
        if not result.ok:
            print(f"Build failed: {result.message}", file=sys.stderr)
            return ["status saved source, build failed: viewer still shows the previous build"]
        self.pending_dat = result.dat
        if self.pending_dat is not None:
            return []
        self._accept_checked_build()
        return ["status saved", "rebuild"]
