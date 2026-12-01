#!/usr/bin/env python3
"""Run the Pebble A0 power envelope scenarios and write a plot and report."""

import argparse
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from power_contract import check_model_inputs

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).resolve().parent
ATTACH = 1.0  # all times in ms until formatted into SPICE
RF_START, RF_STOP = 28.0, 34.0
END = 45.0
EN_TIMES = {
    "sequential": (15.0, 18.0, 21.0, 24.0),
    "warm simultaneous": (15.0,) * 4,
    "cold simultaneous": (ATTACH,) * 4,
}
# Vector order in the ngspice export, not the schematic net names.
COLUMNS = (
    "ms", "usb", "dock", "in", "vsys", "vbat", "main", "ch1", "ch2", "ch3", "ch4",
    "usb_mA", "dock_mA", "bq_mA", "bat_mA",
)


@dataclass(frozen=True)
class Case:
    name: str
    mode: str = "USB100"
    cell: float = 0.0
    cell_r: float = 0.15
    timing: str = "sequential"
    usb: float = 5.0
    usb_r: float = 0.18  # excludes F1
    dock: float = 0.0
    dock_at: float = ATTACH
    usb_off: float = END + 2.0
    eff: float = 0.88
    vdpm: float = 4.50
    radios: int = 4
    capacitance_scale: float = 1.0


CASES = tuple(
    Case(f"{mode.lower()}-{'pack' if cell else 'bare'}", mode, cell)
    for mode in ("USB100", "USB500", "ILIM", "standby")
    for cell in (0.0, 3.7)
) + (
    Case("battery-only-seq", cell=3.7, usb=0),
    Case("battery-only-warm", cell=3.7, timing="warm simultaneous", usb=0),
    Case("battery-only-cold", cell=3.7, timing="cold simultaneous", usb=0),
    Case("battery-low", cell=3.0, cell_r=0.45, usb=0, eff=0.82),
    Case("battery-full", cell=4.2, usb=0),
    Case("usb500-full-pack", "USB500", cell=4.2),
    Case("usb100-bare-cold", timing="cold simultaneous"),
    Case("weak-usb500-bare", "USB500", usb=4.75, usb_r=0.65),
    Case("weak-usb500-pack", "USB500", cell=3.7, usb=4.75, usb_r=0.65),
    Case("usb500-vdpm-high", "USB500", vdpm=4.63),
    Case("dock500-bare", "USB500", usb=0, dock=5.10),
    Case("usb-dock-handoff", "USB500", cell=3.7, dock=5.10, dock_at=29.0, usb_off=31.0),
)


def pwl(points):
    return "PWL(" + " ".join(f"{t:.6f}m {v:.8g}" for t, v in points) + ")"


def source(value, on=ATTACH, off=END + 2.0):
    return pwl(((0, 0), (on, 0), (on + 0.10, value), (off, value), (off + 0.10, 0)))


def edge(at):
    return pwl(((0, 0), (at, 0), (at + 0.010, 1)))


