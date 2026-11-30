"""Replaceable Agent Slot for webhook or WebSocket clients."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from hmac import compare_digest
import os
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.responses import PlainTextResponse


@dataclass(frozen=True)
class Settings:
    bridge_url: str = "http://kvm-bridge:8030"
    mcp_url: str = "http://kvm-bridge:8030/mcp"
    token: str = ""
    callback_url: str = ""
    callback_token: str = ""

    @classmethod
    def from_env(cls):
        return cls(
            bridge_url=os.getenv("PEBBLE_BRIDGE_URL", cls.bridge_url),
            mcp_url=os.getenv("PEBBLE_MCP_URL", cls.mcp_url),
            token=os.getenv("PEBBLE_WEBHOOK_TOKEN", ""),
            callback_url=os.getenv("PEBBLE_WEBHOOK_CALLBACK_URL", ""),
            callback_token=os.getenv("PEBBLE_WEBHOOK_CALLBACK_TOKEN", ""),
        )


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Tap(StrictModel):
    action: Literal["tap_absolute"]
    x: int = Field(ge=0, le=32767)
    y: int = Field(ge=0, le=32767)


class Move(StrictModel):
    action: Literal["move_relative"]
    dx: int = Field(ge=-127, le=127)
    dy: int = Field(ge=-127, le=127)


class TypeText(StrictModel):
    action: Literal["type_text"]
    text: str = Field(min_length=1, max_length=512)


class Press(StrictModel):
    action: Literal["press_key"]
    key: str = Field(min_length=1, max_length=48)


class Event(StrictModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    target: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    action: Annotated[Tap | Move | TypeText | Press, Field(discriminator="action")]


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    config = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(timeout=8, transport=transport, trust_env=False) as client:
            app.state.client = client
            yield

    app = FastAPI(title="Pebble Webhook Slot", lifespan=lifespan)

    def authorized(authorization: str | None) -> bool:
        return not config.token or compare_digest(
            (authorization or "").encode(), f"Bearer {config.token}".encode()
        )

    def require(authorization: str | None):
        if not authorized(authorization):
            raise HTTPException(401, "A valid Bearer token is required", headers={"WWW-Authenticate": "Bearer"})

    async def dispatch(client: httpx.AsyncClient, event: Event) -> dict:
        try:
            response = await client.post(
                f"{config.bridge_url.rstrip('/')}/api/targets/{event.target}/actions",
                json=event.action.model_dump(),
            )
        except httpx.RequestError as exc:
            raise HTTPException(502, "Bridge unreachable") from exc
        if response.status_code >= 500:
            raise HTTPException(502, "Bridge could not execute action")
        if not response.is_success:
            code = response.status_code if 400 <= response.status_code < 500 else 502
            raise HTTPException(code, "Bridge rejected action")
        receipt = {"id": event.id, "target": event.target, "ok": True}
        if config.callback_url:
            headers = {"Authorization": f"Bearer {config.callback_token}"} if config.callback_token else {}
            try:
                callback = await client.post(config.callback_url, json=receipt, headers=headers)
                delivered = callback.is_success
            except httpx.RequestError:
                delivered = False
            # The action has already executed. Keep that successful result separate from delivery.
            receipt["callback_delivered"] = delivered
        return receipt

    @app.get("/", response_class=PlainTextResponse)
    async def index():
        return "Pebble replaceable Webhook Slot\nOpen /docs for contracts or GET /contract for endpoint discovery.\n"

    @app.get("/healthz")
    async def health():
        return {"ok": True, "slot": "pebble-webhook"}

    @app.get("/contract")
    async def contract(authorization: Annotated[str | None, Header()] = None):
        require(authorization)
        return {
            "version": 1,
            "bridge_url": config.bridge_url,
            "mcp_url": config.mcp_url,
            "http_events": "/webhook",
            "websocket_events": "/ws/events",
            "authentication_required": bool(config.token),
        }

    @app.get("/targets")
    async def targets(request: Request, authorization: Annotated[str | None, Header()] = None):
        require(authorization)
        try:
            response = await request.app.state.client.get(f"{config.bridge_url.rstrip('/')}/api/targets")
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(502, "Bridge target discovery failed") from exc

    @app.post("/webhook")
    async def webhook(event: Event, request: Request, authorization: Annotated[str | None, Header()] = None):
        require(authorization)
        return await dispatch(request.app.state.client, event)

    @app.websocket("/ws/events")
    async def websocket(socket: WebSocket):
        origin = socket.headers.get("origin")
        if origin is not None:
            # WebSocket browsers do not run a CORS preflight. This local endpoint
            # accepts the same host only; trusted CLI clients may omit Origin.
            scheme = "https" if socket.url.scheme == "wss" else "http"
            if origin != f"{scheme}://{socket.headers.get('host')}":
                await socket.close(code=1008)
                return
        if not authorized(socket.headers.get("authorization")):
            await socket.close(code=1008)
            return
        await socket.accept()
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                raw = message.get("text")
                if raw is None:
                    await socket.close(code=1003)
                    return
                if len(raw.encode()) > 8192:
                    await socket.close(code=1009)
                    return
                try:
                    event = Event.model_validate_json(raw)
                except ValidationError:
                    await socket.send_json({"ok": False, "status": 422, "error": "Invalid event"})
                    continue
                try:
                    await socket.send_json(await dispatch(socket.app.state.client, event))
                except HTTPException as exc:
                    await socket.send_json({"id": event.id, "ok": False, "status": exc.status_code, "error": exc.detail})
        except WebSocketDisconnect:
            pass

    return app


app = create_app()
