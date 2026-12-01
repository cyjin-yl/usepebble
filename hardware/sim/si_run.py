#!/usr/bin/env python3
"""Run the four checked Pebble SI decks and regenerate the annotated figures and metrics."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt
import numpy as np

# The co-located modules are also used without the full simulation by CAD readers.
sys.dont_write_bytecode = True
from si_geometry import PCB, XML, extract
from si_models import UART_CASES, USB_CASES, adc_decks, uart_deck, usb_deck

HERE = Path(__file__).resolve().parent
RUNS = {'si_usb': 140e-9, 'si_uart_edge': 55e-9, 'si_uart_frame': 88e-6,
        'si_adc': 0.240, 'si_adc_aperture': 5e-6, 'si_adc_burst': 0.05}
COLORS = ['#bc482b', '#2469a0', '#238574', '#7953a3', '#64748b', '#a67709']


def read_wave(dir_, name):
    with (dir_ / f'{name}.dat').open() as f:
        columns = f.readline().lower().split()
        a = np.loadtxt(f, ndmin=2)
    if a.shape[1] != len(columns) or not np.isfinite(a).all():
        raise ValueError(f'{name}: invalid numeric waveform or columns')
    t = a[:, 0]
    if len(t) < 2 or np.any(np.diff(t) <= 0) or not np.isclose(t[0], 0, atol=1e-20) or not np.isclose(t[-1], RUNS[name], rtol=1e-7, atol=0):
        raise ValueError(f'{name}: analysis ended at {t[-1]}, expected {RUNS[name]}')
    print(f'  {name}: {len(t):,} points, stop {t[-1]:g} s', flush=True)
    return t, dict(zip(columns[1:], a[:, 1:].T))


def crossing(t, y, level, start, end, rising=True):
    left, right = y[:-1], y[1:]
    edges = (left < level) & (right >= level) if rising else (left > level) & (right <= level)
    hits = np.flatnonzero(edges & (t[1:] >= start) & (t[:-1] < end))
    if not len(hits):
        raise ValueError(f'missing {"rising" if rising else "falling"} {level:g} V crossing')
    i = hits[0]
    return float(t[i] + (t[i+1] - t[i]) * (level - y[i]) / (y[i+1] - y[i]))


def at(t, y, value):
    return float(np.interp(value, t, y))


def fig_setup(size, title, caption):
    fig = plt.figure(figsize=size, layout='constrained')
    fig.suptitle(f'{title}\n{caption}', size=14, weight='semibold')
    return fig


def save(fig, figdir, name):
    fig.savefig(figdir / f'{name}.png', dpi=150)
    plt.close(fig)


def plot_usb(wave, out):
    t, v = wave
    fig = fig_setup((11, 7.0), 'Pebble USB full-speed: device-transmit edge / reflections',
                    'ngspice sensitivity | 1 m cable · 12 Mbit/s · not a USB eye/compliance test')
    a, b = fig.subplots(2, 1)
    metrics = {}
    show = {'stocka': ('Routed A, 45 Ω/leg trunk assumption', 0), 'stockb': ('Routed B, 45 Ω/leg trunk assumption', 3),
            'route': ('Idealized 90 Ω including fanout, 22 Ω', 1), 'route27': ('Idealized 90 Ω including fanout, 27 Ω', 2)}
    for name in USB_CASES:
        p = v[f'v({name}_dp)']
        m = v[f'v({name}_dm)']
        orient = USB_CASES[name][1].lower()
        diff = p - m
        conn = v[f'v({name}_dp{orient})'] - v[f'v({name}_dm{orient})']
        j, k = at(t, diff, 10e-9), at(t, diff, 94e-9)
        swing = j-k
        fall = crossing(t, diff, k+0.1*swing, 15e-9, 42e-9, False) - crossing(t, diff, k+0.9*swing, 15e-9, 42e-9, False)
        rise = crossing(t, diff, k+0.9*swing, 98e-9, 126e-9) - crossing(t, diff, k+0.1*swing, 98e-9, 126e-9)
        early = (t >= 15e-9) & (t < 94e-9)
        late = t >= 103e-9
        excess = max(0, k-float(diff[early].min()), float(diff[late].max())-j)
        last = t[(t >= 20e-9) & (t < 94e-9) & (np.abs(diff-k) > .02*swing)]
        metrics[name] = {'host_diff_excess_mV': excess*1e3,
                         'host_low_undershoot_mV': max(0, -float(min(p.min(), m.min())))*1e3,
                         'host_high_overshoot_mV': max(0, float(max(p.max(), m.max()))-3.3)*1e3,
                         'host_fall_ns': fall*1e9, 'host_rise_ns': rise*1e9,
                         'host_settle_ns_after_launch_start': float(last[-1]-15e-9)*1e9}
        if name in show:
            label, color = show[name]
            a.plot(t*1e9, diff, color=COLORS[color], label=label, lw=1.65)
            b.plot(t*1e9, (conn-k)*1e3, color=COLORS[color], lw=1.65)
    caption = 'Host differential excess / fall: ' + '  |  '.join(
        f'{short} {metrics[name]["host_diff_excess_mV"]:.0f} mV / {metrics[name]["host_fall_ns"]:.2f} ns'
        for name, short in [('stocka', 'A'), ('stockb', 'B'), ('route', '90Ω/22Ω'), ('route27', '90Ω/27Ω')])
    a.set(xlim=(13, 45), ylabel='Host D+ − D− (V)', xlabel=f'Time (ns)\n{caption}')
    a.legend(loc='upper right', ncol=2, fontsize=8.5)
    b.axhline(0, color='.65', lw=.8)
    b.set(xlim=(19, 60), ylim=(-340, 760), ylabel='J1 residual from settled K (mV)', xlabel='Time (ns)')
    b.text(.98, .92, 'Routed A trunk impedance sweep (35 / 45 / 55 Ω per leg): host differential excess '
           + ' / '.join(f'{metrics[k]["host_diff_excess_mV"]:.0f}' for k in ('stock55', 'stocka', 'stock95')) + ' mV',
           ha='right', va='top', transform=b.transAxes, fontsize=9)
    save(fig, out, 'si_usb')
    return metrics


def plot_uart(edge, frame, out):
    t, v = edge
    tf, vf = frame
    fig = fig_setup((12, 8), 'Pebble UART: edge, bit timing, return-path sensitivity',
                    'ESP TX → buffer → CH582F UART1 RX · coupling is an assumed stress case')
    (a, b), (c, d) = fig.subplots(2, 2)
    metrics = {'frames': {}, 'coupling': {}, 'off': {}}
    bits = np.array([0, 1, 0, 1, 0, 1, 0, 1, 0, 1], dtype=bool)
    for name, (channel, baud) in UART_CASES.items():
        y = v[f'v({name}_rx)']
        fall = crossing(t, y, .33, 10e-9, 45e-9, False) - crossing(t, y, 2.97, 10e-9, 45e-9, False)
        delay = crossing(t, y, 1.65, 10e-9, 45e-9, False) - crossing(t, v[f'v({name}_tx)'], 1.65, 10e-9, 45e-9, False)
        sample_t = 10e-9 + (np.arange(10)+.5) / baud
        samples = np.interp(sample_t, tf, vf[f'v({name}_rx)'])
        margin = float(min((samples[bits]-2).min(), (.9-samples[~bits]).min()))
        if margin <= 0:
            raise ValueError(f'{name}: CH582F RX does not satisfy modeled logic at bit centers')
        metrics['frames'][name] = {'channel': channel, 'baud': baud, 'rx_fall_ns': fall*1e9,
                                    'tx_to_rx_50pct_ns': delay*1e9, 'bit_samples_ok': 10,
                                    'bit_center_min_logic_margin_V': margin}
        if name in ('ch3', 'ch4', 'plane'):
            ix = ('ch3', 'plane', 'ch4').index(name)
            a.plot(t*1e9, y, c=COLORS[ix], linestyle='--' if name == 'plane' else '-',
                   label=f'{"CH3 continuous" if name == "plane" else f"CH{channel} as routed"}: {fall*1e9:.2f} ns')
        if name in ('ch3', 'split'):
            ax = c if name == 'ch3' else d
            # The simulator still sees analog edges; this plot displays the whole frame.
            x = (tf-10e-9) * baud
            keep = x < 10.1
            ax.plot(x[keep], vf[f'v({name}_rx)'][keep], color=COLORS[1], lw=1.6)
            ax.scatter(np.arange(10)+.5, samples, zorder=4, color=COLORS[0], s=16)
            for lim in (.9, 2.0):
                ax.axhline(lim, color='.55', ls='--', lw=.75)
            ax.set(title=f'CH3  •  {baud/1e3:g} kbit/s  •  0x55 (8N1)', xlim=(-.07, 10), ylim=(-.2, 3.65),
                   xticks=np.arange(10)+.5, xticklabels=['Start', 'b0', 'b1', 'b2', 'b3', 'b4', 'b5', 'b6', 'b7', 'Stop'],
                   ylabel='CH582F RX (V)')
            ax.text(.02, .51, f'10/10 bit centers valid · worst logic margin {margin:.2f} V',
                    transform=ax.transAxes, fontsize=9)
    a.set(title='Driven falling edge: 90–10% at PA8', xlim=(9.5, 19), xlabel='Time (ns)', ylabel='CH582F RX (V)')
    a.legend(fontsize=8.6)
    for name, color in [('split', 0), ('plane', 1)]:
        aa, yy, gg = (v[f'v(xt_{name}_{n})'] for n in ('am', 'ym', 'gnd'))
        droop = float((3.3-aa.min())*1e3)
        metrics['coupling'][name] = {'parked_input_droop_mV': droop,
                                    'parked_rx_abs_bump_mV': float(np.max(np.abs(yy-3.3))*1e3),
                                    'ground_bounce_abs_mV': float(np.max(np.abs(gg))*1e3)}
        b.plot(t*1e9, (aa-3.3)*1e3, c=COLORS[color], label=f'{name.capitalize()}: {droop:.0f} mV low excursion')
    b.axhline(0, color='.55', lw=.75)
    b.set(title='CH3 parked high-Z: aggressor edge sensitivity', xlim=(7, 50), xlabel='Time (ns)',
          ylabel='Buffer A − local ground, deviation (mV)')
    b.legend(fontsize=8.6, loc='lower right')
    for name in ('zero', 'lo', 'hi'):
        metrics['off'][name] = {'input_idle_V': float(v[f'v(off_{name}_in)'][0]),
                                'assumed_rail_backfeed_uA': float(v[f'i(voff_{name}_rail)'][0])*1e6}
    b.set_xlabel(f'Time (ns)\nOff-rail bound: {metrics["off"]["hi"]["assumed_rail_backfeed_uA"]:.0f} µA → parked A '
                 f'{metrics["off"]["hi"]["input_idle_V"]:.2f} V')
    save(fig, out, 'si_uart')
    return metrics


def plot_adc(startup, aperture, burst, out):
    t, v = startup
    ta, va = aperture
    tb, vb = burst
    fig = fig_setup((11, 8), 'Pebble battery ADC: settling, input bias and sampling load',
                    '330 kΩ / 220 kΩ + 100 nF as wired · generic charge-bucket ADC, not a silicon model')
    a = fig.add_gridspec(2, 2, height_ratios=(1.18, 1))
    top = fig.add_subplot(a[0, :])
    b = fig.add_subplot(a[1, 0])
    c = fig.add_subplot(a[1, 1])
    metrics = {'divider': {}, 'sampling': {}}
    for name, bias_ua, color in [('nom', 0, 1), ('lo', .1, 5), ('hi', 1, 0), ('src', -1, 2)]:
        y = v[f'v({name})']
        target = 1.68 - bias_ua * .132
        if name != 'lo':
            top.plot(t*1e3, y, color=COLORS[color], label=f'{bias_ua:+g} µA into ADC input')
        settle = crossing(t, y, target*.99, 2e-6, .12) - 2e-6
        metrics['divider'][name] = {'net_bias_uA': bias_ua, 'startup_settle_1pct_ms': settle*1e3,
                                   'adc_at_4p2V_119ms_V': at(t, y, .119),
                                   'pack_current_at_4p2V_119ms_uA': (4.2-at(t, y, .119))/330e3*1e6,
                                   'dc_adc_V': target}
    down = crossing(t, v['v(nom)'], 1.2 + .01*(1.68-1.2), .12, .24, False) - .120001
    metrics['pack_step_1pct_ms'] = down*1e3
    top.axvline(70, lw=1, color='.55', ls=':')
    top.axvline(120, lw=1, color='.55', ls=':')
    top.set(xlim=(0, 230), ylim=(0, 1.97), ylabel='GPIO1 voltage (V)', xlabel='Time (ms)')
    top.legend(ncol=3, loc='lower center', fontsize=9)
    top.text(.31, .18, f'1% startup: {metrics["divider"]["nom"]["startup_settle_1pct_ms"]:.1f} ms\n'
             f'70 ms: {at(t, v["v(nom)"], .07):.3f} V', fontsize=9.5, transform=top.transAxes)
    top.text(.98, .12, f'4.2 → 3.0 V step at 120 ms\n1% of step: {down*1e3:.1f} ms', ha='right',
             fontsize=9.5, transform=top.transAxes)
    for name, cap, period, color in [('nom', 5, 1000, 1), ('wide', 20, 1000, 2), ('fast', 20, 10, 0)]:
        val = va[f'v({name}sample)']
        y = vb[f'v({name})']
        sample_end = at(ta, val, 2.99e-6)
        burst_deficit = 1.68 - at(tb, y, .049994)
        first = (ta >= 1e-6) & (ta <= 3e-6)
        acq_ns = (crossing(ta, val, .99*1.68, 1e-6, 3e-6)-1e-6)*1e9
        metrics['sampling'][name] = {'sample_cap_pF': cap, 'interval_us': period,
                                      'first_sample_settle_1pct_ns': acq_ns,
                                      'first_sample_error_mV': (1.68-sample_end)*1e3,
                                      'late_burst_node_deficit_mV': burst_deficit*1e3}
        if name != 'fast':
            b.plot((ta[first]-1e-6)*1e9, val[first], color=COLORS[color],
                   label=f'{cap} pF: 1% at {acq_ns:.0f} ns; {(1.68-sample_end)*1e3:.2f} mV end error')
        # Decimate for plotting only; metrics use the full waveform.
        c.plot(tb[::50]*1e3, (1.68-y[::50])*1e3, color=COLORS[color],
               label=f'{cap} pF @ {1000/period:g} kS/s: {burst_deficit*1e3:.2f} mV')
    b.axhline(1.68, lw=1, color='.5', ls=':')
    b.set(title='First 2 µs acquisition (first 120 ns shown)', xlim=(0, 120), ylim=(0, 1.79),
          xlabel='Time after switch command (ns)', ylabel='Sample capacitor (V)')
    b.legend(fontsize=8.4, loc='lower right')
    c.set(title='Repeated acquisitions: divider droop', xlim=(0, 50), xlabel='Burst duration (ms)', ylabel='Deficit from 1.680 V (mV)')
    c.legend(fontsize=8.4, loc='lower right')
    save(fig, out, 'si_adc')
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=HERE, help='deck, figure and metrics output directory')
    out = parser.parse_args().out
    plt.rcParams.update({'axes.grid': True, 'grid.alpha': .22, 'font.size': 10,
                         'axes.spines.right': False, 'axes.spines.top': False, 'figure.facecolor': 'white'})
    board, usb, uart, adc = extract()
    decks = {'si_usb': usb_deck(board, usb), 'si_uart': uart_deck(board, uart), **adc_decks()}
    version = subprocess.check_output(['ngspice', '--version'], text=True)
    version = next(line.strip('* ') for line in version.splitlines() if 'Circuit level' in line)
    metrics = {'ngspice': version,
               'pcb_sha256': hashlib.sha256(PCB.read_bytes()).hexdigest(),
               'xml_sha256': hashlib.sha256(XML.read_bytes()).hexdigest(),
               'geometry': {'usb': {k: {'esp': board.geometry(v['esp']),
                                        **{p: board.geometry(r) for p, r in v['routes'].items()}}
                                    for k, v in usb.items()},
                            'uart': {k: {**{p: board.geometry(r) for p, r in ts.items()}, 'rx': board.geometry(rx)}
                                     for k, (ts, rx) in uart.items()},
                            'adc': {p: board.geometry(r) for p, r in adc.items()}}}
    with TemporaryDirectory(prefix='pebble-si-') as tmp:
        d = Path(tmp)
        waves = {}
        for name, text in decks.items():
            filename = f'{name}.cir'
            (d / filename).write_text(text)
            print(f'ngspice -b {filename}', flush=True)
            r = subprocess.run(['ngspice', '-b', filename], cwd=d, capture_output=True, text=True)
            if r.returncode or re.search(r'(?i)timestep too small|aborted|(?:\berror|fatal):', r.stderr+'\n'+r.stdout):
                raise RuntimeError(f'{filename}: ngspice exit {r.returncode}\n{r.stderr}\n{r.stdout[-2000:]}')
        for name in RUNS:
            waves[name] = read_wave(d, name)
        metrics['usb'] = plot_usb(waves['si_usb'], d)
        metrics['uart'] = plot_uart(waves['si_uart_edge'], waves['si_uart_frame'], d)
        metrics['adc'] = plot_adc(waves['si_adc'], waves['si_adc_aperture'], waves['si_adc_burst'], d)
        out.mkdir(parents=True, exist_ok=True)
        for filename in [*(f'{name}.cir' for name in decks), 'si_usb.png', 'si_uart.png', 'si_adc.png']:
            (out / filename).write_bytes((d / filename).read_bytes())
    (out / 'si_metrics.json').write_text(json.dumps(metrics, indent=2, allow_nan=False) + '\n')
    (out / 'signal-results.md').write_text(report(metrics), encoding='utf-8')
    print('Wrote 4 decks, 3 PNGs and si_metrics.json.')


def report(metrics):
    text = '# Pebble routed-board signal model\n\n'
    text += f"Generated by `si_run.py` with **{metrics['ngspice']}**. PCB SHA-256 `{metrics['pcb_sha256']}`.\n\n"
    text += 'The decks are regenerated from the current PCB and netlist. These are circuit sensitivities, not USB certification or field-extracted impedances. [Numerical results](si_metrics.json) include all geometry and the netlist hash.\n\n'
    text += '## USB geometry and edges\n\n| Path | Length (mm) | Vias | F.Cu over L2 GND (mm) |\n| --- | ---: | ---: | ---: |\n'
    for sign, paths in metrics['geometry']['usb'].items():
        for endpoint, geometry in paths.items():
            text += f"| {sign} → {endpoint} | {geometry['mm']:.3f} | {geometry['via_transitions']} | {geometry['top_over_l2_gnd_mm']:.3f} |\n"
    text += '\nThe connector trunks are now on F.Cu, with 0.28 mm traces and 0.18 mm edge gap in the coupled sections. Both Type-C orientations are length-tuned; see the board contract for the full source-to-contact skew, including series-resistor launch paths. The 45 Ω/leg trunk value is an assumed odd-mode value, swept 35–55 Ω; narrow launches/taps use 65 Ω. The idealized comparison assigns 45 Ω to every section without claiming that the current fanout realizes it.\n\n'
    text += '| Case | Differential excess (mV) | Fall (ns) | Settle (ns) |\n| --- | ---: | ---: | ---: |\n'
    for name, result in metrics['usb'].items():
        text += f"| {USB_CASES[name][0]} | {result['host_diff_excess_mV']:.2f} | {result['host_fall_ns']:.3f} | {result['host_settle_ns_after_launch_start']:.3f} |\n"
    text += '\n![USB model](si_usb.png)\n\nThe source is an assumed 18 Ω driver with 3 pF package load, populated 22 Ω series resistors (27 Ω is sensitivity only), a 1 m/5 ns cable, 15 kΩ and 10 pF host loads, 1.5 pF typical ESD capacitance and a 5 ns source ramp. Coupled-line impedances, ESP drive behavior, full-speed bus states, connector discontinuities and loss require measurement; changing a resistor is not authorized by these proxy results. [Espressif USB layout guidance](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/pcb-layout-design.html#usb) specifies continuous reference and 90 Ω ±10%; [TI ESD data](https://www.ti.com/lit/ds/symlink/tpd2e2u06.pdf) supplies the capacitance reference.\n\n'
    text += '## UART and powered-off behavior\n\n![UART model](si_uart.png)\n\n'
    text += 'All four branches run the 0x55/8N1 fixture at 115200 baud, with a separate 1 Mbit/s stress comparison. Input/output thresholds, fixed 47 kΩ pull-ups, buffer/load capacitances and powered-off leakage are explicit in `si_models.py`. The split/continuous comparison injects assumed coupling/return inductance; it does not derive a crosstalk guarantee from a plane label. Ioff applies at VCC=0; partially powered rails remain outside this model. [SN74LVC1G125 data](https://www.ti.com/lit/ds/symlink/sn74lvc1g125.pdf).\n\n'
    text += '## ADC settling and sampling\n\n![ADC model](si_adc.png)\n\n'
    text += f"The checked divider is 330 kΩ / 220 kΩ with 100 nF. Nominal startup settles to 1% in {metrics['adc']['divider']['nom']['startup_settle_1pct_ms']:.3f} ms. The 5/20 pF sample bucket, 2 µs aperture, reset-to-zero and 1/100 kS/s cadence are explicit sensitivity assumptions, not an ESP32 ADC model. Calibrate against measured battery voltage and actual ADC attenuation/cadence.\n"
    return text


if __name__ == '__main__':
    main()
