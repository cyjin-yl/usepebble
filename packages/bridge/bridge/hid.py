"""Encode AirKVM UART packets and USB HID reports."""

from binascii import crc_hqx
from dataclasses import dataclass
from struct import pack

MAGIC = b"\xa5\x5a"
VERSION = 1
KEYBOARD = 0x01
RELATIVE = 0x02
ABSOLUTE = 0x03
START_PAIRING = 0x10
CLEAR_PAIRINGS = 0x11
SELECT_SLOT = 0x12


def packet(op: int, payload: bytes = b"") -> bytes:
    body = pack("<BBH", VERSION, op, len(payload)) + payload
    return MAGIC + body + pack("<H", crc_hqx(body, 0xFFFF))


def keyboard_report(modifiers: int = 0, usage: int = 0) -> bytes:
    return packet(KEYBOARD, bytes([modifiers, 0, usage, 0, 0, 0, 0, 0]))


def mouse_report(buttons: int, dx: int, dy: int, wheel: int) -> bytes:
    return packet(RELATIVE, pack("<Bbbb", buttons, dx, dy, wheel))


def relative_reports(dx: int, dy: int) -> list[bytes]:
    reports = []
    while dx or dy or not reports:
        x, y = (max(-128, min(127, delta)) for delta in (dx, dy))
        reports.append(mouse_report(0, x, y, 0))
        dx -= x
        dy -= y
    return reports


def tap_reports(x: int, y: int) -> list[bytes]:
    if not (0 <= x <= 32767 and 0 <= y <= 32767):
        raise ValueError("touch coordinates must be between 0 and 32767")
    return [packet(ABSOLUTE, pack("<BHH", flags, x, y)) for flags in (0x03, 0x00)]


@dataclass(frozen=True)
class Key:
    usage: int
    modifiers: int = 0


_SHIFT = 0x02
_CHARACTERS = {chr(97 + i): Key(4 + i) for i in range(26)}
_CHARACTERS.update({chr(65 + i): Key(4 + i, _SHIFT) for i in range(26)})
for _index, (_plain, _shifted) in enumerate(zip("1234567890", "!@#$%^&*()"), start=0x1E):
    _CHARACTERS[_plain] = Key(_index)
    _CHARACTERS[_shifted] = Key(_index, _SHIFT)
for _usage, _plain, _shifted in [
    (0x2D, "-", "_"), (0x2E, "=", "+"), (0x2F, "[", "{"), (0x30, "]", "}"),
    (0x31, "\\", "|"), (0x33, ";", ":"), (0x34, "'", '"'), (0x35, "`", "~"),
    (0x36, ",", "<"), (0x37, ".", ">"), (0x38, "/", "?"),
]:
    _CHARACTERS[_plain] = Key(_usage)
    _CHARACTERS[_shifted] = Key(_usage, _SHIFT)
_CHARACTERS.update({" ": Key(0x2C), "\n": Key(0x28), "\r": Key(0x28), "\t": Key(0x2B)})

_NAMED = {
    "enter": 0x28, "return": 0x28, "escape": 0x29, "esc": 0x29, "backspace": 0x2A,
    "tab": 0x2B, "space": 0x2C, "spacebar": 0x2C, "capslock": 0x39,
    "printscreen": 0x46, "scrolllock": 0x47, "pause": 0x48, "insert": 0x49,
    "home": 0x4A, "pageup": 0x4B, "delete": 0x4C, "del": 0x4C, "end": 0x4D,
    "pagedown": 0x4E, "right": 0x4F, "arrowright": 0x4F, "left": 0x50,
    "arrowleft": 0x50, "down": 0x51, "arrowdown": 0x51, "up": 0x52, "arrowup": 0x52,
    **{f"f{i}": 0x39 + i for i in range(1, 13)},
}
_MODIFIERS = {
    "ctrl": 0x01, "control": 0x01, "leftctrl": 0x01, "controlleft": 0x01,
    "shift": 0x02, "leftshift": 0x02, "shiftleft": 0x02,
    "alt": 0x04, "option": 0x04, "leftalt": 0x04, "altleft": 0x04,
    "meta": 0x08, "super": 0x08, "cmd": 0x08, "command": 0x08, "win": 0x08,
    "metaleft": 0x08, "rightctrl": 0x10, "controlright": 0x10,
    "rightshift": 0x20, "shiftright": 0x20, "rightalt": 0x40, "altright": 0x40,
    "altgraph": 0x40, "rightmeta": 0x80, "metaright": 0x80,
}


def parse_key(value: str) -> Key:
    if value in _CHARACTERS:
        return _CHARACTERS[value]
    value = value.strip()
    parts = [part.strip() for part in value.split("+")]
    modifiers = usage = 0
    for part in parts:
        lowered = part.lower()
        if lowered in _MODIFIERS:
            modifiers |= _MODIFIERS[lowered]
        elif not usage and lowered in _NAMED:
            usage = _NAMED[lowered]
        elif not usage and part in _CHARACTERS:
            key = _CHARACTERS[lowered if len(parts) > 1 and part.isascii() and part.isalpha() else part]
            usage = key.usage
            modifiers |= key.modifiers
        else:
            raise ValueError(f"unsupported key or chord: {value!r}")
    return Key(usage, modifiers)


def key_reports(value: str) -> list[bytes]:
    key = parse_key(value)
    return [keyboard_report(key.modifiers, key.usage), keyboard_report()]


def text_reports(text: str) -> list[bytes]:
    reports = []
    for character in text.replace("\r\n", "\n"):
        key = _CHARACTERS.get(character)
        if key is None:
            raise ValueError(f"US-layout USB HID cannot type U+{ord(character):04X}")
        reports.extend((keyboard_report(key.modifiers, key.usage), keyboard_report()))
    return reports
