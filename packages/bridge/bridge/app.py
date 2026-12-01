"""Pebble host REST, PNG WebSockets, and legacy Pebble MCP transports."""

import asyncio
import logging
import os
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .actions import Action, HIDAction, Input
from .companions import CompanionAck, CompanionHub, CompanionPoll, CastCommand
from .devices import DeviceRecord, DeviceUpdate, ProductUpdate, RoamingPolicy, RoamingUpdate
from .mcp_server import create_mcp
from .network import LocalNetworkMiddleware, transport_security
from .operator import Operator, StartRun, label_for
from .targets import BridgeError, TargetService

PNG = "image/png"
PNG_RESPONSE = {200: {"content": {PNG: {}}, "description": "Current PNG"}}
NO_STORE = {"Cache-Control": "no-store"}


class PowerChange(Input):
    enabled: bool


def png_response(data: bytes) -> Response:
    return Response(data, media_type=PNG, headers=NO_STORE)


async def stream_png(websocket: WebSocket, frame: Callable[[], bytes]):
    await websocket.accept()
    receiver = asyncio.create_task(websocket.receive())
    last_frame = None
    try:
        while True:
            close_code = None
            try:
                image = await run_in_threadpool(frame)
            except BridgeError as exc:
                close_code = 1008 if exc.status == 404 else 1013
            if receiver.done():
                if receiver.result()["type"] == "websocket.disconnect":
                    return
                receiver = asyncio.create_task(websocket.receive())
            try:
                if close_code is not None:
                    await websocket.close(code=close_code)
                    return
                if image != last_frame:
                    await websocket.send_bytes(image)
                    last_frame = image
            except WebSocketDisconnect:
                return
            except RuntimeError as exc:
                # Uvicorn can finish transport teardown before our receiver
                # task has consumed the disconnect event.
                if str(exc) not in {
                    "Unexpected ASGI message 'websocket.send', after sending 'websocket.close' or response already completed.",
                    "Unexpected ASGI message 'websocket.close', after sending 'websocket.close' or response already completed.",
                }:
                    raise
                return
            await asyncio.wait({receiver}, timeout=0.12)
    finally:
        receiver.cancel()
        with suppress(asyncio.CancelledError):
            await receiver


