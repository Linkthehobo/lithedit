from collections import deque
from secrets import token_hex
from datetime import datetime, timezone
import json
from math import cos, sin
import os
from pathlib import Path
from shutil import copyfile
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue
from threading import Thread
from time import monotonic
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp

from agent_capture import Capture
from agent_link import AgentLink, Request
from agent_tools import AgentTools
import edit_config
from editor_validation import Finding
from guard import guard_path, project_path
from lta_edit import LtaDocument
from edit_config import POWERSHELL
from edit_document import EditSession
from edit_lock import SessionBusy, SessionLock
from editor_models import ViewportModels
from edit_protocol import PROTOCOL_QUEUE_LIMIT, decimal_line, parse_editor_command, read_editor_lines


def viewer_launch(target, base, hidden):
    def launch(start, reload_root):
        build = [*POWERSHELL, str(edit_config.ROOT / "tools/lithedit.ps1"), "editor",
                 f"user/{target.stem}", "-ArgumentsOnly"]
        if base:
            build += ["-Base", base.stem]
        result = subprocess.run(build, cwd=edit_config.ROOT, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, text=True, errors="replace")
        lines = result.stdout.splitlines()
        if result.returncode or not lines:
            if result.stdout:
                print(result.stdout, file=sys.stderr, end="")
            raise RuntimeError("Could not prepare a checked Preview build.")
        for line in lines[:-1]:
            print(line, file=sys.stderr)
        plan = json.loads(lines[-1])
        args = [plan["Exe"], *plan["Arguments"], "+lithedit_editor", "1"]
        if hidden:
            world = plan["Arguments"][plan["Arguments"].index("+runworld") + 1]
            args = [*POWERSHELL, str(edit_config.ROOT / "tools/run_world.ps1"),
                    "-World", world.split("\\")[-1], "-WorldRoot", plan["Arguments"][1],
                    "-ReloadRoot", str(reload_root), "-EditorPipe"]
        else:
            args[1:1] = ["-rez", str(reload_root)]
        if start:
            args += ["-StartCam" if hidden else "-startcam", str(start)]
        return args, plan["WorkingDirectory"]

    return launch


def _write_pose(path, pose):
    x, y, z, yaw, pitch = pose
    forward = (sin(yaw) * cos(pitch), -sin(pitch) or 0, cos(yaw) * cos(pitch))
    path.write_bytes(("\n".join([
        decimal_line("position", (x, y, z)),
        decimal_line("forward", forward),
        "up 0 1 0",
    ]) + "\n").encode("ascii"))


