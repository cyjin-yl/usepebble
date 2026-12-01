#!/usr/bin/env python3
"""Verify the selected order codes and reproduce the feedback/clock calculations.

This is design evidence, not a supplier order, oscillator qualification or a
manufacturing release. Values come from the schematic table and checked XML.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import procurement

ROOT = Path(__file__).resolve().parents[1]
CRYSTAL_MPN = "LIMING 3225-32-9-10-10/A"


def feedback_envelope(top_ohms, bottom_ohms, temperature_delta_c=0):
    """Independent 1% resistors, 100 ppm/K drift, TI PFM -1/+3%, ±100 nA FB.

    The PFM accuracy specification applies at VIN >= 3 V. Dynamic droop,
    overshoot, PCB parasitics and low-input operation require separate checks.
    Using either sign for the maximum specified leakage is conservative.
    """
    if top_ohms <= 0 or bottom_ohms <= 0 or not 0 <= temperature_delta_c <= 100:
        raise ValueError("invalid divider or temperature range")
    drift = .0001 * temperature_delta_c
    # TCR applies to the actual 25 C resistance, not its nominal label.
    low, high = .99 * (1 - drift), 1.01 * (1 + drift)
    top_min, top_max = top_ohms * low, top_ohms * high
    bottom_min, bottom_max = bottom_ohms * low, bottom_ohms * high
    return {
        "nominal_v": .8 * (1 + top_ohms / bottom_ohms),
        "minimum_v": .8 * .99 * (1 + top_min / bottom_max) - 100e-9 * top_max,
        "maximum_v": .8 * 1.03 * (1 + top_max / bottom_min) + 100e-9 * top_max,
        "nominal_divider_ua": .8 / bottom_ohms * 1e6,
        "max_temperature_delta_from_25_c": temperature_delta_c,
    }


def crystal_load(internal_each_pf, external_each_pf, stray_pf):
    if any(v < 0 for v in (internal_each_pf, external_each_pf, stray_pf)):
        raise ValueError("negative capacitance")
    return (internal_each_pf + external_each_pf) / 2 + stray_pf


def report(source=procurement.DESIGN, netlist=procurement.XML):
    parts = procurement.load_design(Path(source))
    procurement.check_xml(Path(netlist), parts)
    rows = procurement.materialize(parts)
    missing = [r.design.ref for r in rows if r.disposition == "FIT" and not r.offer]
    if missing:
        raise ValueError("unmapped fitted order codes: " + ", ".join(missing))
    by_ref = {p.ref: p for p in parts}
    if (by_ref["R20"].value, by_ref["R20"].mpn, by_ref["R21"].value) != (
        "316k 1%", "YAGEO RC0402FR-07316KL", "100k 1%"
    ):
        raise ValueError("feedback divider changed; re-evaluate order codes and rail limits")
    crystal_refs, capacitor_refs = [], []
    for channel in range(1, 5):
        ref = f"Y{channel}00"
        part = by_ref[ref]
        if part.mpn != CRYSTAL_MPN or part.value != "32MHz CL=9pF" or part.dnp:
            raise ValueError(f"{ref}: selected oscillator changed")
        crystal_refs.append(ref)
        for suffix in (4, 5):
            ref = f"C{100 * channel + suffix}"
            if not by_ref[ref].dnp:
                raise ValueError(f"{ref}: external crystal load must remain DNP")
            capacitor_refs.append(ref)
    rail = feedback_envelope(316e3, 100e3, 65)
    if rail["minimum_v"] < 3.0 or rail["maximum_v"] > 3.6:
        raise ValueError("static rail envelope exceeds the common 3.0–3.6 V supply range")
    return {
        "schema_version": 1,
        "scope": "engineering component selection; no fabrication or physical qualification",
        "component_order_codes_selected": True,
        "fitted_references": sum(r.disposition == "FIT" for r in rows),
        "unmapped_fitted_references": missing,
        "unpriced_fitted_references": [r.design.ref for r in rows if r.offer and not r.offer.tiers],
        "feedback": {
            "r20_ohm": 316000, "r21_ohm": 100000,
            "at_25c": feedback_envelope(316e3, 100e3),
            "minus_40_to_85c": rail,
            "conditions": "TI PFM accuracy at VIN >= 3 V; independent resistor tolerance/drift and 100 nA leakage; excludes transients",
        },
        "crystal": {
            "references": crystal_refs, "mpn": CRYSTAL_MPN, "catalog_code": "C2981707",
            "frequency_hz": 32000000, "load_pf": 9, "esr_max_ohm": 50,
            "drive_typ_uw": 10, "drive_max_uw": 200,
            "external_load_dnp": capacitor_refs,
            "initial_internal_each_pf": 12, "initial_register_code": 1,
            "assumed_stray_pf": 3,
            "estimated_initial_load_pf": crystal_load(12, 0, 3),
            "measured_tuning_code": None,
            "requires_bench": ["cold/hot startup", "frequency error", "crystal drive", "BLE carrier offset"],
        },
        "sources": {
            "regulator": "https://www.ti.com/lit/ds/symlink/tps63070.pdf",
            "r20": "https://jlcpcb.com/partdetail/YAGEO-RC0402FR07316KL/C185427",
            "r21": "https://datasheet.lcsc.com/lcsc/1810111814_UNI-ROYAL-Uniroyal-Elec-0402WGF1003TCE_C25741.pdf",
            "crystal": "https://jlcpcb.com/partdetail/C2981707",
            "wch_datasheet": "https://file.wch.cn/download/file?id=353",
            "wch_reference_schematic": "https://github.com/openwch/ch583/blob/bd508ad7ceed48377619837051412a651952857f/EVT/PUB/CH583SCH.PDF",
            "wch_clock_driver": "https://github.com/openwch/ch583/blob/bd508ad7ceed48377619837051412a651952857f/EVT/EXAM/SRC/StdPeriphDriver/CH58x_clk.c",
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data = json.dumps(report(), indent=2) + "\n"
    if args.out:
        args.out.write_text(data)
    else:
        print(data, end="")
