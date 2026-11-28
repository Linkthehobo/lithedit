"""Exclusive, per-map ownership for editing sessions."""
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
import msvcrt
import os
import re
from contextlib import contextmanager
from typing import Literal

import edit_config
from edit_save import _replace_source
from guard import project_path


class SessionBusy(RuntimeError):
    def __init__(self, info: dict):
        super().__init__("Map is open in another LithEdit session")
        self.info = info


def _path(map_stem):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", map_stem):
        raise ValueError("Expected a plain map stem")
    return project_path(edit_config.ROOT, edit_config.ROOT / "build/editor-state" /
                        f"{map_stem}.session.lock")


def read_lock(map_stem) -> dict | None:
    try:
        owner = json.loads(_path(map_stem).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if (isinstance(owner, dict) and type(owner.get("pid")) is int
            and 0 < owner["pid"] <= 0xffffffff and owner.get("mode") in ("editor", "agent")):
        return owner
    return None


def _alive(pid, expected_creation=None):
    return _process_identity(pid, expected_creation)[0]


def _process_identity(pid, expected_creation=None):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *(ctypes.POINTER(wintypes.FILETIME),) * 4)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ctypes.get_last_error() != 87, None  # No such process on invalid parameter.
    try:
        code = wintypes.DWORD()
        if kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259:
            return False, None
        created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in (created, exited, system, user))):
            return True, None  # Failed inspection cannot establish that a live owner is stale.
        if exited.dwHighDateTime or exited.dwLowDateTime:
            return False, None
        timestamp = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return expected_creation is None or expected_creation == timestamp, timestamp
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def _serialize(path):
    # Keep a stable file for the byte-range lock across stale owner replacement.
    guard = project_path(edit_config.ROOT, path.with_suffix(".guard"))
    with guard.open("a+b") as file:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


class SessionLock:
    def __init__(self, map_stem: str, mode: Literal["editor", "agent"], *,
                 pipe: str | None = None, authkey: str | None = None):
        self.path = _path(map_stem)
        self._stem = map_stem
        _, created = _process_identity(os.getpid())
        self.info = {"pid": os.getpid(), "created": created, "mode": mode, "pipe": pipe,
                     "started": datetime.now(timezone.utc).isoformat()}
        if authkey is not None:
            self.info["authkey"] = authkey

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _serialize(self.path):
            owner = read_lock(self._stem)
            if owner is not None:
                if _alive(owner["pid"], owner.get("created")):
                    raise SessionBusy(owner)
            self.path.unlink(missing_ok=True)
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump(self.info, file)
            except BaseException:
                self.path.unlink(missing_ok=True)
                raise
        return self

    def update_link(self, info):
        if all(self.info.get(key) == value for key, value in info.items()):
            return
        with _serialize(self.path):
            if read_lock(self._stem) != self.info:
                raise OSError("Editor session lock changed before viewer relaunch")
            updated = dict(self.info, **info)
            _replace_source(self.path, json.dumps(updated).encode("utf-8"))
            self.info = updated

    def __exit__(self, *exc):
        with _serialize(self.path):
            owner = read_lock(self._stem)
            if owner == self.info:
                self.path.unlink(missing_ok=True)
