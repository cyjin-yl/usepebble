import json

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pebble_webhook.app import Settings, create_app


AUTH = {"Authorization": "Bearer local-token"}
EVENT = {
    "id": "example-001",
    "target": "ios",
    "action": {"action": "tap_absolute", "x": 1234, "y": 23000},
}


def client(handler, **changes):
    conf = {"bridge_url": "http://bridge", "mcp_url": "http://bridge/mcp", "token": "local-token"}
    conf.update(changes)
    return TestClient(create_app(Settings(**conf), httpx.MockTransport(handler)))


def test_discovery_and_health():
    def handle(request):
        assert str(request.url) == "http://bridge/api/targets"
        return httpx.Response(200, json={"targets": [{"id": "ios"}], "active_target": "ios"})

    with client(handle) as slot:
        assert slot.get("/healthz").json()["ok"] is True
        assert slot.get("/contract").status_code == 401
        contract = slot.get("/contract", headers=AUTH).json()
        assert contract["mcp_url"] == "http://bridge/mcp"
        assert contract["websocket_events"] == "/ws/events"
        assert slot.get("/targets", headers=AUTH).json()["active_target"] == "ios"


def test_http_dispatch_and_callback_failure_do_not_retry_action():
    calls = []

    def handle(request):
        calls.append(request.url.path)
        if request.url.host == "bridge":
            assert request.url.path == "/api/targets/ios/actions"
            assert json.loads(request.content) == EVENT["action"]
            return httpx.Response(200, json={"ok": True})
        assert request.headers["Authorization"] == "Bearer callback-secret"
        assert json.loads(request.content) == {"id": EVENT["id"], "target": "ios", "ok": True}
        return httpx.Response(503)

    with client(handle, callback_url="http://bot/receipt", callback_token="callback-secret") as slot:
        assert slot.post("/webhook", json=EVENT).status_code == 401
        result = slot.post("/webhook", headers=AUTH, json=EVENT)
        assert result.status_code == 200
        assert result.json() == {"id": EVENT["id"], "target": "ios", "ok": True, "callback_delivered": False}
    assert calls == ["/api/targets/ios/actions", "/receipt"]


@pytest.mark.parametrize("patch", [
    {"target": "../linux"},
    {"action": {"action": "tap_absolute", "x": 32768, "y": 0}},
    {"action": {"action": "tap_absolute", "x": "123", "y": 0}},
    {"action": {"action": "clear_bonds"}},
    {"callback_url": "http://arbitrary-host"},
])
def test_invalid_events_never_reach_bridge(patch):
    def no_request(_):
        pytest.fail("invalid event was sent to bridge")

    with client(no_request) as slot:
        assert slot.post("/webhook", headers=AUTH, json=EVENT | patch).status_code == 422


def test_websocket_auth_and_result_messages():
    def handle(request):
        code = 404 if "/unknown/" in request.url.path else 200
        return httpx.Response(code, json={"ok": code == 200})

    with client(handle) as slot:
        with pytest.raises(WebSocketDisconnect) as denied, slot.websocket_connect("/ws/events"):
            pytest.fail("missing token was accepted")
        assert denied.value.code == 1008
        with pytest.raises(WebSocketDisconnect) as origin_denied, slot.websocket_connect(
            "/ws/events", headers=AUTH | {"Origin": "https://other.example.org"}
        ):
            pytest.fail("cross-origin WebSocket was accepted")
        assert origin_denied.value.code == 1008
        with slot.websocket_connect("/ws/events", headers=AUTH | {"Origin": "http://testserver"}) as socket:
            socket.send_text("not json")
            assert socket.receive_json()["status"] == 422
            socket.send_json(EVENT | {"target": "unknown"})
            assert socket.receive_json()["status"] == 404
            socket.send_json(EVENT)
            assert socket.receive_json() == {"id": EVENT["id"], "target": "ios", "ok": True}
            socket.send_text("x" * 8193)
            with pytest.raises(WebSocketDisconnect) as too_large:
                socket.receive_json()
            assert too_large.value.code == 1009
        with slot.websocket_connect("/ws/events", headers=AUTH) as socket:
            socket.send_bytes(b"not text")
            with pytest.raises(WebSocketDisconnect) as binary:
                socket.receive_json()
            assert binary.value.code == 1003


def test_bridge_unavailable_becomes_502():
    def down(request):
        raise httpx.ConnectError("private connection details", request=request)

    with client(down) as slot:
        response = slot.post("/webhook", headers=AUTH, json=EVENT)
        assert response.status_code == 502
        assert response.json() == {"detail": "Bridge unreachable"}
