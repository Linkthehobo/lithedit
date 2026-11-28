import asyncio
from pathlib import Path

import pytest

from test_edit_session import ROOM
import edit_config
from edit_lock import SessionLock


def test_server_lists_expected_tools():
    from agent_server import build_server
    tools = asyncio.run(build_server().list_tools())
    expected = """open_map close_map map_status find_objects find_brushes find_surfaces object_details
        brush_details list_placeables find_textures set_texture align_texture replace_texture place_model move rotate duplicate delete add_box rename
        set_property undo redo validate save view finish_job user_focus request_status copy paste set_hidden""".split()
    assert {tool.name for tool in tools} == {f"lithedit_{name}" for name in expected}


@pytest.mark.parametrize("selector", ["user/../x", "C:\\x", "user/a b"])
def test_open_map_refuses_path_selectors(selector):
    from agent_server import build_server
    result = asyncio.run(build_server().call_tool("lithedit_open_map", {"selector": selector}))
    assert result.structured_content["ok"] is False


def test_open_map_refuses_when_editor_lock_held(tmp_path, monkeypatch):
    from agent_server import build_server
    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    target = tmp_path / "dedit_project/Worlds/user/Room.lta"
    target.parent.mkdir(parents=True)
    target.write_bytes(ROOM.read_bytes())
    with SessionLock("Room", "editor"):
        result = asyncio.run(build_server().call_tool("lithedit_open_map", {"selector": "user/Room"}))
    assert "open in the LithEdit editor" in result.structured_content["error"]


def test_no_network_transport_used():
    source = (Path(__file__).resolve().parents[1] / "tools/agent_server.py").read_text(encoding="utf-8")
    assert all(word not in source for word in ("sse", "streamable_http", "socket"))



def test_server_owns_map_until_discard(tmp_path, monkeypatch):
    from agent_server import build_server
    from edit_lock import read_lock
    from test_edit_session import placement_fixture_with_floor

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    target = tmp_path / "dedit_project/Worlds/user/Room.lta"
    target.parent.mkdir(parents=True)
    target.write_bytes(placement_fixture_with_floor())

    async def edit():
        server = build_server()

        async def call(name, **args):
            response = await server.call_tool(f"lithedit_{name}", args)
            return response.structured_content

        assert (await call("open_map", selector="user/Room"))["ok"]
        assert read_lock("Room")["mode"] == "agent"
        assert (await call("move", ids=[3], delta=[16, 0, 0]))["ok"]
        assert not (await call("close_map"))["ok"]
        assert read_lock("Room") is not None
        assert (await call("close_map", discard=True))["ok"]
        assert read_lock("Room") is None

    asyncio.run(edit())

def test_server_descriptions_document_all_parameters():
    import re
    from agent_server import build_server

    for tool in asyncio.run(build_server().list_tools()):
        assert len(tool.description) >= 80, tool.name
        for name in tool.input_schema.get("properties", {}):
            assert re.search(rf"\b{re.escape(name)}\b", tool.description), (tool.name, name)

def test_live_close_disconnects_without_discarding(tmp_path, monkeypatch):
    from agent_link import AgentLink
    from agent_server import build_server
    from edit_lock import read_lock
    from queue import Queue

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)

    async def edit():
        server = build_server()
        async def call(name, **args):
            return (await server.call_tool(f"lithedit_{name}", args)).structured_content

        assert (await call("open_map", selector="user/Room"))["mode"] == "live"
        assert (await call("close_map", discard=True))["ok"]
        assert read_lock("Room")["mode"] == "editor"
        assert lines.empty()

    with AgentLink("Room") as link, SessionLock("Room", "editor", **link.info):
        lines = Queue()
        link.serve(lines)
        asyncio.run(edit())


def test_live_status_reconnects_after_viewer_relaunch(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue
    from agent_link import AgentLink
    from agent_server import build_server

    monkeypatch.setattr(edit_config, "ROOT", tmp_path)
    link = AgentLink("Room")
    lines = Queue()
    server = build_server()

    def call(name, **args):
        return asyncio.run(server.call_tool(f"lithedit_{name}", args)).structured_content

    with SessionLock("Room", "editor", **link.info) as lock, ThreadPoolExecutor() as pool:
        with link:
            link.serve(lines)
            assert call("open_map", selector="user/Room")["mode"] == "live"
            job = pool.submit(call, "save")
            lines.get(timeout=3).complete({"ok": True, "status": "saved"})
            key = job.result(timeout=3)["request_id"]
        with link:
            lock.update_link(link.info)
            link.serve(lines)
            status = call("request_status", request_id=key)
            assert status["status"] == "done"
            assert status["result"]["status"] == "saved"
            assert call("close_map")["ok"]
