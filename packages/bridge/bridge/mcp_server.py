"""Official MCP SDK tools for the Pebble target service."""

from asyncio import to_thread
from typing import Any

from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings

from .actions import ACTION_ADAPTER, Coordinate, Delta, KeyName, Slot, Text
from .network import transport_security
from .targets import TargetService


def create_mcp(service: TargetService, security: TransportSecuritySettings | None = None) -> FastMCP:
    mcp = FastMCP(
        "Pebble",
        instructions="List targets, choose a target ID, capture its PNG, and send inputs to that target. "
        "Absolute HID coordinates are integers from 0 to 32767, not screen pixels.",
        host="127.0.0.1",
        streamable_http_path="/mcp",
        sse_path="/sse",
        message_path="/messages/",
        stateless_http=True,
        json_response=True,
        transport_security=security if security is not None else transport_security(),
    )

    async def apply(target_id: str, action: str, **arguments) -> dict[str, Any]:
        body = ACTION_ADAPTER.validate_python({"action": action, **arguments})
        return await to_thread(service.action, target_id, body)

    @mcp.tool()
    async def list_targets() -> dict[str, Any]:
        """List the target IDs, display dimensions and currently selected target."""
        return await to_thread(service.list_targets)

    @mcp.tool()
    async def switch_target(target_id: str) -> dict[str, Any]:
        """Select the active target. Other tools still require an explicit target ID."""
        return await to_thread(service.switch, target_id)

    @mcp.tool()
    async def capture_frame(target_id: str) -> Image:
        """Capture the current display PNG for the given target."""
        return Image(data=await to_thread(service.frame, target_id), format="png")

    @mcp.tool()
    async def tap_absolute(target_id: str, x: Coordinate, y: Coordinate) -> dict[str, Any]:
        """Tap normalized HID coordinates, with (0, 0) at the top left and (32767, 32767) at the bottom right."""
        return await apply(target_id, "tap_absolute", x=x, y=y)

    @mcp.tool()
    async def move_relative(target_id: str, dx: Delta, dy: Delta) -> dict[str, Any]:
        """Move the target's mouse by signed relative deltas."""
        return await apply(target_id, "move_relative", dx=dx, dy=dy)

    @mcp.tool()
    async def type_text(target_id: str, text: Text) -> dict[str, Any]:
        """Type text on the target. Real HID uses US-layout printable ASCII, newline and tab."""
        return await apply(target_id, "type_text", text=text)

    @mcp.tool()
    async def press_key(target_id: str, key: KeyName) -> dict[str, Any]:
        """Press and release one key or chord, e.g. Enter or Ctrl+Shift+A."""
        return await apply(target_id, "press_key", key=key)

    @mcp.tool()
    async def start_pairing(target_id: str) -> dict[str, Any]:
        """Open a Bluetooth pairing window on the configured target's UART."""
        return await apply(target_id, "start_pairing")

    @mcp.tool()
    async def clear_pairings(target_id: str) -> dict[str, Any]:
        """Clear all Bluetooth pairings on the configured target's UART."""
        return await apply(target_id, "clear_pairings")

    @mcp.tool()
    async def select_slot(target_id: str, slot: Slot) -> dict[str, Any]:
        """Request Bluetooth slot 0–255 on the target's UART without modifying the target configuration."""
        return await apply(target_id, "select_slot", slot=slot)

    return mcp