def make_deck(case, max_step_us):
    if type(case.radios) is not int or not 1 <= case.radios <= 4:
        raise ValueError("physical radio count must be 1..4")
    if not 0.5 <= case.capacitance_scale <= 1:
        raise ValueError("capacitance stress factor must be in [0.5, 1]")
    en1 = edge(13.0) if case.mode in ("USB500", "standby") else "0"
    en2 = {"standby": edge(13.20), "ILIM": edge(13.0)}.get(case.mode, "0")
    lines = [
        f"Pebble A0: {case.name}",
        ".include power.cir",
        ".options method=gear maxord=2 reltol=0.0003 abstol=1n vntol=1u",
        f"VUSB src_usb 0 {source(case.usb, off=case.usb_off)}",
        f"VDOCK src_dock 0 {source(case.dock, on=case.dock_at)}",
        f"RUSB src_usb usb {case.usb_r if case.usb else 1e9:g}",
        "RDOCK src_dock dock " + ("0.08" if case.dock else "1g"),
        "XUSB usb charger_in pebble_input",
        "XDOCK dock charger_in pebble_input",
        f"C5 charger_in 0 {0.75 * case.capacitance_scale:g}u",
        "VBQ charger_in bq_in 0",
        f"VEN1 en1 0 {en1}",
        f"VEN2 en2 0 {en2}",
        f"VBATT batt 0 {source(case.cell)}",
        f"RCELL batt vbat {case.cell_r if case.cell else 1e9:g}",
        f"C6 vbat 0 {7 * case.capacitance_scale:g}u",
        "RADC vbat 0 550k",  # static VBAT_ADC divider, ADC signal not simulated
        f"XU3 bq_in vsys vbat en1 en2 pebble_bq24074 PACK={int(bool(case.cell))} VDPM={case.vdpm}",
        "RVSYS vsys csys 0.015",
        f"CVSYS csys 0 {19 * case.capacitance_scale:g}u",  # C7/C10/C11
        "RVSYS_LEAK vsys 0 100k",
        f"XU4 vsys main pebble_tps63070 EFF={case.eff}",
        "RMAIN main cmain 0.008",
        # Each populated Cx09 contributes an assumed effective 0.7 uF.
        f"CMAIN cmain 0 {(54.9 + 0.7 * case.radios) * case.capacitance_scale:g}u",
        # Vesp encodes requested module current; OLED and control overhead are separate.
        "VESP esp 0 " + pwl(((0, .055), (9.5, .055), (9.55, .085), (11.50, .085),
                             (11.55, .055), (RF_START, .055), (RF_START + .05, .355),
                             (RF_STOP, .355), (RF_STOP + .05, .055))),
        "BHOST main 0 I={0.008*clamp(v(main)/3,0,1)+min(v(esp),0.055)*clamp(v(main)/3,0,1)+max(v(esp)-0.055,0)*clamp((v(main)-2.55)/0.45,0,1)}",
    ]
    for i, at in enumerate(EN_TIMES[case.timing], start=1):
        if i > case.radios:
            # Define the output column for a nonexistent rail only. This 1-ohm
            # numeric reference is not a fitted component or an energized load.
            lines.append(f"RABSENT{i} ch{i} 0 1")
            continue
        # The 25 mA startup and 20 mA TX envelopes include the UART buffer
        # and local pull-up; 9 mA per enabled idle branch.
        boot_end = max(at + 2.8, 8.8)  # cold branch load lasts through nominal rail rise
        lines.extend((
            f"VENCH{i} en{i}r 0 {edge(at)}",
            f"VDRAW{i} draw{i} 0 " + pwl(((0, .025), (boot_end, .025), (boot_end + .05, .009),
                                         (RF_START, .009), (RF_START + .05, .020),
                                         (RF_STOP, .020), (RF_STOP + .05, .009))),
            f"XRAD{i} main ch{i} en{i}r draw{i} pebble_radio CAP_SCALE={case.capacitance_scale:g}",
        ))
    lines.extend((
        ".control",
        "set filetype=ascii",
        "set wr_vecnames",
        "set wr_singlescale",
        "set numdgt=10",
        f"tran {max_step_us:g}u {END:g}m 0 {max_step_us:g}u",
        "wrdata wave.dat v(usb) v(dock) v(charger_in) v(vsys) v(vbat) v(main) v(ch1) v(ch2) v(ch3) v(ch4) i(vusb) i(vdock) i(vbq) i(vbatt)",
        "quit",
        ".endc",
        ".end",
    ))
    return "\n".join(lines) + "\n"


