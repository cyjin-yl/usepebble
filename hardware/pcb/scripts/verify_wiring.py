#!/usr/bin/env python3
"""Check Pebble's critical connectivity independently of schematic/PCB parity."""

import argparse
from pathlib import Path
import xml.etree.ElementTree as ET


def wiring(source: Path) -> dict[tuple[str, str], str]:
    pins = {}
    for net in ET.parse(source).findall('./nets/net'):
        for node in net.findall('node'):
            key = (node.attrib['ref'], node.attrib['pin'])
            if key in pins:
                raise ValueError(f'{key} appears on multiple nets')
            pins[key] = net.attrib['name']
    return pins


def check(source: Path) -> None:
    nodes = wiring(source)

    def same(*items):
        nets = [nodes.get(tuple(p.split(':'))) for p in items]
        if nets[0] is None or nets[0].startswith('unconnected-') or len(set(nets)) != 1:
            raise ValueError(f'Expected connected pins {items}, found {nets}')
        return nets[0]

    def isolated(*nets):
        if len(set(nets)) != len(nets):
            raise ValueError(f'Expected independent nets, found {nets}')

    ground = same('U1:1', 'U2:3', 'U3:8', 'U3:17', 'J1:A1', 'J2:3', 'J3:1', 'J4:1')
    power = same('U1:3', 'U4:7', 'U4:8', 'J3:2', 'R8:1', 'R9:1')
    vbatt = same('J2:1', 'U3:2', 'U3:3', 'R18:1')
    bucket = same('U3:10', 'U3:11', 'U4:12', 'U4:13')
    usb5 = same('J1:A4', 'J1:B9', 'F1:1')
    dock5 = same('J4:2', 'F2:1')
    charger = same('D1:1', 'D2:1', 'U3:13')
    isolated(ground, power, vbatt, bucket, usb5, dock5, charger)
    isolated(same('F1:2', 'D1:2'), same('F2:2', 'D2:2'), charger, vbatt, dock5, usb5)
    same('J2:2', 'U3:1')
    same('U1:5', 'R18:2', 'R19:1')
    same('U1:6', 'SW1:1', 'R10:2')
    same('SW1:2', 'R19:2', 'J4:1')
    same('U1:19', 'U3:6', 'R15:1')
    same('U1:21', 'U3:5', 'R16:1')
    same('U1:20', 'Q1:3', 'R5:2')
    cc1 = same('J1:A5', 'R1:1')
    cc2 = same('J1:B5', 'R2:1')
    same('J1:A1', 'R1:2', 'R2:2')
    usb_dp = same('J1:A6', 'J1:B6', 'U2:1', 'R4:1')
    usb_dm = same('J1:A7', 'J1:B7', 'U2:2', 'R3:1')
    esp_dp = same('U1:24', 'R4:2')
    esp_dm = same('U1:23', 'R3:2')
    isolated(cc1, cc2, usb_dp, usb_dm, esp_dm, esp_dp, ground, power, usb5, dock5)
    sda = same('U1:16', 'J3:4', 'J4:3', 'R8:2')
    scl = same('U1:17', 'J3:3', 'J4:4', 'R9:2')
    wake = same('U1:18', 'J4:5')
    isolated(sda, scl, wake, ground, power, dock5, usb5)
    branches = []
    for i in range(1, 5):
        mcu, load, buf = f'U{i}00', f'U{i}01', f'U{i}02'
        branches.append(same(f'U1:{7+i}', f'{load}:3', f'R{i}01:1'))
        branches.append(same(f'U1:{11+i}', f'{buf}:2', f'R{i}02:1'))
        branches.append(same(f'{mcu}:5', f'{load}:6', f'{buf}:5', f'J{i}00:2'))
        branches.append(same(f'{mcu}:6', f'{buf}:4'))
        same('U1:3', f'{load}:1', f'R{i}02:2')
        same('U1:1', f'{load}:2', f'{buf}:1', f'{buf}:3', f'{mcu}:29', f'R{i}01:2')
        same(f'{mcu}:18', f'Y{i}00:3', f'C{i}05:1')
        same(f'{mcu}:19', f'Y{i}00:1', f'C{i}04:1')
        same(f'{mcu}:21', f'R{i}04:1')
        same(f'R{i}04:2', f'J{i}01:1')
    isolated(*branches, ground, power, vbatt, bucket, sda, scl, wake, usb_dp, usb_dm)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('netlist', type=Path)
    args = parser.parse_args()
    try:
        check(args.netlist)
    except (ValueError, OSError, ET.ParseError) as error:
        print(f'Wiring check failed: {error}')
        return 5
    print('Wiring check: four independent radio rails, enables and UARTs; USB/charge isolation; OLED and dock mappings pass')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
