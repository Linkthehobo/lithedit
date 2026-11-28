"""Local authenticated transport for typed LithEdit tools."""
import _winapi
import ctypes
from ctypes import wintypes
from multiprocessing import AuthenticationError
from dataclasses import dataclass, field
import json
from math import ceil
from multiprocessing.connection import PipeConnection, answer_challenge, deliver_challenge
from queue import Empty, Full, Queue
import re
from secrets import token_hex
from threading import Event, Lock, Thread
from time import monotonic
from typing import Callable

import pywintypes
import win32api
import win32con
import win32pipe
import win32security

from agent_tools import TOOL_NAMES

REQUEST_TIMEOUT = 180
MAX_MESSAGE = 1024 * 1024
CLOSED = "editor closed; reopen the map"
TOO_LARGE = "Request exceeds the 1 MiB limit"
PIPE_REJECT_REMOTE_CLIENTS = 0x8
_disconnect = ctypes.WinDLL("kernel32").DisconnectNamedPipe
_disconnect.argtypes = (wintypes.HANDLE,)
_disconnect.restype = wintypes.BOOL


def error(message):
    return {"ok": False, "error": message}


def timeout_error(request_id):
    return {**error("editor did not answer"), "request_id": request_id}


@dataclass
class Request:
    tool: str
    args: dict
    request_id: str
    finish: Callable
    result: Queue = field(default_factory=Queue)

    def complete(self, result):
        result = {**result, "request_id": self.request_id}
        self.finish(self.request_id, result)
        self.result.put(result)


class _Oversize(ValueError):
    pass


class _ServerPipe(PipeConnection):
    def _send_bytes(self, buffer):
        operation, _ = _winapi.WriteFile(self.fileno(), buffer, overlapped=True)
        deadline = monotonic() + 2
        try:
            while not self.stopped.is_set() and monotonic() < deadline:
                if _winapi.WaitForSingleObject(operation.event, 50) == _winapi.WAIT_OBJECT_0:
                    written, status = operation.GetOverlappedResult(False)
                    if status or written != len(buffer):
                        raise OSError(f"Editor pipe write failed: {status}")
                    return
            raise TimeoutError("Editor pipe write cancelled or timed out")
        finally:
            # Overlapped.cancel() uses CancelIoEx. Drain completion before releasing the buffer.
            operation.cancel()
            operation.GetOverlappedResult(True)

    def _get_more_data(self, operation, maxsize):
        # The base implementation disables reads on the persistent server handle.
        unread = _winapi.PeekNamedPipe(self.fileno())[1]
        if maxsize is not None and len(operation.getbuffer()) + unread > maxsize:
            raise _Oversize(TOO_LARGE)
        return super()._get_more_data(operation, maxsize)

    def recv_bytes(self, maxlength=None):
        # Authentication uses recv_bytes. A silent peer cannot keep ownership of the listener.
        if not self.poll(1):
            raise TimeoutError("Editor pipe authentication timed out")
        return super().recv_bytes(maxlength)


def _user_pipe(address):
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    finally:
        token.Close()
    acl = win32security.ACL()
    acl.AddAccessAllowedAce(win32security.ACL_REVISION, win32con.GENERIC_ALL, sid)
    security = pywintypes.SECURITY_ATTRIBUTES()
    security.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl(True, acl, False)
    handle = win32pipe.CreateNamedPipe(
        address, _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED
        | _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE,
        _winapi.PIPE_TYPE_MESSAGE | _winapi.PIPE_READMODE_MESSAGE
        | _winapi.PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS, 1, 65536, 65536, 1000, security)
    return _ServerPipe(handle.Detach())