def run(case, root, step):
    work = root / case.name
    work.mkdir()
    shutil.copyfile(HERE / "power.cir", work / "power.cir")
    (work / "case.cir").write_text(make_deck(case, step), encoding="ascii")
    result = subprocess.run(["ngspice", "-b", "case.cir"], cwd=work, capture_output=True, text=True)
    log = result.stdout + result.stderr
    (work / "ngspice.log").write_text(log, encoding="utf-8")
    if result.returncode or re.search(r"(?im)^\s*(error|fatal)\b|timestep too small|simulation\(s\) aborted", log):
        raise RuntimeError(f"{case.name}: ngspice exit {result.returncode}\n{log}")
    values = np.loadtxt(work / "wave.dat", skiprows=1, ndmin=2)
    if values.shape[1] != len(COLUMNS) or not np.all(np.isfinite(values)):
        raise RuntimeError(f"{case.name}: expected {len(COLUMNS)} finite transient columns")
    waves = dict(zip(COLUMNS, values.T, strict=True))
    if np.any(np.diff(waves["ms"]) <= 0) or not np.isclose(waves["ms"][-1], END / 1e3, atol=1e-10):
        raise RuntimeError(f"{case.name}: non-monotone or incomplete transient")
    waves["ms"] *= 1000
    for key in ("usb_mA", "dock_mA", "bat_mA"):
        waves[key] *= -1000  # source-positive is current delivered to board
    waves["bq_mA"] *= 1000
    return waves


def samples(wave, key, start, stop):
    t = wave["ms"]
    v = wave[key]
    return np.r_[np.interp(start, t, v), v[(t > start) & (t < stop)], np.interp(stop, t, v)]


def minimum(wave, key, start, stop):
    return float(np.min(samples(wave, key, start, stop)))


def maximum(wave, key, start, stop):
    return float(np.max(samples(wave, key, start, stop)))


def first_cross(wave, key, level, stop):
    v, t = wave[key], wave["ms"]
    reached = np.flatnonzero((v >= level) & (t < stop))
    if not reached.size:
        return None
    i = reached[0]
    if i == 0:
        return float(t[0])
    return float(np.interp(level, v[i - 1:i + 1], t[i - 1:i + 1]))


def rf_response(wave):
    """Main-rail step metrics; recovery is the first sustained return to ±5 mV."""
    t, v = wave["ms"], wave["main"]
    start, stop, tol = RF_START, RF_STOP + .05, .005
    before = float(np.interp(start - .01, t, v))
    if before < 3.0:
        return None
    droop = 1000 * max(0, before - minimum(wave, "main", start, RF_STOP))
    peak = 1000 * max(0, maximum(wave, "main", RF_STOP, END) - before)
    tp = np.r_[stop, t[(t > stop) & (t < END)], END]
    vp = np.interp(tp, t, v)
    outside = np.flatnonzero(np.abs(vp - before) > tol)
    if not outside.size:
        recover = 0.
    elif outside[-1] == len(tp) - 1:
        recover = None
    else:
        i = outside[-1]
        edge = before + np.copysign(tol, vp[i] - before)
        recover = float(tp[i] + (tp[i + 1] - tp[i]) * (edge - vp[i]) / (vp[i + 1] - vp[i]) - stop)
    return before, droop, peak, recover


def summaries(waves):
    stress_begin, stress_end = RF_START + .05, RF_STOP
    table = {}
    for case in CASES:
        w = waves[case.name]
        ready = first_cross(w, "main", 3.0, 13.0)
        table[case.name] = dict(
            ready_ms=ready - ATTACH if ready is not None else None,
            pre_mode=minimum(w, "main", 12, 13),
            pre_rf=minimum(w, "main", 15.0, RF_START),
            boot=minimum(w, "main", 9.55, 11.50),
            in_v=minimum(w, "in", stress_begin, stress_end),
            vsys=minimum(w, "vsys", stress_begin, stress_end),
            vbat=minimum(w, "vbat", stress_begin, stress_end) if case.cell else None,
            main=minimum(w, "main", stress_begin, stress_end),
            ch=min(minimum(w, f"ch{i}", stress_begin, stress_end) for i in range(1, case.radios + 1)),
            bat=maximum(w, "bat_mA", stress_begin, stress_end) if case.cell else None,
            bq=maximum(w, "bq_mA", stress_begin, stress_end),
            after=minimum(w, "main", 43, END),
        )
    return table