def _pump_viewer(args, directory, session, reload_worlds, restored_status, log, *, link=None):
    def incoming(stream, queue):
        try:
            for line in read_editor_lines(stream.buffer):
                queue.put(line)
        finally:
            queue.put(None)

    rebuild = False
    reload_number = 0
    reload_failure = ""
    restoring = bool(restored_status)
    if restoring:
        session.bookmark_warning = None
    with log.open("xb") as errors, subprocess.Popen(
            args, cwd=directory, stdin=subprocess.PIPE, stderr=errors,
            env={**os.environ, "LITHEDIT_DUMP_PATH": str(log.with_suffix(".dmp")),
                 "LITHEDIT_CAPTURE_ROOT": str(edit_config.ROOT)},
            stdout=subprocess.PIPE, encoding="utf-8", errors="replace") as viewer:
        def send(lines):
            if lines:
                try:
                    viewer.stdin.write("\n".join(lines) + "\n")
                    viewer.stdin.flush()
                except (BrokenPipeError, OSError):
                    # A window close can race a protocol reply.
                    pass

        if restoring:
            send([decimal_line("step", (session.step,)),
                  f"rotation-snap {session.rotation_snap}", f"scale-snap {session.scale_snap}",
                  *(["restore-face-mode"] if session.selected_face is not None else []),
                  *(session._select_many(session.group) if session.group
                    else session._select(session.selected, session.selected_face, faces=session.selected_faces))])
        dirty = session.dirty
        ui_state = False
        status_error = False
        lines = Queue(maxsize=PROTOCOL_QUEUE_LIMIT)
        Thread(target=incoming, args=(viewer.stdout, lines), daemon=True).start()
        refresh_at = None
        executor = ThreadPoolExecutor(max_workers=1)
        future = None
        queued_validation = None
        validation_subscribed = False
        deferred = deque()
        expired_captures = set()

        def validate(packed):
            nonlocal future, queued_validation
            snapshot = (session.doc.to_bytes(), session._verified_object_source, session.base, packed)
            if future is None:
                future = executor.submit(session._validate_snapshot, *snapshot)
            else:
                queued_validation = snapshot
            send(["validation-running"])

        def dispatch(author, command, payload, line):
            nonlocal dirty, refresh_at, reload_number, reload_failure, rebuild, status_error
            clear_status = status_error and command not in {"list-brushes", "list-objects", "camera", "placement-preview", "placement-model"}
            previous = (session.doc, len(session._undo), len(session._redo))
            author_status = None
            if ui_state and command in {"undo", "redo"}:
                stack = session._undo if command == "undo" else session._redo
                if stack:
                    entry = stack[-1]
                    owner = "agent" if session._author(entry) == "agent" else "you"
                    summary = "edited the map"
                    if entry[0] == "actor-batch" and entry[3]:
                        if all(key.casefold() == "pos" for _, key in entry[3]):
                            count = len(entry[3])
                            summary = f"moved {count} object{'s' if count != 1 else ''}"
                    author_status = f"status {command.title()} ({owner}): {summary}"
            replies = session._handle_as(author, command, payload, line)
            original = list(replies)
            changed = previous != (session.doc, len(session._undo), len(session._redo))
            if changed and validation_subscribed:
                refresh_at = monotonic() + 0.2
            if session.pending_dat is not None:
                if validation_subscribed:
                    validate(session.pending_dat)
                reload_number += 1
                name = f"lithedit_reload_{reload_number}.dat"
                try:
                    guard_path(session.pending_dat)
                    copyfile(session.pending_dat, reload_worlds / name)
                except (OSError, ValueError) as error:
                    session.pending_dat = None
                    reload_failure = str(error)
                    print(f"World reload failed: {reload_failure}", file=sys.stderr)
                    replies.append("rebuild")
                    original.append("status save compiled; viewer reload staging failed")
                else:
                    replies.append(f"reload worlds\\{name}")
            if ui_state:
                if any(reply.startswith(("select ", "outline ")) for reply in replies):
                    replies.extend(session._details())
                    replies.extend(session._preview(include_baked=True))
                if command == "save" and session.pending_dat is None:
                    replies.insert(0, "save-complete")
                if command.startswith("object-") or command in ("paste-at", "paste-ray", "brush-rename", "add-box", "add-box-at", "add-shape", "add-shape-at", "move", "snap-floor", "duplicate", "delete", "translate",
                               "rotate", "scale", "set-centre", "set-texture", "set-texture-at", "texture-align", "replace-texture", "undo", "redo", "undo-to", "redo-to", "save"):
                    updated = session.dirty
                    if updated != dirty:
                        dirty = updated
                        replies.insert(0, f"dirty {int(dirty)}")
            if session.pending_dat is not None or "rebuild" in replies:
                rebuild = True
                session.camera = None
            if ui_state:
                for index, reply in enumerate(replies):
                    if (reply.startswith("status ") and reply != "status saved"
                            and "showing outlines" not in reply):
                        replies[index] = "status-error " + reply[7:]
                has_error = any(reply.startswith("status-error ") for reply in replies)
                if clear_status and not has_error:
                    replies.insert(0, "status-clear")
                status_error = has_error or (status_error and not clear_status)
            if author_status and previous != (session.doc, len(session._undo), len(session._redo)):
                replies.append(author_status)
            if changed and ui_state:
                replies.extend(session.history_lines())
            if ui_state and (command == 'set-hidden' and not any(line.startswith('status ') for line in original)
                             or changed and session.hidden):
                if changed:
                    replies.extend(session._visibility_lines())
                replies.extend(session._visible_world_lines())
                if session.surfaces_on and command == 'set-hidden':
                    replies.extend(session._surface_lines())
            send(replies)
            return original

        def exchange(line, matches):
            send([line])
            deadline = monotonic() + 5
            while monotonic() < deadline:
                try:
                    reply = lines.get(timeout=max(0, deadline - monotonic()))
                except Empty:
                    break
                if reply is None:
                    deferred.append(None)
                    return False
                if isinstance(reply, str):
                    reply = reply.strip()
                    if matches(reply):
                        return reply
                deferred.append(reply)
            return None

        def exchange_capture(line, relative_path):
            success = f"capture-done {relative_path}"
            failure = f"capture-failed {relative_path} "
            reply = exchange(line, lambda reply: reply == success or reply.startswith(failure))
            if reply is False:
                return "capture-failed viewer closed"
            if reply is None:
                expired_captures.add(relative_path)
                return None
            return reply if reply == success else "capture-failed " + reply.removeprefix(failure)

        def viewer_focus():
            key = token_hex(8)
            reply = exchange(f"get-focus {key}", lambda line: line.startswith(f"focus-state {key} "))
            if not reply:
                raise ValueError("Viewer did not return its focus")
            _, payload = parse_editor_command(reply)
            _, *values = payload.split()
            pose = list(map(float, values[:6]))
            objects = sorted({int(value) for value in values[6:]})
            return {"eye": pose[:3], "target": pose[3:]}, objects

        if link is not None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
            state = edit_config.ROOT / "build/editor-state"
            job_log = project_path(edit_config.ROOT, state / f"{link.stem}.agent-{stamp}.jsonl")
            job_log.parent.mkdir(parents=True, exist_ok=True)
            tools = AgentTools(session, job_log, dispatch=lambda *args: dispatch("agent", *args),
                               capture=Capture(exchange_capture), viewer_focus=viewer_focus)
            link.serve(lines)

        try:
            while True:
                if future is not None and future.done():
                    try:
                        session._heavy_findings = future.result()
                    except Exception as error:
                        session._heavy_findings = [Finding("warning", "Validation", str(error))]
                    send(session._validation_lines())
                    if queued_validation is None:
                        future = None
                        send(["validation-finished"])
                    else:
                        future = executor.submit(session._validate_snapshot, *queued_validation)
                        queued_validation = None
                if refresh_at is not None and monotonic() >= refresh_at:
                    send(session._validation_lines())
                    refresh_at = None
                try:
                    line = deferred.popleft() if deferred else lines.get(
                        timeout=0.05 if refresh_at is not None or future is not None else None)
                except Empty:
                    continue
                if line is None:
                    break
                if isinstance(line, Request):
                    if session.pending_dat is not None and line.tool not in {"map_status", "user_focus"}:
                        line.complete({"ok": False, "error": "Viewer reload pending"})
                        continue
                    before = (session.doc, len(session._undo), len(session._redo))
                    try:
                        result = getattr(tools, line.tool)(**line.args)
                    except Exception as exc:
                        result = {"ok": False, "error": str(exc)[:2048]}
                    if result["ok"] and line.tool == "save":
                        status = result.get("status", "save complete")
                        send([f"status Agent: {status}"])
                    elif (before != (session.doc, len(session._undo), len(session._redo))
                          and line.tool not in {"undo", "redo"}):
                        status = "; ".join(result.get("warnings", ())) or "completed"
                        send([f"status Agent: {line.tool} {status}"])
                    line.complete(result)
                    continue
                try:
                    command, payload = parse_editor_command(line)
                except ValueError as error:
                    send([f"status-error {error}"])
                    continue
                if command == "focus-state":
                    continue
                if command in {"capture-done", "capture-failed"}:
                    path = payload.split(" ", 1)[0]
                    if path in expired_captures:
                        expired_captures.remove(path)
                        try:
                            project_path(edit_config.ROOT, edit_config.ROOT / path).unlink(missing_ok=True)
                        except (OSError, ValueError) as exc:
                            print(f"Could not remove late capture: {exc}", file=sys.stderr)
                    continue
                if command in ("brush-list-ready", "texture-list-ready", "object-list-ready"):
                    continue
                if command == "list-textures":
                    send(session.handle(line))
                    continue
                if command == "ui-state":
                    warning = []
                    if not ui_state and not restoring and session.viewport_models.preset_warning:
                        warning = [f"status-error {session.viewport_models.preset_warning}"]
                        status_error = True
                    if not ui_state and session.bookmark_warning:
                        warning.append(session.bookmark_warning)
                        session.bookmark_warning = None
                        status_error = True
                    if not ui_state:
                        if session.hidden:
                            send([*session._visibility_lines(), *session._visible_world_lines()])
                        if session.hidden_warning:
                            warning.append(session.hidden_warning)
                            session.hidden_warning = None
                            status_error = True
                    season = session.viewport_models.season
                    if not ui_state and season != "summer":
                        send([f"viewport-season {season}"])
                    history = (session.history_lines()
                               if not ui_state and (session._undo or session._redo) else [])
                    ui_state = True
                    geometry = session._preview(include_baked=True) if session.selected is not None else []
                    send([f"dirty {int(dirty)}", *session._details(), *geometry,
                          *([restored_status] if restoring else []), *warning, *history])
                    continue
                if session.pending_dat is not None:
                    if command == "surfaces":
                        send(session.handle(line))
                    elif command == "reload-ready":
                        session.pending_dat = None
                        session._mark_baked()
                        session._accept_checked_build()
                        if ui_state and dirty != session.dirty:
                            dirty = session.dirty
                            send([f"dirty {int(dirty)}"])
                        rebuild = False
                        send([*session._preview(include_baked=ui_state), "save-complete", "status saved"])
                        if session.surfaces_on:
                            send(session._surface_lines())
                    elif command == "reload-failed":
                        session.pending_dat = None
                        reload_failure = line.strip().partition(" ")[2]
                        print(f"World reload failed: {reload_failure}", file=sys.stderr)
                    continue
                if command in ("list-validation", "validate"):
                    validation_subscribed = True
                if command == "validate":
                    session._validation_assets.clear()
                    validate(None)
                    continue
                dispatch("user", command, payload, line)
        finally:
            if link is not None:
                link.stop()
            executor.shutdown(wait=True, cancel_futures=True)
            try:
                viewer.stdin.close()
            except OSError:
                pass
        code = viewer.wait()
    return code, rebuild, reload_failure


