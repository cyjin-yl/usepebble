"""Registry capacity, safe scheduling, persistence and real-transport boundaries."""

import json
from contextlib import closing
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient

from bridge.app import create_app
from bridge.devices import DeviceRecord, DeviceRegistry, DeviceUpdate, ProductUpdate, RoamingPolicy
from bridge.errors import BridgeError
from bridge.targets import TargetService


def record(index):
    return DeviceRecord(id=f"device-{index}", name=f"Device {index}")


@pytest.mark.parametrize("limit", [128, 256])
def test_many_remembered_devices_share_four_links_without_eviction(tmp_path, limit):
    registry = DeviceRegistry([], mode="mock", path=tmp_path / "devices.json", paired_limit=limit)
    for i in range(limit):
        registry.register(record(i))
    for i in range(limit):
        registry.connect(f"device-{i}")
        assert len(registry.assignments) <= 4
    assert registry.capacity()["paired_count"] == limit
    assert registry.capacity()["connected_count"] == 4
    with pytest.raises(BridgeError, match="Registry is full"):
        registry.register(record(limit))
    assert len(json.loads((tmp_path / "devices.json").read_text())["devices"]) == limit
    restarted = DeviceRegistry([], mode="mock", path=tmp_path / "devices.json")
    assert len(restarted.records) == limit and not restarted.assignments
    assert restarted.snapshot()["devices"][-1]["bond_state"] == "simulated"


@pytest.mark.parametrize("fitted", [1, 2, 3, 4])
def test_each_fitted_variant_bounds_connections_and_blocks_fake_upgrade(fitted):
    registry = DeviceRegistry([record(i) for i in range(6)], mode="mock", hardware_channels=fitted)
    for i in range(6):
        registry.connect(f"device-{i}")
    assert set(registry.assignments) == set(range(1, fitted + 1))
    if fitted < 4:
        with pytest.raises(BridgeError, match="fitted"):
            registry.configure(ProductUpdate(active_limit=fitted + 1))
    assert len(registry.records) == 6


def test_roaming_preserves_focus_pin_dwell_idle_and_rotates_fairly():
    clock = [0.0]
    transitions = []
    registry = DeviceRegistry([record(i) for i in range(5)], mode="mock", clock=lambda: clock[0],
        transition=lambda channel, old, new: transitions.append((channel, old, new)))
    registry.configure_roaming(RoamingPolicy(idle_seconds=30, min_dwell_seconds=15))
    for i in range(4):
        registry.connect(f"device-{i}", select=i == 0)
    registry.update("device-1", DeviceUpdate(pinned=True))
    clock[0] = 29
    assert registry.tick()["changed"] is False
    registry.touch("device-2")
    clock[0] = 30
    assert registry.tick()["device_id"] == "device-4"
    assert registry.assignments[1] == "device-0" and registry.assignments[2] == "device-1"
    assert registry.assignments[3] == "device-2" and registry.assignments[4] == "device-4"
    assert transitions[-1] == (4, "device-3", "device-4")
    assert registry.tick()["changed"] is False
    clock[0] = 60
    assert registry.tick()["device_id"] == "device-3"
    registry.disconnect("device-3")
    clock[0] = 120
    registry.tick()
    assert "device-3" not in registry.assignments.values()  # explicit disconnect pauses reconnect


def test_shrink_requires_explicit_record_forget_and_respects_pins(tmp_path):
    registry = DeviceRegistry([record(i) for i in range(5)], mode="mock", path=tmp_path / "devices.json")
    for i in range(4):
        registry.connect(f"device-{i}")
    registry.update("device-3", DeviceUpdate(pinned=True))
    with pytest.raises(BridgeError, match="Unpin"):
        registry.configure(ProductUpdate(active_limit=1))
    assert registry.active_limit == 4 and len(registry.assignments) == 4
    registry.update("device-3", DeviceUpdate(pinned=False))
    registry.configure(ProductUpdate(active_limit=1))
    assert registry.assignments == {1: "device-0"}
    assert len(registry.records) == 5
    with pytest.raises(BridgeError, match="Explicitly forget"):
        registry.configure(ProductUpdate(paired_limit=4))
    registry.forget("device-4")
    registry.configure(ProductUpdate(paired_limit=4))
    assert json.loads((tmp_path / "devices.json").read_text())["paired_limit"] == 4