def plot(waves, dest, radios=4):
    fig, axes = plt.subplots(3, 2, figsize=(13.2, 10.5), layout="constrained")
    fig.get_layout_engine().set(rect=(0, .026, 1, .974))
    fig.suptitle("Pebble A0 · power-path transient envelope", fontsize=18, fontweight="bold")
    (bare, pack), (cold, radio), (vsys, amps) = axes
    palette = ("#0072B2", "#D55E00", "#009E73", "#CC79A7")

    def draw(ax, case, key, name, color, style="-"):
        wave = waves[case]
        ax.plot(wave["ms"], wave[key], style, color=color, label=name, linewidth=1.5)

    def setup(ax, title, y, x=(0, END), ylim=None, threshold=None, burst=True):
        ax.set(title=title, xlabel="time (ms)", ylabel=y, xlim=x, ylim=ylim)
        ax.grid(alpha=.2)
        if burst:
            ax.axvspan(RF_START, RF_STOP, color="#D55E00", alpha=.085, linewidth=0)
        if threshold is not None:
            ax.axhline(threshold, color="#444", linewidth=.8, linestyle=":")
        ax.legend(loc="best", fontsize=8, ncol=2, framealpha=.90)

    for col, mode in zip(palette, ("USB100", "USB500", "ILIM", "standby"), strict=True):
        for ax, suffix in ((bare, "bare"), (pack, "pack")):
            draw(ax, f"{mode.lower()}-{suffix}", "main", mode, col)
    for ax, title in ((bare, "3V3 · USB, no battery"), (pack, "3V3 · USB + 3.70 V pack")):
        ax.axvline(13, color="grey", linestyle="--", linewidth=.7)
        setup(ax, title + " (mode at 13 ms)", "3V3 (V)", ylim=(-.08, 3.55), threshold=3.0)

    draw(cold, "battery-only-seq", "main", "Pack · branches off", palette[0])
    draw(cold, "battery-only-cold", "main", f"Pack · {radios} EN high", palette[2], "--")
    draw(cold, "usb100-bare", "main", "USB100 bare · branches off", "#333", ":")
    draw(cold, "usb100-bare-cold", "main", f"USB100 bare · {radios} EN high", palette[1], "--")
    setup(cold, "Cold attach · stages off vs forced simultaneous", "3V3 (V)", x=(0, 13), ylim=(-.08, 3.55), threshold=3.0, burst=False)

    for i, col in enumerate(palette[:radios], start=1):
        draw(radio, "battery-only-seq", f"ch{i}", f"CH{i} seq.", col)
    draw(radio, "battery-only-warm", f"ch{radios}", f"CH{radios} simultaneous", "#333", "--")
    setup(radio, "TPS22918 branch rails · battery only", "CHn_3V3 (V)", x=(14, 28), ylim=(-.08, 3.55), burst=False)

    for case, name, col in zip(("usb100-bare", "usb500-bare", "weak-usb500-pack", "battery-low"),
                               ("USB100 bare", "USB500 bare", "weak USB + pack", "3.00 V pack only"),
                               palette, strict=True):
        draw(vsys, case, "vsys", name, col)
    setup(vsys, "Charger system output during RF stress", "VSYS (V)", x=(26, 37), ylim=(1.55, 4.6))

    for key, name, col in zip(("usb_mA", "dock_mA", "bat_mA"), ("USB", "dock", "battery"), palette, strict=False):
        draw(amps, "usb-dock-handoff", key, name, col)
    amps.axhline(0, color="#555", linewidth=.7, linestyle=":")
    setup(amps, "5.10 V dock starts at 29 ms; USB falls at 31 ms", "delivered current (mA)", x=(26, 37))
    fig.text(.5, .010, "Behavioral simulation, not a vendor switching model or hardware measurement. Shaded: requested overlapping RF load.", ha="center", fontsize=9)
    fig.savefig(dest, dpi=155)
    plt.close(fig)


