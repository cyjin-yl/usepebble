#!/usr/bin/env python3
"""Re-run the C fault campaigns and render numerical evidence and a PNG."""
import argparse
from pathlib import Path
import re
import subprocess

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def run(*argv):
    result = subprocess.run(argv, cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True)
    print(result.stdout, end='')
    return result.stdout.rstrip()


def keyvals(log, prefix):
    line, = [line for line in log.splitlines() if line.startswith(prefix)]
    return {key: int(value) for key, value in re.findall(r'(\w+)=(\d+)(?=,?\s|$)', line)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=HERE)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    hid = run('sh', 'hardware/sim/run-hid-faults.sh')
    ch = run('make', '-s', '-C', 'firmware/ch58x-hid', 'test-faults')
    s3 = run('make', '-s', '-C', 'firmware/pebble-s3', 'test')
    results = []
    for label, key in [('HID truncation', 'HID truncation'), ('HID CRC/header bit flip', 'CRC/header bit flip'),
                       ('HID release / enable scheduling', 'serialized release/enable/power-loss')]:
        pairs = re.findall(re.escape(key) + r'=(\d+)/(\d+)', hid)
        if len(pairs) != 4:
            raise ValueError(f'expected four reproducible runs for {key}')
        results.append((label, sum(int(n) for n, _ in pairs), sum(int(n) for _, n in pairs)))
    sweep = keyvals(ch, 'power-cut sweep:')
    random = keyvals(ch, 'random faults:')
    results.extend([('CH flash cut sweep + clean retry', sweep['retries_ok'], sweep['cuts']),
                    ('CH mixed faults + clean retry', random['retries_ok'], random['trials'])])
    for label, prefix in [('S3 OTA upload / storage faults', 'pebble randomized OTA faults:'),
                          ('S3 rapid-reboot / rollback model', 'pebble randomized rapid-reboot model:'),
                          ('S3 boot health and deadlines', 'pebble randomized probation:'),
                          ('S3 PAIR bounce / tick wrap', 'pebble randomized PAIR bounce/wrap:')]:
        count = keyvals(s3, prefix)['count']
        # The C checks abort on the first failing assertion; successful runs
        # count both rejected bad images and accepted good images as assertions.
        results.append((label, count, count))
    if any(passed != total or total <= 0 for _, passed, total in results):
        raise ValueError('one or more fault campaign cases failed')
    if sweep['partial_boots'] or random['partial_boots']:
        raise ValueError('CH582F selected a partial image')

    header = ['# Host fault injection', '',
              'These counts come from executing the actual portable C modules. The fixture simulates UART, rails and flash; no hardware was flashed.', '',
              '| Campaign | Passed | Attempts | Rate |', '| --- | ---: | ---: | ---: |']
    header.extend(f'| {name} | {ok:,} | {total:,} | {ok/total:.2%} |' for name, ok, total in results)
    header += ['', 'A HID send result proves only a local write and drain. The scheduling suite serializes release/enable order as required by the core, injects loss of readiness between route and write, tests button bounce and hold-at-boot suppression, and verifies other channels do not receive the release. It does not test concurrent calls into non-reentrant code or guarantee release on a physical BLE peer.', '',
               'CH recovery means it refused to boot an invalid app. Some cuts leave the old or complete new image usable. Every scenario then uses a complete clean pass, not a statistical assumption that blind retries always get through. The flash model permits torn operations within the requested erase or program unit, not arbitrary damage elsewhere.', '',
               'ESP OTA exercises actual streaming validation with a fake storage adapter; the reboot harness checks the recovery selector and models ESP-IDF OTA state transitions, not execution of the ROM or the IDF flash driver.', '',
               '## Raw deterministic results', '', '```text', hid, ch, s3, '```', '']
    (args.output / 'fault-results.md').write_text('\n'.join(header), encoding='utf-8')

    fig, ax = plt.subplots(figsize=(11.5, 5.6), layout='constrained')
    labels, passed, total = zip(*reversed(results))
    colors = {'HID': '#135c83', 'CH': '#167565', 'S3': '#73539a'}
    bars = ax.barh(labels, passed, color=[colors[name.split()[0]] for name in labels], height=.65)
    ax.set_title('Pebble firmware fault injection (host models)', loc='left', fontweight='bold')
    ax.set_xlabel('Passed / attempted cases  •  hardware not exercised')
    ax.set_xlim(0, max(total) * 1.31)
    ax.bar_label(bars, [f'{p:,}/{n:,} ({p/n:.0%})' for p, n in zip(passed, total)], padding=5, fontsize=10)
    ax.grid(axis='x', alpha=.22)
    ax.set_axisbelow(True)
    ax.spines[['right', 'top']].set_visible(False)
    fig.savefig(args.output / 'firmware-fault-injection.png', dpi=155)
    plt.close(fig)


if __name__ == '__main__':
    main()
