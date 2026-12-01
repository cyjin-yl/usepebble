"""Bind the behavioral power model to the current CAD values and topology."""
from pathlib import Path
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent


def check_model_inputs(netlist=HERE.parent / "pcb/exports/Pebble.xml"):
    """Reject stale lumped models after a value/topology change in the CAD."""
    import importlib.util
    path = HERE.parent / "pcb/scripts/verify_wiring.py"
    spec = importlib.util.spec_from_file_location("power_wiring", path)
    wiring = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wiring)
    wiring.check(netlist)
    values = {c.get("ref"): c.findtext("value") for c in ET.parse(netlist).findall("./components/comp")}
    expected = {
        "U3": "BQ24074", "U4": "TPS63070", "U1": "ESP32-S3-MINI-1-N8",
        "D1": "SS14FL", "D2": "SS14FL", "F1": "0.5A PTC", "F2": "0.5A PTC",
        "L1": "1.5uH 4.6A Isat", "R13": "2.7k 1%", "R14": "4.42k 1% (~200mA)",
        "R20": "316k 1%", "R21": "100k 1%", "R18": "330k 1%", "R19": "220k 1%",
        "C3": "10uF 10V X7R", "C4": "100nF", "C5": "1uF 16V X7R",
        "C6": "10uF 10V X7R", "C7": "10uF 10V X7R", "C10": "10uF 16V X5R",
        "C11": "10uF 25V X7S", "C12": "10uF 16V X5R",
        "C13": "22uF 16V X6S", "C14": "22uF 16V X6S", "C15": "22uF 16V X6S",
    }
    for channel in range(1, 5):
        expected.update({f"U{channel}00": "CH582F", f"U{channel}01": "TPS22918",
                         f"U{channel}02": "SN74LVC1G125", f"C{channel}01": "100nF X7R",
                         f"C{channel}09": "1uF X7R", f"C{channel}10": "1nF C0G",
                         f"C{channel}11": "100nF", f"C{channel}12": "1uF X7R"})
    for ref, value in expected.items():
        if values.get(ref) != value:
            raise ValueError(f"Power model is stale: {ref} is {values.get(ref)!r}, expected {value!r}; review topology and model assumptions")