def make_report(waves, version, step):
    table = summaries(waves)
    txt = f"""# Pebble A0 transient power-path simulation (task 1.1)

[Power-rail plot](power-rail-transient.png) · [ngspice subcircuits](power.cir) · [runner and stimulus](power.py)

This is a **behavioral envelope simulation**, not a vendor macromodel, firmware execution, physical measurement, or qualification. U3 source budget, battery bridging and downstream demand are coupled: the regulator does not have an independent ideal supply. Use 3.0 V for the ESP32-S3-MINI-1 supply floor and 2.3 V for the CH582F floor ([WCH v1.9](https://file.wch.cn/download/file?id=353) table 20-2, non-CH583M). Neither is an actual brownout trip point nor a guarantee of boot, enumeration, or BLE timing. On low rails the shaded TX events show requested loads, not radio operation.

## Measured in ngspice

- `First ≥3 V` is the first 3V3 crossing after the 1.00 ms cold attach, measured before the post-boot mode request. `12–13` is the minimum before that request. `15–28` is the 3V3 minimum while radio enables are applied and loads settle, before RF stress. All columns except those marked mA or ms are in volts.
- `IN` (`CHARGER_IN`), `VSYS`, `VBAT`, `3V3` and `CH min` are minima over the 28.05–34.00 ms full-load window; CH min is the lowest sample across the four switch outputs. `BQ in` and `pack` are maximum delivered currents over that window (positive pack current means discharge). A zero rounded peak does not mean zero leakage; connector inrush is not included in `BQ in`. `43–45` is the minimum 3V3 late in the run, not a guarantee of steady state. A dash indicates absent pack or no crossing before mode command.

| Case | First ≥3 V (ms) | 3V3 12–13 | 3V3 15–28 | IN | VSYS | VBAT | 3V3 | CH min | BQ in (mA) | pack (mA) | 3V3 43–45 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
"""
    for name, m in table.items():
        fields = (
            (m["ready_ms"], 2), (m["pre_mode"], 3), (m["pre_rf"], 3), (m["in_v"], 3),
            (m["vsys"], 3), (m["vbat"], 3), (m["main"], 3), (m["ch"], 3),
            (m["bq"], 1), (m["bat"], 1), (m["after"], 3),
        )
        text = ["—" if v is None else f"{v:.{n}f}" for v, n in fields]
        text = [value.lstrip("-") if value in ("-0.0", "-0.000") else value for value in text]
        txt += "| `" + name + "` | " + " | ".join(text) + " |\n"
    base, cold, warm = (table["battery-only-" + s] for s in ("seq", "cold", "warm"))
    seq_wave, warm_wave = (waves["battery-only-" + s] for s in ("seq", "warm"))
    se = (15.0, 26.9)
    seq_sag = float(np.interp(14.99, seq_wave["ms"], seq_wave["main"])) - minimum(seq_wave, "main", *se)
    warm_sag = float(np.interp(14.99, warm_wave["ms"], warm_wave["main"])) - minimum(warm_wave, "main", *se)
    handoff = waves["usb-dock-handoff"]
    standby_peak = table["standby-bare"]["bq"]
    txt += f"""
**USB without a battery:** USB100 and USB500 dip below the 3.0 V floor during the requested RF overlap ({table['usb100-bare']['main']:.2f} V and {table['usb500-bare']['main']:.2f} V in this model). USB500 reaches only {table['usb500-bare']['bq']:.0f} mA at U3 because of VIN-DPM and the series input drops. ILIM and the modeled 5.10 V dock hold the rail, but neither result authorizes more current on USB. A 3.70 V pack bridges the limit in the USB100/500 cases and carries the board alone in standby. The low-pack model holds 3V3 but reaches {table['battery-low']['vbat']:.2f} V at VBAT and {table['battery-low']['bat']:.0f} mA; verify protection and low-voltage shutdown on the actual pack.

**Enable timing:** Batteryless USB100's minimum during the 9.55–11.50 ms boot request is {table['usb100-bare']['boot']:.2f} V with branches left off, vs {table['usb100-bare-cold']['boot']:.2f} V if all four are commanded at cold attach. The 3.70 V battery-only 3V3 crossing is **{base['ready_ms']:.2f} ms** with the branches off at cold attach versus **{cold['ready_ms']:.2f} ms** with all four EN forced on from attach. The 15–26.9 ms warm-enable sag from the 14.99 ms baseline is **{seq_sag * 1e3:.0f} mV sequential** vs **{warm_sag * 1e3:.0f} mV simultaneous** (both include the DC shift from added branch load); the requested RF minima are {base['main']:.3f} V and {warm['main']:.3f} V respectively. At 28.05 ms before dock attach, the USB source delivers {np.interp(28.05, handoff['ms'], handoff['usb_mA']):.0f} mA in the handoff case; at 30 ms with both connected, USB and dock deliver {np.interp(30, handoff['ms'], handoff['usb_mA']):.0f} and {np.interp(30, handoff['ms'], handoff['dock_mA']):.0f} mA. The OR does not guarantee preference. Standby-bare's BQ input rounds to {standby_peak:.1f} mA; the model still includes 42 µA typical U3 standby where VIN is valid, plus diode leakage outside the BQ measurement.

### Main 3V3 droop, overshoot and recovery after the RF load step

Baseline = 3V3 at 27.99 ms. Droop = baseline minus minimum during 28.00–34.00 ms. Overshoot = positive excursion above baseline during 34.00–45.00 ms (zero if none). Recovery = time after the commanded load release ends at 34.05 ms until 3V3 re-enters the ±5 mV baseline band and stays there through 45 ms. `Not recovered` means no sustained return by 45 ms. Cases with baseline already below the ESP 3.0 V operating floor are marked unavailable rather than measuring a normal load step from a brownout.

| Case | Baseline (V) | Droop (mV) | Overshoot (mV) | Recovery (ms) |
| --- | ---: | ---: | ---: | ---: |
"""
    for case in CASES:
        response = rf_response(waves[case.name])
        if response is None:
            cells = "— | — | — | —"
        else:
            before, droop, peak, recover = response
            timing = "Not recovered" if recover is None else f"{recover:.3f}"
            cells = f"{before:.3f} | {droop:.2f} | {peak:.2f} | {timing}"
        txt += f"| `{case.name}` | {cells} |\n"
    txt += f"""
**Timestep convergence:** This invocation does not automatically assert an old run’s convergence result. Use `--step-us 1` and compare the generated `power-metrics.json` with the default 2 µs run. In particular, compare operating-floor classifications as well as extrema; solver convergence does not validate the physical model.

## Board and assumptions

- **Board source.** The [KiCad XML](../pcb/exports/Pebble.xml), [PCB](../pcb/Pebble.kicad_pcb) and [electrical review](../pcb/ELECTRICAL.md) establish J1 → F1/D1 and J4 → F2/D2 → `CHARGER_IN` (C5, U3 IN); U3 OUT → `VSYS` (C7/C10/C11, U4 VIN/EN/PS/SYNC); U4 with L1 1.5 µH and R20/R21 316 kΩ/100 kΩ → `3V3`; four TPS22918 branches feed CH582F and their UART buffers. J2 BAT has C6; standby still permits a battery system path. Board 3V3 has 90.1 µF nominal (C3/C4/C12–C15 plus four Cx09); modeled 57.7 µF effective. `VSYS` 30 → 19 µF, C5 1 → 0.75 µF, C6 10 → 7 µF; each CH rail directly sees Cx01/Cx11/Cx12 (1.2 → 0.85 µF). Derating, aggregate ESR (8/15 mΩ) and path allowance (15 mΩ per switch) are assumptions, not extracted layout/parasitics or measured capacitance curves.
- **Inputs.** Nominal USB source 5.00 V + 0.18 Ω cable/source; weak USB 4.75 V + 0.65 Ω; nominal dock 5.10 V + 0.08 Ω contacts/source. Each includes a fixed 0.17 Ω PTC and [SS14FL Schottky](https://www.onsemi.com/pdf/datasheet/ss14fl-d.pdf) approximated by an illustrative diode equation (roughly 0.34 V at 0.10 A and 0.44 V at 0.50 A at room temperature, not a guaranteed Vf); no cable inductance, fuse tripping or detailed host-source current limiting. Inputs rise/fall over 100 µs; absent branches are 1 GΩ, and the handoff models a voltage fade on J1, not pin contact bounce or a live USB reconnect. Do not infer compliant inrush, suspend, hot plug, dock backfeed, or per-source authorization.
- **U3 and modes.** [BQ24074](https://www.ti.com/lit/ds/symlink/bq24074.pdf) §7 and §8.5 give EN1/EN2 `00`/`10`/`01`/`11` = USB100 (95 mA typ; 90–100 mA), USB500 (475 mA typ; 450–500 mA), ILIM (R13 = 2.7 kΩ, 596 mA typ), standby. USB modes alone get VIN-DPM (typ 4.50 V; tolerance 4.35–4.63 V; one 4.63 V case); a finite slope approximates the static reduction. U3 OUT target 4.40 V with 0.30 Ω IN→OUT dropout surrogate; charging uses OUT headroom above 4.30 V, R14 = 4.42 kΩ (201 mA typ fast-charge ceiling) and simplified CV taper. A 50 mΩ BAT-FET path with a 40 mV supplement-entry offset while external input is available models battery support; hysteresis, short-circuit recovery, source-valid timers, precharge, pack protection, thermal foldback and the NTC are not modeled. The 3.70 V pack proxy is a 0.15 Ω Thévenin source; the full endpoint uses 4.20 V/0.15 Ω; the low endpoint uses 3.00 V/0.45 Ω and lower 82% U4 efficiency concurrently. A protected physical pack may cut out under the imposed load before the simulated minimum.
- **U4.** [TPS63070](https://www.ti.com/lit/ds/symlink/tps63070.pdf) §6.5 and §8.4: VIN rising/falling UVLO ~2.70/1.85 V, nominal 3.328 V output, larger operating currents than this load under suitable conditions. The proxy uses an assumed 6 ms reference ramp, 20 µs controller lag, 40 mΩ effective DC regulation slope, 88% efficiency (82% for the low pack) and a 1 A soft-start/2 A running input-equivalent ceiling. It does not model the switching inductor, PFM/PWM transitions, loop stability, actual soft-start/limit timing, ripple, switching noise, CLK/EMI, or reset/restart behavior. UVLO cycles/durations and shallow droop values are particularly model-dependent.
- **Loads and schedule.** [ESP32-S3-MINI-1](https://documentation.espressif.com/esp32-s3-mini-1_mini-1u_datasheet_en.pdf) v1.7 tables 6-1, 6-4 and 6-6 inform the 3.0 V floor and 355 mA stress peak. Model assumes ESP 55 mA quiet, 85 mA boot request at 9.55–11.50 ms, and 355 mA TX; add 8 mA OLED/control. Each CH+buffer asks for 25 mA startup, 9 mA quiet and 20 mA RF; these are illustrative combined branch envelopes, not vendor worst-case curves or measurements. Maximum simultaneous demand is 443 mA on 3V3; RF loads rise in 50 µs and overlap for ~6 ms. Load current folds down outside normal voltage, rather than simulating firmware, reset or oscillators. [TPS22918](https://www.ti.com/lit/ds/symlink/tps22918.pdf) §8.3.3 table 2 gives 1.68 ms typical 10–90% at 3.3 V with 1 nF CT, modeled as a 2.10 ms linear reference gated by ≈1.0 V at VIN, with 52 mΩ typical switch R and 25 Ω QOD. The cold test holds the startup-load request until 8.8 ms so it overlaps rail rise. This simplified ramp does not represent off-state reverse leakage or guarantee behavior when EN is high into an unpowered switch. Cold simultaneous commands all four EN at 1 ms regardless of GPIO power, deliberately contrary to reset pull-downs; real startup should leave them low, then stage enables at 15/18/21/24 ms only if the host is ready. Warm simultaneous commands all at 15 ms as a separate stress case.
- **Mode eligibility.** Sources and pack proxy all cold-attach at 1 ms except dock handoff at 29 ms. All cases begin in hardware-default USB100. At 13 ms the fixture forces USB500 or ILIM, or sets EN1 then EN2 at 13.2 ms for standby (the intended transition via USB500). Post-boot mode and radio commands are scripted even when a trace drops below 3.0 V: conclusions about those modes are conditional on firmware actually being alive / externally forcing the pins. ILIM is a diagnostic only: the normal firmware must not select it; its nominal setting is above F1/F2’s 0.5 A hold rating. Dock-only starts in USB100 and 500 operation assumes a positively identified current-capable dock. No charger-input measurement represents upstream USB permission.

**Bench checks:** Probe `CHARGER_IN`, `VSYS`, common 3V3, each switched rail and USB/pack current together. Start with current-limited 5 V and radios off, qualify pack/NTC and verify USB100 without a pack, then use authorized USB500. Measure real module/CH load and caps, USB path drop and suspend, protected near-empty pack under repeated bursts, staged/warm simultaneous enable, and dock/USB source handoff. Use measured voltage/time margin, not the simulated crossings, to choose firmware sequencing and power-good policy.

## Reproduction

```sh
nix-shell -p ngspice 'python3.withPackages (p: [ p.matplotlib ])' --run 'python3 hardware/sim/power.py'
```

Run from repo root. Requires Python 3.10+, NumPy, Matplotlib and ngspice on PATH (no display or vendor files). This run: **{version}**, {len(CASES)} cases to {END:g} ms, Gear integration, requested maximum step {step:g} µs. For raw branch/rail waveforms, solver logs and the generated case decks, append `--raw-dir /tmp/pebble-power-raw` (must not exist). For a tighter timestep without overwriting repo artifacts, append `--step-us 1 --out /tmp/pebble-power-fine`.
"""
    return txt


