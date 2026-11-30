"""Restrict Host and browser Origin headers on the local bridge."""

import os
import ipaddress
import re

from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


DEFAULT_HOSTS = ("localhost", "127.0.0.1", "[::1]", "kvm-bridge")


def transport_security() -> TransportSecuritySettings:
    hosts = list(DEFAULT_HOSTS)
    hosts.extend(part.strip() for part in os.getenv("PEBBLE_ALLOWED_HOSTS", "").split(",") if part.strip())
    origins = [f"{scheme}://{host}{port}" for scheme in ("http", "https") for host in DEFAULT_HOSTS for port in ("", ":*")]
    origins.extend(part.strip() for part in os.getenv("PEBBLE_ALLOWED_ORIGINS", "").split(",") if part.strip())
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[pattern for host in hosts for pattern in (host, f"{host}:*")],
        allowed_origins=origins,
    )


class LocalNetworkMiddleware:
    def __init__(self, app: ASGIApp, security: TransportSecuritySettings):
        self.app = app
        self.security = TransportSecurityMiddleware(security)
        self.admin_clients = [ipaddress.ip_network(part.strip(), strict=True)
                              for part in os.getenv("PEBBLE_ADMIN_CLIENTS", "").split(",") if part.strip()]
        if any(network.prefixlen == 0 for network in self.admin_clients):
            raise ValueError("PEBBLE_ADMIN_CLIENTS must name explicit trusted peers or subnets, not /0")
        hosts = [part.strip() for part in os.getenv("PEBBLE_COMPANION_ALLOWED_HOSTS", "").split(",") if part.strip()]
        # This allowlist only expands the authenticated companion mailbox, never
        # the local administration, HID, or MCP routes.
        self.companion_security = TransportSecurityMiddleware(TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[*security.allowed_hosts, *[pattern for host in hosts for pattern in (host, f"{host}:*")]],
            allowed_origins=[],
        ))

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] in {"http", "websocket"}:
            request = HTTPConnection(scope)
            companion = (scope["type"] == "http" and scope.get("method") == "POST" and
                         re.fullmatch(r"/api/companions/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/(?:poll|ack)", scope["path"]) is not None)
            security = self.companion_security if companion else self.security
            rejected = await security.validate_request(request)
            if rejected is None and companion and request.headers.get("origin") is not None:
                rejected = JSONResponse({"detail": "Companion mailbox does not accept browser origins"}, status_code=403)
            if rejected is None and not companion:
                peer = scope.get("client")
                host = peer[0] if peer else ""
                try:
                    address = ipaddress.ip_address(host)
                    local = address.is_loopback or any(address in network for network in self.admin_clients)
                except ValueError:
                    local = host == "testclient"  # Starlette's in-process transport.
                if not local:
                    rejected = JSONResponse({"detail": "Administration and HID routes require a loopback client"}, status_code=403)
            if rejected is not None:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await rejected(scope, receive, send)
                return
        await self.app(scope, receive, send)
