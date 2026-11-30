"""Restrict Host and browser Origin headers on the local bridge."""

import os

from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send


DEFAULT_HOSTS = ("localhost", "127.0.0.1", "[::1]", "kvm-bridge")


def transport_security() -> TransportSecuritySettings:
    hosts = list(DEFAULT_HOSTS)
    hosts.extend(part.strip() for part in os.getenv("AIRKVM_ALLOWED_HOSTS", "").split(",") if part.strip())
    origins = [f"{scheme}://{host}{port}" for scheme in ("http", "https") for host in DEFAULT_HOSTS for port in ("", ":*")]
    origins.extend(part.strip() for part in os.getenv("AIRKVM_ALLOWED_ORIGINS", "").split(",") if part.strip())
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[pattern for host in hosts for pattern in (host, f"{host}:*")],
        allowed_origins=origins,
    )


class LocalNetworkMiddleware:
    def __init__(self, app: ASGIApp, security: TransportSecuritySettings):
        self.app = app
        self.security = TransportSecurityMiddleware(security)

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] in {"http", "websocket"}:
            rejected = await self.security.validate_request(HTTPConnection(scope))
            if rejected is not None:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await rejected(scope, receive, send)
                return
        await self.app(scope, receive, send)