def main():
    global CASES
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE, help="report and plot output directory")
    parser.add_argument("--raw-dir", type=Path, help="retain all generated decks, ngspice logs and data here")
    parser.add_argument("--step-us", type=float, default=2.0, help="max transient timestep in µs (default 2)")
    parser.add_argument("--radios", type=int, choices=range(1, 5), default=4, help="physically populated radio channels")
    parser.add_argument("--capacitance-scale", type=float, default=1.0, help="additional effective-capacitance stress factor [0.5,1]")
    args = parser.parse_args()
    CASES = tuple(replace(case, radios=args.radios, capacitance_scale=args.capacitance_scale) for case in CASES)
    if not np.isfinite(args.capacitance_scale) or not 0.5 <= args.capacitance_scale <= 1:
        parser.error("--capacitance-scale must be in [0.5,1]")
    if not np.isfinite(args.step_us) or not 0 < args.step_us <= 10:
        parser.error("--step-us must be in (0, 10]")
    check_model_inputs()
    info = subprocess.check_output(["ngspice", "--version"], text=True)
    version = re.search(r"ngspice-\S+", info)
    if not version:
        raise RuntimeError(f"Could not identify ngspice version:\n{info}")
    if args.raw_dir:
        args.raw_dir.mkdir(parents=True)
        waves = {case.name: run(case, args.raw_dir, args.step_us) for case in CASES}
    else:
        with tempfile.TemporaryDirectory(prefix="pebble-power-") as temp:
            waves = {case.name: run(case, Path(temp), args.step_us) for case in CASES}
    args.out.mkdir(parents=True, exist_ok=True)
    plot(waves, args.out / "power-rail-transient.png", args.radios)
    (args.out / "power-metrics.json").write_text(json.dumps({"ngspice": version[0], "radios": args.radios, "capacitance_scale": args.capacitance_scale, "step_us": args.step_us, "cases": summaries(waves)}, indent=2, allow_nan=False) + "\n")
    report = make_report(waves, version[0], args.step_us)
    report = f"**Run configuration: {args.radios} fitted radios, effective-capacitance multiplier {args.capacitance_scale:g}.** Absent radio waveforms are zero placeholders; shared component-description values below refer to the full four-radio base design.\n\n" + report
    (args.out / "power-results.md").write_text(report, encoding="utf-8")
    print(f"{version[0]}: {len(waves)} complete transients; wrote power-rail-transient.png and power-results.md in {args.out}")


if __name__ == "__main__":
    main()