class AgentLink:
    def __init__(self, stem, *, timeout=REQUEST_TIMEOUT):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", stem):
            raise ValueError("Expected a plain map stem")
        self.stem = stem
        self.timeout = timeout
        self._running = set()
        self._completed = {}
        self._results_lock = Lock()
        self.info = {"pipe": rf"\\.\pipe\lithedit-{stem}-{token_hex(8)}", "authkey": token_hex(32)}
        self._connection = None
        self._thread = None

    def __enter__(self):
        if self._connection is not None:
            self.info = {"pipe": rf"\\.\pipe\lithedit-{self.stem}-{token_hex(8)}",
                         "authkey": token_hex(32)}
        self._stopped = Event()
        self._thread = None
        self._connection = _user_pipe(self.info["pipe"])
        self._connection.stopped = self._stopped
        return self

    def __exit__(self, *exc):
        self.stop()

    def stop(self):
        self._stopped.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._thread is None or not self._thread.is_alive():
            self._connection.close()

    def serve(self, lines):
        key = bytes.fromhex(self.info["authkey"])
        self._thread = Thread(target=self._run,
                              args=(lines, self._connection, self._stopped, key), daemon=True)
        self._thread.start()

    def _run(self, lines, conn, stopped, key):
        handle = conn.fileno()
        try:
            while not stopped.is_set():
                try:
                    operation = _winapi.ConnectNamedPipe(handle, overlapped=True)
                    while not stopped.is_set():
                        if _winapi.WaitForSingleObject(operation.event, 100) == 0:
                            break
                    else:
                        operation.cancel()
                    _, status = operation.GetOverlappedResult(True)
                    if status or stopped.is_set():
                        continue
                    deliver_challenge(conn, key)
                    answer_challenge(conn, key)
                    self._requests(conn, lines, stopped)
                except (AuthenticationError, EOFError, OSError, ValueError):
                    pass
                finally:
                    _disconnect(handle)
        finally:
            conn.close()

    def _finish(self, request_id, result):
        with self._results_lock:
            self._running.discard(request_id)
            self._completed[request_id] = result
            if len(self._completed) > 20:
                del self._completed[next(iter(self._completed))]

    def _status(self, request_id):
        with self._results_lock:
            if request_id in self._completed:
                return {"ok": True, "status": "done", "result": self._completed[request_id]}
            return {"ok": True, "status": "running" if request_id in self._running else "unknown"}

    def _requests(self, conn, lines, stopped):
        while not stopped.is_set():
            if not conn.poll(0.1):
                continue
            request_id = None
            try:
                raw = conn._recv_bytes(MAX_MESSAGE)
                payload = json.loads(raw.getvalue())
                if not isinstance(payload, dict) or set(payload) not in (
                        {"tool", "args"}, {"tool", "args", "request_id"}):
                    raise ValueError("Expected a tool and args")
                tool, args = payload["tool"], payload["args"]
                if not isinstance(tool, str) or tool not in TOOL_NAMES:
                    raise ValueError("Unknown agent tool")
                if not isinstance(args, dict):
                    raise ValueError("Expected a JSON object for args")
                supplied_id = payload.get("request_id")
                if "request_id" in payload and (not isinstance(supplied_id, str)
                                              or not re.fullmatch(r"[0-9a-f]{32}", supplied_id)):
                    raise ValueError("Invalid request id")
                request_id = supplied_id or token_hex(16)
                if tool == "request_status":
                    key = args.get("request_id")
                    if set(args) != {"request_id"} or not isinstance(key, str):
                        raise ValueError("Expected a request id")
                    result = self._status(key)
                    # Status polling must not evict completed edit results.
                    conn.send_bytes(json.dumps({**result, "request_id": request_id}, allow_nan=False).encode())
                    continue
                with self._results_lock:
                    if request_id in self._running or request_id in self._completed:
                        raise ValueError("Duplicate request id")
                    self._running.add(request_id)
                request = Request(tool, args, request_id, self._finish)
                try:
                    lines.put_nowait(request)
                except Full:
                    request.complete(error("Editor queue is full"))
                deadline = monotonic() + self.timeout
                while not stopped.is_set():
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        result = timeout_error(request_id)
                        break
                    try:
                        result = request.result.get(timeout=min(0.1, remaining))
                        break
                    except Empty:
                        pass
                else:
                    return
            except _Oversize:
                # Finish the Windows message in bounded chunks so a synchronous
                # writer can complete its write and read the error.
                while not stopped.is_set():
                    operation, _ = _winapi.ReadFile(conn.fileno(), 65536, overlapped=True)
                    _, status = operation.GetOverlappedResult(True)
                    if status == 0:
                        break
                    if status != _winapi.ERROR_MORE_DATA:
                        raise OSError(f"Could not discard pipe message: {status}")
                result = error(TOO_LARGE)
            except (ValueError, RecursionError, Full) as exc:
                result = error(str(exc) or "Editor queue is full")
            if request_id is not None:
                result = {**result, "request_id": request_id}
            conn.send_bytes(json.dumps(result, allow_nan=False).encode())


