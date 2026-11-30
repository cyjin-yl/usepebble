"""Wire-level interoperability with the firmware UART parser."""

from struct import unpack

import pytest

from bridge import hid


def test_firmware_golden_vectors():
    # Byte-for-byte fixtures shared with firmware/ch58x-hid/tests/test_core.c.
    assert hid.keyboard_report(2, 4) == bytes.fromhex("a55a010108000200040000000000899c")
    assert hid.mouse_report(5, -128, 127, -1) == bytes.fromhex("a55a0102040005807fff2791")
    assert hid.tap_reports(32767, 0)[0] == bytes.fromhex("a55a0103050003ff7f0000cb13")
    assert hid.packet(hid.START_PAIRING) == bytes.fromhex("a55a0110000017b1")
    assert hid.packet(hid.CLEAR_PAIRINGS) == bytes.fromhex("a55a011100002786")
    assert hid.packet(hid.SELECT_SLOT, b"\x02") == bytes.fromhex("a55a0112010002e05a")


def test_tap_and_relative_bounds():
    down, up = hid.tap_reports(123, 32000)
    assert unpack("<BHH", down[6:-2]) == (3, 123, 32000)
    assert unpack("<BHH", up[6:-2]) == (0, 123, 32000)
    assert [unpack("<Bbbb", frame[6:-2]) for frame in hid.relative_reports(255, -257)] == [
        (0, 127, -128, 0), (0, 127, -128, 0), (0, 1, -1, 0),
    ]
    with pytest.raises(ValueError):
        hid.tap_reports(-1, 32768)


def test_keyboard_holds_and_releases():
    assert hid.key_reports("Ctrl+Shift+A") == [hid.keyboard_report(3, 4), hid.keyboard_report()]
    assert hid.key_reports("Ctrl+A") == [hid.keyboard_report(1, 4), hid.keyboard_report()]
    assert hid.key_reports("Enter") == [hid.keyboard_report(0, 0x28), hid.keyboard_report()]
    assert hid.key_reports("+")[0] == hid.keyboard_report(2, 0x2E)
    assert hid.text_reports("aA!\r\n") == [
        hid.keyboard_report(0, 4), hid.keyboard_report(), hid.keyboard_report(2, 4), hid.keyboard_report(),
        hid.keyboard_report(2, 0x1E), hid.keyboard_report(), hid.keyboard_report(0, 0x28), hid.keyboard_report(),
    ]
    with pytest.raises(ValueError, match="U\\+00E9"):
        hid.text_reports("abcé")
    with pytest.raises(ValueError, match="unsupported key"):
        hid.key_reports("A+B")
