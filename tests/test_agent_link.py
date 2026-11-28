from concurrent.futures import ThreadPoolExecutor
from multiprocessing import AuthenticationError
from queue import Queue

import pytest

import test_edit_session  # Initializes the tools import path.


def test_pipe_round_trip_rejects_wrong_key_unknown_tool_and_oversize():
    from agent_link import MAX_MESSAGE, AgentLink, LiveClient, Request

    lines = Queue()
    with AgentLink("Fixture") as link, ThreadPoolExecutor() as pool:
        link.serve(lines)
        with pytest.raises(AuthenticationError):
            LiveClient(dict(link.info, authkey="00" * 32), "Fixture")
        client = LiveClient(link.info, "Fixture")
        try:
            client._conn.send_bytes(b"{malformed")
            assert b'"ok": false' in client._conn.recv_bytes()
            assert not client.call("handle", {})["ok"]
            oversized = client.call("finish_job", {"summary": "x" * MAX_MESSAGE})
            assert oversized == {"ok": False, "error": "Request exceeds the 1 MiB limit"}
        finally:
            client.close()

        client = LiveClient(link.info, "Fixture")
        job = pool.submit(client.call, "map_status", {})
        request = lines.get(timeout=3)
        assert isinstance(request, Request)
        assert (request.tool, request.args) == ("map_status", {})
        request.complete({"ok": True, "mode": "live"})
        assert job.result(timeout=3) == {"ok": True, "mode": "live", "request_id": request.request_id}
    closed = client.call("map_status", {})
    assert len(closed.pop("request_id")) == 32
    assert closed == {"ok": False, "error": "editor closed; reopen the map"}

def test_stop_cancels_blocked_pipe_write_and_relaunch_changes_address():
    from agent_link import AgentLink, LiveClient

    lines = Queue()
    link = AgentLink("Fixture")
    with link:
        link.serve(lines)
        original = link.info["pipe"]
        client = LiveClient(link.info, "Fixture")
        try:
            client._conn.send_bytes(b'{"tool":"map_status","args":{}}')
            lines.get(timeout=3).complete({"ok": True, "large": "x" * 900_000})
            assert client._conn.poll(2)
            link.stop()
            assert not link._thread.is_alive()
            assert link._connection.closed
        finally:
            client.close()
    with link:
        assert link.info["pipe"] != original


def test_timeout_and_late_save_result():
    from agent_link import AgentLink, LiveClient

    lines = Queue()
    with AgentLink("Fixture", timeout=0.05) as link:
        link.serve(lines)
        client = LiveClient(link.info, "Fixture", timeout=1)
        try:
            result = client.call("save", {})
            request = lines.get_nowait()
            key = result["request_id"]
            assert result == {"ok": False, "error": "editor did not answer", "request_id": key}
            assert client.call("request_status", {"request_id": key})["status"] == "running"
            request.complete({"ok": True, "status": "saved"})
            status = client.call("request_status", {"request_id": key})
            assert status["status"] == "done"
            assert status["result"] == {"ok": True, "status": "saved", "request_id": key}
            assert client.call("request_status", {"request_id": "0" * 32})["status"] == "unknown"
        finally:
            client.close()


def test_client_timeout_and_reconnect():
    from agent_link import AgentLink, LiveClient

    lines = Queue()
    with AgentLink("Fixture", timeout=0.2) as link:
        link.serve(lines)
        client = LiveClient(link.info, "Fixture", timeout=0.03)
        try:
            result = client.call("save", {})
            assert result["error"] == "editor did not answer"
            assert client._conn is None
            lines.get(timeout=1).complete({"ok": True, "status": "saved"})
            client.timeout = 2
            status = client.call("request_status", {"request_id": result["request_id"]})
            assert status["result"]["status"] == "saved"
        finally:
            client.close()


def test_request_status_keeps_last_twenty_results_and_survives_pipe_rotation():
    from agent_link import AgentLink, LiveClient

    lines = Queue()
    link = AgentLink("Fixture")
    with link, ThreadPoolExecutor() as pool:
        link.serve(lines)
        client = LiveClient(link.info, "Fixture")
        ids = []
        try:
            for index in range(21):
                job = pool.submit(client.call, "map_status", {})
                req = lines.get(timeout=2)
                req.complete({"ok": True, "index": index})
                ids.append(job.result(timeout=2)["request_id"])
        finally:
            client.close()

    with link:
        link.serve(lines)
        client = LiveClient(link.info, "Fixture")
        try:
            assert client.call("request_status", {"request_id": ids[0]})["status"] == "unknown"
            for _ in range(22):
                assert client.call("request_status", {"request_id": ids[1]})["result"]["index"] == 1
            assert client.call("request_status", {"request_id": ids[-1]})["result"]["index"] == 20
            assert not client.call("request_status", {"request_id": []})["ok"]
            assert lines.empty()
        finally:
            client.close()


def test_live_pipe_rejects_malformed_or_reused_request_ids():
    import json
    from agent_link import AgentLink, LiveClient

    lines = Queue()
    with AgentLink("Fixture") as link, ThreadPoolExecutor() as pool:
        link.serve(lines)
        client = LiveClient(link.info, "Fixture")
        try:
            job = pool.submit(client.call, "save", {})
            request = lines.get(timeout=2)
            request.complete({"ok": True})
            assert job.result(timeout=2)["ok"]
            for bad_id, expected in [
                (None, "Invalid request id"),
                ("xyz", "Invalid request id"),
                (request.request_id, "Duplicate request id"),
            ]:
                client._conn.send_bytes(json.dumps({"tool": "save", "args": {},
                                                    "request_id": bad_id}).encode())
                assert client._conn.poll(2)
                assert json.loads(client._conn.recv_bytes())["error"] == expected
            assert lines.empty()
        finally:
            client.close()