def test_failed_persistence_and_failed_transition_do_not_commit_assignment(tmp_path, monkeypatch):
    import bridge.devices as module
    registry = DeviceRegistry([record(0)], mode="mock", path=tmp_path / "devices.json", hardware_channels=1)
    original = (tmp_path / "devices.json").read_bytes()
    monkeypatch.setattr(module, "atomic_json", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        registry.register(record(1))
    assert list(registry.records) == ["device-0"]
    assert (tmp_path / "devices.json").read_bytes() == original
    registry.transition = lambda *args: (_ for _ in ()).throw(BridgeError(503, "release did not drain"))
    with pytest.raises(BridgeError, match="release"):
        registry.connect("device-0")
    assert registry.assignments == {}


def test_automatic_roam_waits_for_input_batch_and_operator():
    service = TargetService(hardware_channels=1)
    entered, release = Event(), Event()
    def input_batch():
        with service._command_lock:
            entered.set()
            release.wait(2)
    thread = Thread(target=input_batch)
    thread.start()
    assert entered.wait(2)
    try:
        assert service.roam_tick()["reason"] == "input_busy"
    finally:
        release.set()
        thread.join(2)
    token = object()
    service.claim_operator(token)
    try:
        assert service.roam_tick()["reason"] == "operator_active"
    finally:
        service.release_operator(token)


def test_device_http_workflow_and_unavailable_serial_control(tmp_path):
    for mode in ("mock", "serial"):
        service = TargetService(mode, registry_path=tmp_path / f"{mode}.json", hardware_channels=2)
        with TestClient(create_app(service), base_url="http://127.0.0.1") as client:
            response = client.post("/api/devices", json={"id": "laptop", "name": "Study laptop", "kind": "desktop", "width": 1280, "height": 720})
            assert response.status_code == 201
            state = client.get("/api/devices").json()
            assert len(state["devices"]) == 5 and state["capacity"]["paired_limit"] == 256
            assert len(client.get("/api/channels").json()["channels"]) == 2
            response = client.post("/api/devices/laptop/select")
            if mode == "mock":
                assert response.status_code == 200
                assert client.get("/api/devices").json()["active_device"] == "laptop"
                assert client.get("/api/active/frame").status_code == 200
                assert client.delete("/api/devices/laptop").status_code == 409
                assert client.post("/api/devices/laptop/disconnect").status_code == 200
            else:
                assert response.status_code == 501
                assert client.post("/api/roaming/tick").status_code == 501
                device = next(d for d in state["devices"] if d["id"] == "laptop")
                assert device["connected"] is None and device["bond_state"] == "unverified"
            assert client.delete("/api/devices/laptop").status_code == 200
            assert client.patch("/api/product", json={"active_limit": 3}).status_code == 422
            assert client.post("/api/devices", json={"id": "../bad", "name": "bad"}).status_code == 422
            assert client.patch("/api/roaming", json={"enabled": False}).json()["idle_seconds"] == 30


def test_corrupt_registry_is_not_silently_reset(tmp_path):
    path = tmp_path / "devices.json"
    path.write_text('{"version":999}')
    with pytest.raises(ValueError, match="Invalid Pebble device registry"):
        DeviceRegistry([], mode="mock", path=path)
    assert path.read_text() == '{"version":999}'


def test_companion_token_scope_queue_expiry_and_remote_admin_boundary(monkeypatch, tmp_path):
    monkeypatch.setenv("PEBBLE_COMPANION_ALLOWED_HOSTS", "pebble.test")
    service = TargetService(registry_path=tmp_path / "devices.json")
    app = create_app(service)
    body = {"instance_id": "client-1", "capabilities": {"casting": True, "platform": "linux"}, "session": {"state": "idle"}}
    with TestClient(app, base_url="http://127.0.0.1") as local:
        token = local.post("/api/devices/ios/companion/enroll").json()["token"]
        assert token not in (tmp_path / "devices.companions.json").read_text()
        headers = {"Authorization": f"Bearer {token}"}
        with closing(TestClient(app, base_url="http://pebble.test", client=("192.168.1.8", 1234))) as remote:
            assert remote.get("/api/devices").status_code in {403, 421}
            # A spoofed loopback Host is not an administration credential.
            assert remote.get("/api/devices", headers={"Host": "127.0.0.1"}).status_code == 403
            assert remote.post("/api/companions/android/poll", json=body, headers=headers).status_code == 401
            assert remote.post("/api/companions/ios/poll", json=body, headers=headers).status_code == 200
            assert remote.post("/api/companions/ios/poll", json=body, headers=headers | {"Origin": "http://127.0.0.1"}).status_code == 403
            queued = local.post("/api/devices/ios/cast", json={"action": "start"}).json()["command"]
            assert remote.post("/api/companions/ios/poll", json=body, headers=headers).json()["command"] == queued
            assert local.post("/api/devices/ios/cast", json={"action": "start"}).json()["command"] == queued
            ack = {"instance_id": "client-1", "command_id": queued["id"], "state": "running", "detail": "local process started"}
            assert remote.post("/api/companions/ios/ack", json=ack, headers=headers).status_code == 200
            assert remote.post("/api/companions/ios/ack", json=ack, headers=headers).json()["duplicate"]
            local.delete("/api/devices/ios/companion/enroll")
            assert remote.post("/api/companions/ios/poll", json=body, headers=headers).status_code == 401


def test_explicit_private_proxy_peer_allowlist(monkeypatch):
    monkeypatch.setenv("PEBBLE_ADMIN_CLIENTS", "172.29.90.0/24")
    with TestClient(create_app(TargetService()), base_url="http://127.0.0.1", client=("172.29.90.1", 1234)) as client:
        assert client.get("/healthz").status_code == 200
    with TestClient(create_app(TargetService()), base_url="http://127.0.0.1", client=("172.29.91.1", 1234)) as client:
        assert client.get("/healthz").status_code == 403
    monkeypatch.setenv("PEBBLE_ADMIN_CLIENTS", "0.0.0.0/0")
    with pytest.raises(ValueError, match="explicit trusted"):
        with TestClient(create_app(TargetService())):
            pass


def test_custom_serial_id_capture_and_explicit_size_override(tmp_path):
    from PIL import Image
    from bridge.targets import SerialConfig
    path = tmp_path / "devices.json"
    seed = TargetService("serial", registry_path=path)
    seed.register_device(DeviceRecord(id="study-laptop", name="Study", width=1280, height=720))
    seed.close()
    frame = tmp_path / "current.png"
    Image.new("RGB", (64, 48), "red").save(frame)
    settings = {"study-laptop": SerialConfig(channel=1, frame_png="current.png", width=64, height=48)}
    service = TargetService("serial", settings, tmp_path, registry_path=path)
    with TestClient(create_app(service), base_url="http://127.0.0.1") as client:
        row = next(d for d in client.get("/api/devices").json()["devices"] if d["id"] == "study-laptop")
        assert (row["width"], row["height"]) == (64, 48)
        assert client.get("/api/targets/study-laptop/frame").content == frame.read_bytes()
        assert client.post("/api/channels/1/switch").status_code == 200
        assert client.get("/api/active/frame").content == frame.read_bytes()
    persisted = next(d for d in json.loads(path.read_text())["devices"] if d["id"] == "study-laptop")
    assert (persisted["width"], persisted["height"]) == (64, 48)


def test_manual_eviction_and_capacity_reduction_keep_active_views_consistent():
    service = TargetService()
    service.register_device(record(5))
    service.connect_device("device-5")
    assert service.list_devices()["active_device"] is None
    assert service.list_targets()["active_target"] is None
    service.switch_channel(4)
    assert service.list_targets()["active_target"] == "web"
    service.configure_product(ProductUpdate(active_limit=1))
    assert service.list_targets()["active_target"] is None
    assert service.list_devices()["active_device"] is None
    with pytest.raises(BridgeError, match="No active"):
        service.active_frame()
    with pytest.raises(BridgeError, match="not mapped"):
        service.channel_target(4)


def test_companion_monotonic_expiry_and_ack_instance_fence():
    from bridge.companions import CompanionAck, CompanionHub, CompanionPoll
    mono, wall = [0.0], [1000.0]
    hub = CompanionHub(clock=lambda: mono[0], wall_clock=lambda: wall[0])
    token = hub.enroll("laptop")["token"]
    auth = "Bearer " + token
    body = {"instance_id": "first", "capabilities": {"casting": True, "platform": "linux"}, "session": {"state": "idle"}}
    hub.poll("laptop", auth, CompanionPoll.model_validate(body))
    queued = hub.queue("laptop", "start_cast")["command"]
    wall[0] -= 100000
    mono[0] = 21
    assert not hub.describe("laptop")["online"]
    assert hub.describe("laptop")["pending"] is None  # no poll needed to expire stale start
    second = CompanionPoll.model_validate(body | {"instance_id": "second"})
    assert hub.poll("laptop", auth, second)["command"] is None
    stopped = hub.queue("laptop", "stop_cast")["command"]
    ack = {"instance_id": "first", "command_id": stopped["id"], "state": "stopped"}
    with pytest.raises(BridgeError, match="instance"):
        hub.ack("laptop", auth, CompanionAck.model_validate(ack))
    assert hub.describe("laptop")["pending"] == stopped
    hub.ack("laptop", auth, CompanionAck.model_validate(ack | {"instance_id": "second"}))
    assert hub.describe("laptop")["pending"] is None
    assert queued["id"] != stopped["id"]


def test_default_cli_state_is_durable_and_separated_by_mode(tmp_path):
    env = {"XDG_STATE_HOME": str(tmp_path), "PEBBLE_MODE": "mock"}
    service = TargetService.from_env(env)
    service.register_device(record(90))
    restored = TargetService.from_env(env)
    assert "device-90" in restored.devices.records
    physical = TargetService.from_env(env | {"PEBBLE_MODE": "serial"})
    assert "device-90" not in physical.devices.records
    memory = TargetService.from_env(env | {"PEBBLE_REGISTRY_FILE": ":memory:"})
    assert memory.devices.path is None


def test_stale_channel_identity_cannot_send_switch_pair_or_start_operator():
    service = TargetService()
    service.register_device(record(500))
    service.connect_device("device-500", select=True)
    replacement = service._target("device-500").frame_source
    assert service.channel_target(1) == "device-500" and replacement.count == 0
    headers = {"X-Pebble-Target": "ios"}
    with TestClient(create_app(service), base_url="http://127.0.0.1") as client:
        for suffix, body in (("actions", {"action": "type_text", "text": "must not arrive"}), ("switch", {}), ("pair", {})):
            response = client.post(f"/api/channels/1/{suffix}", json=body, headers=headers)
            assert response.status_code == 409, response.text
            assert "assignment changed" in response.json()["detail"]
        response = client.post("/api/operator/runs", headers=headers, json={"mode": "demo", "channel_id": 1})
        assert response.status_code == 409
        state = client.get("/api/operator").json()
        assert state["events"] == [] and state["run"] is None
        assert replacement.count == 0 and service.devices.active_device == "device-500"
        with client.websocket_connect("ws://127.0.0.1/ws/frames/ios") as stream:
            assert stream.receive_bytes() == service.frame("ios")
        assert client.post("/api/channels/1/actions", json={"action": "press_key", "key": "Enter"},
                           headers={"X-Pebble-Target": "device-500"}).status_code == 200
        assert replacement.count == 1