def create_app(service: TargetService | None = None, web_dist: Path | None = None) -> FastAPI:
    service = service if service is not None else TargetService.from_env()
    companion_path = service.devices.path.with_suffix(".companions.json") if service.devices.path else None
    service.companions = CompanionHub(companion_path)
    security = transport_security()
    mcp = create_mcp(service, security)
    mcp_http = mcp.streamable_http_app()
    mcp_http.mount("/", mcp.sse_app())

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        operator = Operator(service)
        application.state.operator = operator
        async def roam():
            while True:
                await asyncio.sleep(1)
                if service.mode == "mock":
                    try:
                        await run_in_threadpool(service.roam_tick)
                    except Exception:
                        logging.getLogger(__name__).exception("Automatic roaming tick failed")
        roaming_task = asyncio.create_task(roam())
        try:
            async with mcp.session_manager.run():
                yield
        finally:
            roaming_task.cancel()
            with suppress(asyncio.CancelledError):
                await roaming_task
            try:
                await operator.close()
            finally:
                await run_in_threadpool(service.close)

    api = FastAPI(title="Pebble Host Bridge", lifespan=lifespan)
    api.add_middleware(LocalNetworkMiddleware, security=security)

    @api.exception_handler(BridgeError)
    async def bridge_error(_: Request, exc: BridgeError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status, headers=NO_STORE)

    @api.get("/healthz")
    def health():
        return {"ok": True, "mode": service.mode}

    @api.get("/api/channels")
    def list_channels(response: Response):
        response.headers.update(NO_STORE)
        return service.list_channels()

    @api.get("/api/devices")
    def list_devices(response: Response):
        response.headers.update(NO_STORE)
        return service.list_devices()

    @api.post("/api/devices", status_code=201)
    def register_device(record: DeviceRecord):
        return service.register_device(record)

    @api.patch("/api/devices/{device_id}")
    def update_device(device_id: str, update: DeviceUpdate):
        return service.update_device(device_id, update)

    @api.delete("/api/devices/{device_id}")
    def forget_device(device_id: str):
        return service.forget_device(device_id)

    @api.post("/api/devices/{device_id}/connect")
    def connect_device(device_id: str):
        return service.connect_device(device_id)

    @api.post("/api/devices/{device_id}/select")
    def select_device(device_id: str):
        return service.connect_device(device_id, select=True)

    @api.post("/api/devices/{device_id}/disconnect")
    def disconnect_device(device_id: str):
        return service.disconnect_device(device_id)

    @api.get("/api/product")
    def product(response: Response):
        response.headers.update(NO_STORE)
        return service.devices.snapshot()["capacity"]

    @api.patch("/api/product")
    def configure_product(update: ProductUpdate):
        return service.configure_product(update)

    @api.get("/api/roaming")
    def roaming(response: Response):
        response.headers.update(NO_STORE)
        return service.devices.snapshot()["roaming"]

    @api.patch("/api/roaming")
    def configure_roaming(update: RoamingUpdate):
        with service._command_lock:
            policy = RoamingPolicy.model_validate(service.devices.roaming.model_dump() | update.model_dump(exclude_none=True))
            return service.devices.configure_roaming(policy)

    @api.post("/api/roaming/tick")
    def roam_once():
        return service.roam_tick()

    @api.post("/api/devices/{device_id}/companion/enroll", status_code=201)
    def enroll_companion(device_id: str, response: Response):
        response.headers.update(NO_STORE)
        with service._command_lock:
            service.devices.record(device_id)
            return service.companions.enroll(device_id)

    @api.delete("/api/devices/{device_id}/companion/enroll")
    @api.delete("/api/devices/{device_id}/companion")
    def revoke_companion(device_id: str):
        with service._command_lock:
            service.devices.record(device_id)
            return service.companions.revoke(device_id)

    @api.post("/api/devices/{device_id}/cast")
    def cast_device(device_id: str, command: CastCommand):
        with service._command_lock:
            service.devices.record(device_id)
            return service.companions.queue(device_id, f"{command.action}_cast")

    @api.post("/api/companions/{device_id}/poll")
    def companion_poll(device_id: str, body: CompanionPoll, request: Request, response: Response):
        response.headers.update(NO_STORE)
        # Hold the input lock before the mailbox lock, consistently with select.
        with service._command_lock:
            result = service.companions.poll(device_id, request.headers.get("authorization"), body)
            record = service.devices.records.get(device_id)
            if record is not None and record.auto_cast and service.devices.active_device == device_id:
                if body.session.state == "idle" and result["command"] is None and body.session.request_id is None:
                    service.companions.queue(device_id, "start_cast", automatic=True)
                    result["command"] = service.companions.describe(device_id)["pending"]
            return result

    @api.post("/api/companions/{device_id}/ack")
    def companion_ack(device_id: str, body: CompanionAck, request: Request):
        return service.companions.ack(device_id, request.headers.get("authorization"), body)

    async def manual(request: Request, channel_id: int, kind: str, label: str, operation: Callable, *args):
        def perform():
            with service._command_lock:
                result = operation(channel_id, *args, expected_target_id=request.headers.get("x-pebble-target"))
                request.app.state.operator.event("manual", kind, label, channel_id, effect=result["effect"])
                return result
        return await run_in_threadpool(perform)

    @api.post("/api/channels/{channel_id}/switch")
    async def switch_channel(request: Request, channel_id: int):
        return await manual(request, channel_id, "switch", "Selected channel", service.switch_channel)

    @api.post("/api/channels/{channel_id}/power")
    async def change_power(request: Request, channel_id: int, command: PowerChange):
        return await manual(request, channel_id, "power", "Updated local power switch", service.power_channel, command.enabled)

    @api.post("/api/channels/{channel_id}/pair")
    async def pair_channel(request: Request, channel_id: int):
        return await manual(request, channel_id, "pair", "Submitted pairing request", service.pair_channel)

    @api.post("/api/channels/{channel_id}/disconnect")
    def disconnect_channel(channel_id: int):
        service.reject_control(channel_id, "disconnect")

    @api.post("/api/channels/{channel_id}/actions")
    async def channel_action(request: Request, channel_id: int, action: HIDAction):
        return await manual(request, channel_id, "action", label_for(action), service.channel_action, action)

    @api.get("/api/channels/{channel_id}/frame", responses=PNG_RESPONSE, response_class=Response)
    def get_channel_frame(channel_id: int):
        return png_response(service.channel_frame(channel_id))

    @api.get("/api/active/frame", responses=PNG_RESPONSE, response_class=Response)
    def get_active_frame():
        return png_response(service.active_frame())

    @api.websocket("/ws/channels/{channel_id}")
    async def stream_channel_frames(websocket: WebSocket, channel_id: int):
        await stream_png(websocket, lambda: service.channel_frame(channel_id))

    @api.get("/api/operator")
    async def operator_state(request: Request, response: Response):
        response.headers.update(NO_STORE)
        return request.app.state.operator.state()

    @api.post("/api/operator/runs", status_code=202)
    async def start_run(request: Request, response: Response, command: StartRun):
        response.headers.update(NO_STORE)
        operator = request.app.state.operator
        operator.start(command, expected_target_id=request.headers.get("x-pebble-target"))
        # Let the cancellation handler start before an immediate stop is served.
        await asyncio.sleep(0)
        return operator.state()

    @api.post("/api/operator/stop")
    async def stop_run(request: Request, response: Response):
        response.headers.update(NO_STORE)
        operator = request.app.state.operator
        await operator.stop()
        return operator.state()

    @api.get("/api/recovery")
    def recovery():
        return {
            "source": "firmware_reference",
            "esp32_s3": {
                "telemetry_available": False, "running_slot": None, "selected_slot": None, "ota_state": None,
                "partition_layout": ["factory_recovery", "ota_0", "ota_1"],
                "detail": "Use the physical factory recovery gesture and its USB Serial/JTAG status command for live state.",
            },
            "ch582f": {
                "telemetry_available": False, "write_protection_verified": None,
                "application_slots": 1, "update_direction": "one_way_uart",
                "detail": "The resident bootloader and metadata are outside the app slot; the actual device boundary is not verified.",
            },
        }

    @api.get("/api/targets")
    def list_targets():
        return service.list_targets()

    @api.post("/api/targets/{target_id}/switch")
    def switch_target(target_id: str):
        return service.switch(target_id)

    @api.post("/api/targets/{target_id}/actions")
    def apply_action(target_id: str, action: Action):
        return service.action(target_id, action)

    @api.get("/api/targets/{target_id}/frame", responses=PNG_RESPONSE, response_class=Response)
    def get_frame(target_id: str):
        return png_response(service.frame(target_id))

    @api.websocket("/ws/frames/{target_id}")
    async def stream_frames(websocket: WebSocket, target_id: str):
        await stream_png(websocket, lambda: service.frame(target_id))

    if web_dist is not None:
        web_dist = web_dist.resolve()
        index = web_dist / "index.html"
        if not index.is_file():
            raise ValueError("PEBBLE_WEB_DIST must point to a built WebUI directory")

        @api.get("/", include_in_schema=False)
        def web_index():
            return FileResponse(index, headers=NO_STORE)

        api.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="web-assets")

    # Mount the SDK router after the API, keeping both /mcp and /sse exact (no redirect).
    api.mount("/", mcp_http)
    return api


web_dist = os.getenv("PEBBLE_WEB_DIST")
app = create_app(web_dist=Path(web_dist) if web_dist else None)
