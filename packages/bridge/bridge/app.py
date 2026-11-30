"""Pebble host REST, PNG WebSockets, and legacy AirKVM MCP transports."""

import asyncio
import os
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .actions import Action, HIDAction, Input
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
    security = transport_security()
    mcp = create_mcp(service, security)
    mcp_http = mcp.streamable_http_app()
    mcp_http.mount("/", mcp.sse_app())

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        operator = Operator(service)
        application.state.operator = operator
        try:
            async with mcp.session_manager.run():
                yield
        finally:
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

    async def manual(request: Request, channel_id: int, kind: str, label: str, operation: Callable, *args):
        result = await run_in_threadpool(operation, channel_id, *args)
        request.app.state.operator.event("manual", kind, label, channel_id, effect=result["effect"])
        return result

    @api.post("/api/channels/{channel_id}/switch")
    async def switch_channel(request: Request, channel_id: int):
        return await manual(request, channel_id, "switch", "Selected channel", service.switch_channel)

    @api.post("/api/channels/{channel_id}/power")
    def change_power(channel_id: int, command: PowerChange):
        service.reject_control(channel_id, "power")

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
        operator.start(command)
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
            raise ValueError("AIRKVM_WEB_DIST must point to a built WebUI directory")

        @api.get("/", include_in_schema=False)
        def web_index():
            return FileResponse(index, headers=NO_STORE)

        api.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="web-assets")

    # Mount the SDK router after the API, keeping both /mcp and /sse exact (no redirect).
    api.mount("/", mcp_http)
    return api


web_dist = os.getenv("AIRKVM_WEB_DIST")
app = create_app(web_dist=Path(web_dist) if web_dist else None)
