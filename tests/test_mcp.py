"""Exercise stdio, Streamable HTTP and SSE with the official MCP client."""

import base64
from pathlib import Path
import socket
import sys
from threading import Thread
from time import monotonic, sleep

import anyio
import httpx
import pytest
import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import ImageContent

from bridge.app import create_app
from bridge.targets import TargetService

TOOLS = {
    "list_targets", "switch_target", "capture_frame", "tap_absolute", "move_relative",
    "type_text", "press_key", "start_pairing", "clear_pairings", "select_slot",
}


@pytest.fixture
def server_url():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        server = uvicorn.Server(uvicorn.Config(
            create_app(TargetService()), log_level="error", timeout_graceful_shutdown=1,
        ))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 5
            while not server.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.01)
            assert server.started
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive()


async def check_tools(session):
    initial = await session.initialize()
    assert initial.serverInfo.name == "Pebble"
    tools = (await session.list_tools()).tools
    assert {tool.name for tool in tools} == TOOLS
    listed = await session.call_tool("list_targets")
    assert not listed.isError and listed.structuredContent["active_target"] == "ios"
    result = await session.call_tool("switch_target", {"target_id": "android"})
    assert not result.isError and result.structuredContent["active_target"] == "android"
    result = await session.call_tool("tap_absolute", {"target_id": "android", "x": 7200, "y": 9400})
    assert not result.isError and result.structuredContent["state"]["screen"] == "Keep"
    result = await session.call_tool("capture_frame", {"target_id": "android"})
    assert not result.isError and isinstance(result.content[0], ImageContent)
    assert result.content[0].mimeType == "image/png"
    result_png = base64.b64decode(result.content[0].data)
    assert result_png.startswith(b"\x89PNG\r\n\x1a\n")
    bad = await session.call_tool("tap_absolute", {"target_id": "web", "x": "1", "y": 0})
    assert bad.isError
    return result_png


@pytest.mark.asyncio
async def test_streamable_http_and_rest_share_state(server_url):
    with anyio.fail_after(8):
        async with httpx.AsyncClient(follow_redirects=False) as http:
            async with streamable_http_client(server_url + "/mcp", http_client=http) as (read, write, _):
                async with ClientSession(read, write) as session:
                    expected_png = await check_tools(session)
            assert (await http.get(server_url + "/api/targets")).json()["active_target"] == "android"
            assert (await http.get(server_url + "/api/targets/android/frame")).content == expected_png
            hostile = await http.post(server_url + "/mcp", json={}, headers={"Origin": "https://untrusted.test"})
            assert hostile.status_code == 403


@pytest.mark.asyncio
async def test_legacy_sse_and_rest_share_state(server_url):
    with anyio.fail_after(8):
        async with sse_client(server_url + "/sse") as (read, write):
            async with ClientSession(read, write) as session:
                expected_png = await check_tools(session)
        async with httpx.AsyncClient() as http:
            assert (await http.get(server_url + "/api/targets/android/frame")).content == expected_png


@pytest.mark.asyncio
async def test_stdio_mcp():
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "bridge", "--stdio"],
        cwd=Path(__file__).resolve().parents[1] / "packages" / "bridge",
        env={"PEBBLE_MODE": "mock"},
    )
    with anyio.fail_after(8):
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await check_tools(session)