class _ClientPipe(PipeConnection):
    deadline = None

    def _send_bytes(self, buffer):
        if self.deadline is None:
            return super()._send_bytes(buffer)
        operation, _ = _winapi.WriteFile(self.fileno(), buffer, overlapped=True)
        try:
            remaining = max(0, self.deadline - monotonic())
            if _winapi.WaitForSingleObject(operation.event, ceil(remaining * 1000)) != 0:
                raise TimeoutError
            written, status = operation.GetOverlappedResult(False)
            if status or written != len(buffer):
                raise OSError("Editor pipe write failed")
        finally:
            operation.cancel()
            operation.GetOverlappedResult(True)

    def recv_bytes(self, maxlength=None):
        if self.deadline is not None and not self.poll(max(0, self.deadline - monotonic())):
            raise TimeoutError
        return super().recv_bytes(maxlength)


class LiveClient:
    def __init__(self, info, stem, *, timeout=REQUEST_TIMEOUT):
        pipe = info["pipe"]
        prefix = re.escape(r"\\.\pipe\lithedit-" + stem + "-")
        if not isinstance(pipe, str) or not re.fullmatch(prefix + r"[0-9a-f]{16}", pipe, re.IGNORECASE):
            raise ValueError("Invalid local editor pipe")
        encoded_key = info["authkey"]
        if not isinstance(encoded_key, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", encoded_key):
            raise ValueError("Invalid editor authentication key")
        self.stem = stem
        self.owner = (info.get("pid"), info.get("created"))
        self.pipe = pipe
        self.key = bytes.fromhex(encoded_key)
        self.timeout = timeout
        self._conn = None
        self._connect(monotonic() + min(5, self.timeout))

    def _connect(self, deadline):
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            try:
                _winapi.WaitNamedPipe(self.pipe, ceil(min(0.1, remaining) * 1000))
                handle = _winapi.CreateFile(
                    self.pipe, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0,
                    _winapi.NULL, _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED, _winapi.NULL)
                break
            except OSError as exc:
                if exc.winerror not in (_winapi.ERROR_SEM_TIMEOUT, _winapi.ERROR_PIPE_BUSY):
                    raise
        self._conn = _ClientPipe(handle)
        self._conn.deadline = deadline
        try:
            _winapi.SetNamedPipeHandleState(handle, _winapi.PIPE_READMODE_MESSAGE, None, None)
            answer_challenge(self._conn, self.key)
            deliver_challenge(self._conn, self.key)
        except TimeoutError:
            self.close()
            raise
        except (AuthenticationError, EOFError, OSError) as exc:
            self.close()
            raise AuthenticationError("Editor pipe authentication failed") from exc
        self._conn.deadline = None

    def close(self):
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def call(self, tool, args):
        request_id = token_hex(16)
        deadline = monotonic() + self.timeout
        try:
            if self._conn is None:
                self._connect(deadline)
            self._conn.deadline = deadline
            self._conn.send_bytes(json.dumps({"tool": tool, "args": args, "request_id": request_id}).encode())
            return json.loads(self._conn.recv_bytes(MAX_MESSAGE))
        except TimeoutError:
            self.close()
            return timeout_error(request_id)
        except (AuthenticationError, EOFError, OSError, ValueError):
            self.close()
            return {**error(CLOSED), "request_id": request_id}
        finally:
            if self._conn is not None:
                self._conn.deadline = None