def _report_viewer_exit(code, log, reason=""):
    if not reason:
        try:
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 8192))
                lines = stream.read().decode("utf-8", errors="replace").splitlines()
            reason = next((line.strip() for line in reversed(lines) if line.strip()), "")
        except OSError:
            pass
    print(f"Viewer exited with code {code}. {reason or 'The viewer emitted no diagnostic.'}",
          file=sys.stderr)
    print(f"Viewer log: {log}", file=sys.stderr)
    dump = log.with_suffix(".dmp")
    if dump.is_file():
        print(f"Viewer dump: {dump}", file=sys.stderr)


def run_session(target, base, launch, snapshot_resources, *, link=None, lock=None):
    if link is not None:
        return _run_session(target, base, launch, snapshot_resources, link, lock)
    try:
        link = AgentLink(target.stem)
        with SessionLock(target.stem, "editor", **link.info) as lock:
            return _run_session(target, base, launch, snapshot_resources, link, lock)
    except SessionBusy as busy:
        owner = busy.info
        print(f"Error: {target.stem} is open in another LithEdit session "
              f"(pid {owner['pid']}, mode {owner['mode']})")
        return 1


def _run_session(target, base, launch, snapshot_resources, link, lock):
    session = EditSession(LtaDocument.load(target, texture_root=edit_config.ROOT / "build/editor-textures"), target=target, base=base)
    models = ViewportModels(snapshot_resources)
    session.viewport_models = models
    for actor in session.doc.objects():
        models.resolve(actor)
    log_root = edit_config.ROOT / "build/logs"
    guard_path(log_root)
    if log_root.resolve() != log_root:
        raise ValueError(f"Refusing a redirected viewer log directory: {log_root}")
    log_root.mkdir(parents=True, exist_ok=True)
    log_directory = Path(mkdtemp(prefix=f"editor-{target.stem}-", dir=log_root))
    with TemporaryDirectory(prefix="lithedit-editor-", dir=log_root) as temporary:
        pose_path = Path(temporary) / "start.camera.txt"
        start = None
        restored_status = ""
        attempt = 0
        while True:
            attempt += 1
            reload_root = Path(temporary) / str(attempt)
            reload_worlds = reload_root / "Worlds"
            reload_worlds.mkdir(parents=True)
            args, directory = launch(start, reload_root)
            log = log_directory / f"viewer-{attempt}.log"
            try:
                with link:
                    lock.update_link(link.info)
                    code, rebuild, failure = _pump_viewer(
                        args, directory, session, reload_worlds, restored_status, log, link=link)
            except OSError as error:
                _report_viewer_exit(1, log, str(error))
                return 1
            if code:
                reason = failure
                if code == 3:
                    reason = ("Reopening the saved world." if rebuild and session.camera is not None
                              else "Viewer requested a rebuild without a saved camera pose.")
                _report_viewer_exit(code, log, reason)
            if code != 3:
                if session.dirty:
                    print("Warning: viewer closed with unsaved edits.", file=sys.stderr)
                return code
            if not rebuild or session.camera is None:
                return 1
            _write_pose(pose_path, session.camera)
            start = pose_path
            restored_status = (f"status saved; viewer relaunched after reload failed: {failure}"
                               if failure else "status saved")
            session = EditSession.restore(LtaDocument.load(target, texture_root=edit_config.ROOT / "build/editor-textures"), session.snapshot(),
                                          target=target, base=base)
            session.viewport_models = models
