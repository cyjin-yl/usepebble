"""Migrated demo and vision runner tests without a physical device or external provider."""

import asyncio
import base64
import json
import time
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from bridge import operator
from bridge.app import create_app
from bridge.demo import plan
from bridge.targets import SerialConfig, TargetService


@pytest.fixture(autouse=True)
def deterministic_provider(monkeypatch):
    monkeypatch.setattr(operator, "FRAME_PAUSE", 0)
    for key in ("BASE_URL", "API_KEY", "MODEL", "ALLOW_LIVE"):
        monkeypatch.delenv(f"PEBBLE_VLM_{key}", raising=False)


def new_client(service=None):
    return TestClient(create_app(service or TargetService()), base_url="http://127.0.0.1")


def wait_run(client):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = client.get("/api/operator").json()
        if state["run"]["status"] != "running":
            return state
        time.sleep(0.015)
    pytest.fail("Operator run did not finish")


def mock_provider(client, handler):
    runner = client.app.state.operator
    client.portal.call(runner.provider.aclose)
    runner.provider = httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_demo_dispatch_plans_against_frames_and_traces_pixel_change():
    with new_client() as client:
        before = client.get("/api/channels/3/frame").content
        response = client.post("/api/operator/runs", json={"mode": "demo", "channel_id": 3,
                               "task": 'Type "Hello, laptop!" in the text editor'})
        assert response.status_code == 202 and response.headers["cache-control"] == "no-store"
        state = wait_run(client)
        assert state["run"]["status"] == "completed"
        assert state["run"]["channel_id"] == 3
        assert client.get("/api/active/frame").content != before
        assert [e["kind"] for e in state["events"]] == ["start", "switch", "capture", "plan", "action", "action", "change", "end"]
        assert state["events"][-2]["changed"] is True
        assert state["history"][0]["id"] == state["run"]["id"]
        assert [e["effect"] for e in state["events"] if e["kind"] == "action"] == ["simulated", "simulated"]


@pytest.mark.parametrize("channel,task,actions", [(1, "Open Photos", 1), (2, "Open Maps", 1), (4, "Open Explore", 1)])
def test_planner_can_repeat_across_simulated_scenes(channel, task, actions):
    with new_client() as client:
        for _ in range(2):
            assert client.post("/api/operator/runs", json={"mode": "demo", "channel_id": channel, "task": task}).status_code == 202
            result = wait_run(client)
            assert result["run"]["status"] == "completed", result["run"]
            assert result["run"]["step"] >= actions


def test_terminal_task_extracts_unquoted_text():
    _, actions = plan("linux", "Type hello in the Linux terminal", "Linux text workspace")
    assert actions[-1] == {"action": "type_text", "text": "hello"}


def test_vlm_opt_in_provider_sees_png_and_has_action_budget(monkeypatch):
    monkeypatch.setenv("PEBBLE_VLM_BASE_URL", "http://127.0.0.1:8766/v1")
    monkeypatch.setenv("PEBBLE_VLM_MODEL", "local-vision")
    screenshots = []

    def provider(request):
        assert request.url.path == "/v1/chat/completions"
        data = json.loads(request.content)
        assert data["model"] == "local-vision"
        screen = data["messages"][1]["content"][1]["image_url"]["url"]
        screenshots.append(base64.b64decode(screen.split(",", 1)[1]))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"action":"type_text","text":"Hi"}'}}]})

    with new_client() as client:
        mock_provider(client, provider)
        assert client.get("/api/operator").json()["vlm"] == {"available": True, "model": "local-vision"}
        assert client.post("/api/operator/runs", json={"mode": "vlm", "channel_id": 3, "task": "Type Hi"}).status_code == 202
        state = wait_run(client)
        assert state["run"]["status"] == "limited"
        assert len(screenshots) == len(set(screenshots)) == operator.MAX_STEPS
        assert all(frame.startswith(b"\x89PNG\r\n\x1a\n") for frame in screenshots)
        assert sum(e["kind"] == "action" for e in state["events"]) == operator.MAX_STEPS


def test_stop_prevents_subsequent_commands_and_releases_manual_guard(monkeypatch):
    monkeypatch.setenv("PEBBLE_VLM_BASE_URL", "http://localhost:8766/v1")
    monkeypatch.setenv("PEBBLE_VLM_MODEL", "local-vision")
    called = Event()

    async def provider(_request):
        called.set()
        await asyncio.sleep(60)
        pytest.fail("Stop did not cancel the pending model decision")

    with new_client() as client:
        mock_provider(client, provider)
        assert client.post("/api/operator/runs", json={"mode": "vlm", "channel_id": 3, "task": "Type Hi"}).status_code == 202
        assert called.wait(5)
        assert client.post("/api/operator/runs", json={"mode": "demo", "channel_id": 1}).status_code == 409
        assert client.post("/api/channels/2/switch").status_code == 409
        assert client.post("/api/targets/android/actions", json={"action": "press_key", "key": "Enter"}).status_code == 409
        assert client.post("/api/operator/stop").json()["run"]["status"] == "stopped"
        assert client.post("/api/channels/2/switch").status_code == 200
        assert not any(e["kind"] == "action" for e in client.get("/api/operator").json()["events"])


def test_unconfigured_provider_and_non_mock_demo_are_explicit(monkeypatch):
    with new_client() as client:
        assert not client.get("/api/operator").json()["vlm"]["available"]
        assert client.post("/api/operator/runs", json={"mode": "vlm", "channel_id": 1, "task": "Open Notes"}).status_code == 503
        assert client.post("/api/operator/runs", json={"mode": "demo", "channel_id": "1"}).status_code == 422
    monkeypatch.setenv("PEBBLE_VLM_BASE_URL", "https://example.com/v1")
    monkeypatch.setenv("PEBBLE_VLM_MODEL", "vision")
    with new_client() as client:
        assert not client.get("/api/operator").json()["vlm"]["available"]  # Cloud requires a key.
    monkeypatch.setenv("PEBBLE_VLM_API_KEY", "test-token")
    service = TargetService("serial", {"ios": SerialConfig(channel=1)})
    with new_client(service) as client:
        assert client.post("/api/operator/runs", json={"mode": "demo", "channel_id": 1}).status_code == 409
        assert not client.get("/api/operator").json()["vlm"]["available"]  # Live needs separate opt-in.
    monkeypatch.setenv("PEBBLE_VLM_ALLOW_LIVE", "1")
    with new_client(service) as client:
        assert client.get("/api/operator").json()["vlm"]["available"]
        assert client.post("/api/operator/runs", json={"mode": "vlm", "channel_id": 1, "task": "Open Notes"}).status_code == 503  # Missing HID.


def test_registered_device_uses_its_simulated_platform_without_losing_identity():
    from bridge.devices import DeviceRecord
    service = TargetService()
    service.register_device(DeviceRecord(id="study-laptop", name="Study laptop", kind="desktop"))
    allocated = service.connect_device("study-laptop", select=True)
    with new_client(service) as client:
        response = client.post("/api/operator/runs", json={"mode": "demo", "channel_id": allocated["channel"]},
                               headers={"X-Pebble-Target": "study-laptop"})
        assert response.status_code == 202, response.text
        finished = wait_run(client)
        assert finished["run"]["status"] == "completed", finished
        assert finished["run"]["target"] == "study-laptop"
        assert all(row["target"] == "study-laptop" for row in finished["events"])
