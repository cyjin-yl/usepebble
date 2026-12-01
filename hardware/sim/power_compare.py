#!/usr/bin/env python3
"""Compare executed timestep and populated-radio/capacitance power corners."""
import argparse
import hashlib
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent


def compare(baseline, fine, stress):
    sources = [Path(path) for path in (baseline, fine, stress)]
    base, small, one = [json.loads(path.read_text()) for path in sources]
    if len({d["ngspice"] for d in (base, small, one)}) != 1:
        raise ValueError("compare runs from the same simulator version")
    for data, expected in ((base, (4, 1, 2)), (small, (4, 1, 1)), (one, (1, .5, 2))):
        if (data["radios"], data["capacitance_scale"], data["step_us"]) != expected:
            raise ValueError("expected four-radio 2/1 us and one-radio 50% capacitance runs")
    if not base["cases"] or set(base["cases"]) != set(small["cases"]) or set(base["cases"]) != set(one["cases"]):
        raise ValueError("corner case coverage differs")
    limits = {"main": .020, "ch": .020, "ready_ms": .020, "bat": 1., "bq": 1.}
    differences = {}
    for key, tolerance in limits.items():
        values = []
        for name, case in base["cases"].items():
            a, b = case[key], small["cases"][name][key]
            if (a is None) != (b is None):
                raise ValueError(f"{name}/{key}: available measurement differs between timesteps")
            if a is not None:
                if not (math.isfinite(a) and math.isfinite(b)):
                    raise ValueError("nonfinite model output")
                values.append((abs(a-b), name))
        delta, name = max(values)
        differences[key] = {"maximum_difference": delta, "case": name, "tolerance": tolerance}
        if delta > tolerance:
            raise ValueError(f"{key}: timestep delta {delta} exceeds numerical review tolerance {tolerance}")
    for name, case in base["cases"].items():
        for key, threshold in (("main", 3.), ("ch", 2.3), ("pre_mode", 3.),
                               ("pre_rf", 3.), ("boot", 3.), ("after", 3.)):
            if (case[key] >= threshold) != (small["cases"][name][key] >= threshold):
                raise ValueError(f"{name}/{key}: operating-floor classification changed with timestep")
    return {"ngspice": base["ngspice"], "cases_per_run": len(base["cases"]),
            "source_sha256": {name: hashlib.sha256(path.read_bytes()).hexdigest()
                              for name, path in zip(("baseline", "fine", "stress"), sources)},
            "timestep_differences": differences, "operating_floor_classifications_equal": True,
            "one_radio_half_capacitance": one["cases"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=HERE / "power-metrics.json")
    parser.add_argument("--fine", type=Path, default=HERE / "corners/four-radio-1us.json")
    parser.add_argument("--stress", type=Path, default=HERE / "corners/one-radio-half-capacitance.json")
    parser.add_argument("--out", type=Path, default=HERE)
    args = parser.parse_args()
    result = compare(args.baseline, args.fine, args.stress)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "corner-metrics.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    text = f"# Pebble power model corner review\n\nExecuted with **{result['ngspice']}**, {result['cases_per_run']} scenarios per run: four radios at 2 µs, four radios at 1 µs, and one radio at 2 µs with 50% of the assumed effective energy-storage capacitance. The CT timing assumption is unchanged. These are numerical sensitivity checks of the behavioral model, not measured device limits.\n\n"
    text += "## Timestep sensitivity\n\n| Observable | Largest difference | Case | Review tolerance |\n| --- | ---: | --- | ---: |\n"
    for key, unit, scale in (("main", "mV", 1000), ("ch", "mV", 1000), ("ready_ms", "µs", 1000), ("bat", "mA", 1), ("bq", "mA", 1)):
        item = result["timestep_differences"][key]
        text += f"| {key} | {item['maximum_difference']*scale:.3f} {unit} | `{item['case']}` | {item['tolerance']*scale:g} {unit} |\n"
    text += "\nAll six sampled operating-floor classifications (RF main/CH minima, pre-mode, pre-RF, boot and late main minima) agree between 2 and 1 µs for every scenario. The 20 mV / 20 µs / 1 mA bounds are project numerical-review tolerances. A matched classification does not prove physical transient stability.\n\n## One-radio, half-capacitance stress\n\n"
    text += "Removing three radio domains also removes their switch, buffer, local reservoir and demand in the netlist; it is not only an enable mask. Bulk and local energy-storage caps receive the extra 0.5 multiplier. The host still requests 355 mA RF plus 8 mA overhead, giving 383 mA simultaneous nominal demand with one 20 mA radio (versus 443 mA with four).\n\n| Scenario | Main RF minimum (V) | Populated CH RF minimum (V) | Main ≥3 V |\n| --- | ---: | ---: | --- |\n"
    for name, case in result["one_radio_half_capacitance"].items():
        text += f"| `{name}` | {case['main']:.4f} | {case['ch']:.4f} | {'yes' if case['main'] >= 3 else 'no'} |\n"
    text += "\nBatteryless USB100 and USB500 still cross below the model's 3 V floor in the one-radio stress case. Fewer radio channels therefore do not establish safe batteryless operation or grant a higher source-current allowance. Pack, cable, regulator and effective-capacitance assumptions require bench validation.\n\nNumerical inputs are in `power-metrics.json` and `corners/*.json`; regenerate this report with `python hardware/sim/power_compare.py`.\n"
    (args.out / "corner-results.md").write_text(text)
    print(f"Power timestep review passed: {result['cases_per_run']} classifications agree; wrote corner-results.md")


if __name__ == "__main__":
    main()
