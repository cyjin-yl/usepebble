#!/usr/bin/env python3
"""Deterministic review BOMs from Pebble's schematic design table.

Catalog snapshots are transcribed from public LCSC/JLCPCB product data. This
script does not use the network or silently fetch/replace prices.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / "scripts/design.py"
OUTPUT = ROOT / "exports/BOM.csv"
XML = ROOT / "exports/Pebble.xml"
AS_OF = "2026-11-30"
BANDS = (1, 5, 10)


@dataclass(frozen=True)
class Offer:
    manufacturer: str
    mpn: str
    package: str
    code: str
    jlc: bool
    stock: int | None
    moq: int | None
    multiple: int | None
    tiers: tuple[tuple[int, Decimal], ...]
    as_of: str = AS_OF

    @property
    def lcsc_url(self) -> str:
        return f"https://www.lcsc.com/product-detail/{self.code}.html"

    @property
    def jlc_url(self) -> str:
        return f"https://jlcpcb.com/partdetail/{self.code}" if self.jlc else ""

    def price(self, quantity: int) -> Decimal | None:
        if self.moq is None or self.multiple is None or quantity < self.moq or quantity % self.multiple:
            return None
        return next((price for threshold, price in reversed(self.tiers) if quantity >= threshold), None)


# Quantity ladders include all breaks relevant to the 1/5/10-board lots, plus
# the first tier at which a small order may be purchased above those bands.
# JLC library presence is independently checked; LCSC inventory is not JLC inventory.
CATALOG: dict[str, Offer] = {}


def offer(code, manufacturer, mpn, package, jlc, stock, moq, tiers, *, multiple=None, as_of=AS_OF):
    ladder = tuple((int(n), Decimal(price)) for n, price in (tier.split(":") for tier in tiers.split()))
    if any(n <= 0 or price <= 0 for n, price in ladder) or [n for n, _ in ladder] != sorted({n for n, _ in ladder}):
        raise ValueError(f"Invalid pricing snapshot for {code}")
    if code in CATALOG or not re.fullmatch(r"C\d+", code) or (ladder and ladder[0][0] != moq):
        raise ValueError(f"Invalid ID or first tier for {code}")
    multiple = moq if multiple is None else multiple
    if multiple is not None and (multiple <= 0 or moq is None or moq % multiple):
        raise ValueError(f"Invalid ordering multiple for {code}")
    CATALOG[code] = Offer(manufacturer, mpn, package, code, jlc, stock, moq, multiple, ladder, as_of)


offer("C3001175", "WCH", "CH582F", "QFN-28-EP 4x4 mm P0.40", True, 24, 1, "1:1.1355 10:0.9583 30:0.8615 100:0.7516")
offer("C2913206", "Espressif Systems", "ESP32-S3-MINI-1-N8", "Castellated SMD 15.4x20.5x2.4 mm", True, 3531, 1, "1:4.7617 10:4.1895 30:3.8984 100:3.3774")
offer("C3013941", "Espressif Systems", "ESP32-S3-MINI-1-N4R2", "Castellated SMD 15.4x20.5x2.4 mm", True, 4655, 1, "1:5.0539 10:4.5468 30:4.2446 100:3.6732")
offer("C1525", "Samsung Electro-Mechanics", "CL05B104KO5NNNC", "0402 / 1005 metric", True, 5500, 100, "100:0.0029 1000:0.0023")
offer("C528974", "Murata", "GRM155Z71A105KE01D", "0402 / 1005 metric", True, 0, 10, "10:0.0681 100:0.0562 300:0.0501")
offer("C26406", "Samsung Electro-Mechanics", "CL05C120JB5NNNC", "0402 / 1005 metric", True, 48000, 100, "100:0.0079 1000:0.0065")
offer("C25905", "UNI-ROYAL", "0402WGF5101TCE", "0402 / 1005 metric", True, 1514000, 100, "100:0.0008 1000:0.0006")
offer("C17168", "UNI-ROYAL", "0402WGF0000TCE", "0402 / 1005 metric", True, 3178400, 100, "100:0.0012 1000:0.0009")
offer("C144807", "YAGEO", "AC0402FR-0710KL", "0402 / 1005 metric", True, 637000, 100, "100:0.0020 1000:0.0015")
offer("C3020560", "GCT", "USB4105-GF-A", "USB-C 16P SMT top mount, shell stakes", True, 0, 1, "1:1.0316 10:0.8366 30:0.7407")
offer("C88373", "Hirose", "U.FL-R-SMT-1(10)", "U.FL SMT vertical 50 Ω", True, 17295, 5, "5:0.2095 50:0.1614 150:0.1379")

offer("C1855726", "Texas Instruments", "TPD2E2U06DCKR", "SC-70-3 / SOT-323", True, 0, 1, "1:0.1262 10:0.1240 30:0.1225 100:0.1210")
offer("C54313", "Texas Instruments", "BQ24074RGTR", "VQFN-16-EP 3x3 mm (RGT)", True, 854, 1, "1:2.1915 10:1.9102 30:1.7331 100:1.5526")
offer("C109322", "Texas Instruments", "TPS63070RNMR", "VQFN-HR-15 2.5x3 mm (RNM0015A)", True, 23017, 1, "1:1.1848 10:1.0328 30:0.8873 100:0.7799")
offer("C131941", "Texas Instruments", "TPS22918DBVR", "SOT-23-6", True, 46015, 5, "5:0.3443 50:0.2532 150:0.2087 500:0.1529")
offer("C23654", "Texas Instruments", "SN74LVC1G125DBVR", "SOT-23-5", True, 170230, 10, "10:0.0682 100:0.0543 300:0.0473 3000:0.0414")
offer("C3033018", "Coilcraft", "XFL4020-152MEC", "Shielded SMD 4x4x2.1 mm", True, 31004, 1, "1:2.8779 10:2.5140 30:2.2874 100:2.0542")
offer("C65189", "Nexperia", "2N7002,215", "SOT-23", True, 399050, 50, "50:0.0156 500:0.0118 3000:0.0101 6000:0.0088")
offer("C131339", "JST", "B3B-PH-K-S(LF)(SN)", "THT vertical JST PH 3P 2.00 mm", True, 76360, 10, "10:0.0368 100:0.0295 300:0.0257 1000:0.0226")
offer("C221880", "C&K", "PTS645SM43SMTR92LFS", "SPST-NO gull-wing SMD 6x6 mm", True, 8920, 5, "5:0.2840 50:0.2119 150:0.1810")
offer("C118876", "onsemi", "SS14FL", "SOD-123F", True, 0, 10, "10:0.0365 100:0.0358 300:0.0353 1000:0.0348")
offer("C19093777", "Taiyo Yuden", "EMK107BBJ106MA-T", "0603", True, 0, 5, "5:0.0179 50:0.0142 150:0.0117 400:0.0093")
offer("C42407631", "Murata", "GRM21BC71E106ME11L", "0805", True, 0, 5, "5:0.2658 50:0.2120 150:0.1890 500:0.1603")
offer("C258782", "Murata", "GRM21BC81C226ME44L", "0805", True, 41765, 5, "5:0.2333 50:0.1862 150:0.1633 500:0.1428")
offer("C307538", "Samsung Electro-Mechanics", "CL21B106KPQNFNE", "0805", True, 2120, 10, "10:0.0773 100:0.0617 300:0.0538 2000:0.0422")
offer("C913914", "Samsung Electro-Mechanics", "CL10B105KO8NNND", "0603", True, 0, 10, "10:0.0075 100:0.0061 300:0.0053 2000:0.0041")
offer("C307441", "Samsung Electro-Mechanics", "CL05C102JB5NNNC", "0402", True, 212700, 50, "50:0.0105 500:0.0084 1500:0.0072 10000:0.0065")
offer("C52269", "UNI-ROYAL", "0402WGF4421TCE", "0402", True, 13520, 10, "10:0.0015 100:0.0012 300:0.0010 1000:0.0009")
offer("C517715", "UNI-ROYAL", "TC0225D3303TCC", "0402", True, 10000, 50, "50:0.0150 500:0.0121 1500:0.0104 10000:0.0095")
offer("C25767", "UNI-ROYAL", "0402WGF2203TCE", "0402", True, 203300, 100, "100:0.0013 1000:0.0010 3000:0.0009 10000:0.0008")
offer("C25792", "UNI-ROYAL", "0402WGF4702TCE", "0402", True, 2482000, 100, "100:0.0019 1000:0.0015 3000:0.0013 10000:0.0011")
offer("C23901509", "UNI-ROYAL", "TC0225B2701TCC", "0402", True, 500, 50, "50:0.0215 500:0.0171 1500:0.0146 10000:0.0132")
offer("C109040", "Murata", "GRM21BC71E106KE11L", "0805", True, 36915, 5, "5:0.1981 50:0.1553 150:0.1369 500:0.1141")
offer("C386081", "Taiyo Yuden", "TMK107BBJ106MA-T", "0603", True, 48450, 5, "5:0.0802 50:0.0581 150:0.0470 500:0.0387")
offer("C3001607", "Diodes Inc.", "B240S1F-7", "SOD-123F", True, 0, 5, "5:0.1884 50:0.1575 150:0.1420")
offer("C116170", "Bourns", "MF-PSMF050X-2", "0805 / 2012 metric", True, 8360, 20, "20:0.0392 200:0.0303")
offer("C7500381", "YAGEO", "CC0402KRX7R6BB105", "0402 / 1005 metric", True, 20670, 10, "10:0.0613 100:0.0484 300:0.0419")
offer("C25744", "UNI-ROYAL", "0402WGF1002TCE", "0402 / 1005 metric", True, 7139500, 100, "100:0.0009 1000:0.0007")
offer("C25092", "UNI-ROYAL", "0402WGF220JTCE", "0402 / 1005 metric", True, 1482700, 100, "100:0.0010 1000:0.0008")
offer("C25741", "UNI-ROYAL", "0402WGF1003TCE", "0402 / 1005 metric", True, 2543700, 100, "100:0.0009 1000:0.0007")
offer("C26083", "UNI-ROYAL", "0402WGF1004TCE", "0402 / 1005 metric", True, 1041000, 100, "100:0.0010 1000:0.0008")
offer("C25900", "UNI-ROYAL", "0402WGF4701TCE", "0402 / 1005 metric", True, 3148500, 100, "100:0.0016 1000:0.0012")
offer("C2981707", "LIMING", "3225-32-9-10-10/A", "3225 4-pad SMD", True, 2180, 5, "5:0.1047 50:0.0839 150:0.0735")
# The part identity/package is verified, but no current LCSC purchasing ladder
# was retrieved. Do not invent a price, available quantity, MOQ or order multiple.
offer("C185427", "YAGEO", "RC0402FR-07316KL", "0402 / 1005 metric", True,
      None, None, "", as_of="2026-12-01")

def normalized(value: str) -> str:
    return " ".join(value.casefold().replace("µ", "u").replace("μ", "u").replace("ω", "r").split())


@dataclass(frozen=True)
class Rule:
    code: str
    footprints: tuple[str, ...]
    evidence: str
    alternate: str = ""

    @property
    def part(self) -> Offer:
        return CATALOG[self.code]

    def fits(self, footprint: str) -> bool:
        name = footprint.split(":", 1)[-1].casefold()
        if self.code in {"C2913206", "C3013941"}:
            return name == "esp32-s3-mini-1"  # Never match the -1U external antenna module.
        return any(fragment.casefold() in name for fragment in self.footprints)


EXACT: dict[str, Rule] = {}
PASSIVE: dict[str, list[Rule]] = defaultdict(list)


def rule(code, footprints, evidence, *, aliases=(), values=(), alternate=""):
    entry = Rule(code, footprints, evidence, alternate)
    part = entry.part
    if not footprints:
        raise ValueError(f"No footprint guard for {part.mpn}")
    for name in (part.mpn, f"{part.manufacturer} {part.mpn}", code, *aliases):
        key = normalized(name)
        if key in EXACT and EXACT[key] != entry:
            raise ValueError(f"Ambiguous sourcing alias: {name}")
        EXACT[key] = entry
    for value in values:
        PASSIVE[normalized(value)].append(entry)


rule("C3001175", ("QFN-28-1EP_4x4mm_P0.4mm", "CH582F"), "Exact WCH order code; check exposed-pad land and pin 1 against drawing.")
rule("C2913206", ("ESP32-S3-MINI-1",), "PCB antenna, 8 MB flash, no PSRAM; honor antenna keepout.",
     aliases=("Espressif ESP32-S3-MINI-1-N8",), alternate="C3013941 ESP32-S3-MINI-1-N4R2: same PCB-antenna land pattern; 4 MB flash + 2 MB PSRAM, firmware/partition validation required. Not auto-selected.")
rule("C3013941", ("ESP32-S3-MINI-1",), "PCB antenna, 4 MB flash and 2 MB PSRAM; validate firmware target and partitions.")
rule("C1525", ("C_0402",), "100 nF, 16 V, X7R, ±10%; 0402.", values=("100nF", "100nF X7R", "100nF 16V X7R", "0.1uF", "0.1uF X7R"))
rule("C528974", ("C_0402",), "1 µF, 10 V, X7R, ±10%; check effective capacitance under bias.")
rule("C7500381", ("C_0402",), "1 µF, 10 V, X7R, ±10%; check effective capacitance under bias.", values=("1uF", "1uF X7R", "1uF 10V X7R"),
     alternate="C528974 Murata GRM155Z71A105KE01D: same nominal 0402 X7R ratings; compare DC bias. No LCSC immediate stock at snapshot.")
rule("C26406", ("C_0402",), "12 pF, 50 V, C0G, ±5%; confirm oscillator loading on prototype.", values=("12pF", "12pF C0G", "12pF 50V C0G"))
rule("C25905", ("R_0402",), "5.1 kΩ ±1%, 62.5 mW.", values=("5.1k", "5.1k 1%", "5K1", "5K1 1%"))
rule("C17168", ("R_0402",), "0 Ω jumper; not a tuned RF matching network.", values=("0", "0R", "0R link", "0R jumper"))
rule("C144807", ("R_0402",), "10 kΩ ±1%, 62.5 mW.")
rule("C25744", ("R_0402",), "10 kΩ ±1%, 62.5 mW.", values=("10k", "10k 1%"),
     alternate="C144807 YAGEO AC0402FR-0710KL: verified 10 kΩ ±1%, 62.5 mW, 0402; check operating requirements.")
rule("C3020560", ("GCT_USB4105",), "GCT USB-C data receptacle; do not assume clones share shell stakes.", aliases=("Global Connector Technology USB4105-GF-A",),
     alternate="Same MPN at DigiKey 2073-USB4105-GF-ACT-ND; no HRO substitution approved because shell stakes differ by family.")
rule("C88373", ("U.FL_Hirose_U.FL-R-SMT-1_Vertical",), "Hirose U.FL board receptacle only; cable/antenna are external.", aliases=("U.FL-R-SMT-1", "Hirose U.FL-R-SMT-1"))


rule("C1855726", ("SOT-323_SC-70",), "TI low-capacitance dual USB ESD protector; verify pad 3 ground. No different vendor substituted.", aliases=("TI TPD2E2U06DCKR",))
rule("C54313", ("VQFN-16-1EP_3x3mm_P0.5mm",), "TI RGT charger/power-path; verify exposed-pad land, charger limits and cell thermistor.", aliases=("TI BQ24074RGTR",))
rule("C109322", ("TI_RNM0015A",), "Exact TI HotRod package; no substitution with similarly named TPS630xx devices.", aliases=("TI TPS63070RNMR",))
rule("C131941", ("SOT-23-6",), "TI DBV load switch with output discharge; verify per-branch rail timing.", aliases=("TI TPS22918DBVR",))
rule("C23654", ("SOT-23-5",), "TI DBV bus buffer with Ioff; not every logic-family or second-source buffer isolates a powered-off rail.", aliases=("TI SN74LVC1G125DBVR",))
rule("C3033018", ("L_Coilcraft_XxL4020",), "Coilcraft 1.5 µH XFL4020; verify saturation/rise temperature and land geometry.")
rule("C65189", ("SOT-23",), "Nexperia 60 V N-channel SOT-23; verify pin 1 gate, 2 source, 3 drain.")
rule("C131339", ("JST_PH_B3B-PH-K_1x03_P2.00mm_Vertical",), "JST drawing top entry 3 × 2 mm, Ø0.70–0.80 mm drill; KiCad land has Ø0.75 mm. Confirm THT assembly and keyed pack polarity.")
rule("C221880", ("SW_SPST_PTS645Sx43SMTR92",), "C&K SPST-NO, 160 gf; check enclosure actuator height and actuation force.", aliases=("C&K PTS645SM43SMTR92 LFS", "PTS645SM43SMTR92 LFS"))
rule("C118876", ("D_SOD-123F",), "onsemi 40 V 1 A Schottky; no immediate LCSC stock and listed obsolete by DigiKey. Do not substitute plain SS14 (SMA).",
     alternate="C3001607 Diodes B240S1F-7: verified 40 V SOD-123F, 2 A; compare forward drop/leakage and land before approving. Zero immediate LCSC stock at snapshot.")
rule("C116170", ("Fuse_0805_2012Metric",), "Bourns 0805 resettable PTC; check hold current at operating temperature.")
rule("C19093777", ("C_0603",), "Exact 10 µF 16 V X5R; verify effective capacitance under bias.",
     alternate="C386081 Taiyo Yuden TMK107BBJ106MA-T: verified 10 µF 25 V X5R 0603. Compare bias curve and regulator effective capacitance before approving.")
rule("C42407631", ("C_0805",), "Exact 10 µF 25 V X7S; verify effective capacitance under bias.",
     alternate="C109040 Murata GRM21BC71E106KE11L: verified 10 µF 25 V X7S 0805, ±10%. Check DC-bias curve before approving.")
rule("C258782", ("C_0805",), "Exact 22 µF 16 V X6S; verify effective output capacitance with operating bias and temperature.")
rule("C307538", ("C_0805",), "10 µF 10 V X7R, ±10%, 0805; check effective capacitance under bias.", values=("10uF 10V X7R",))
rule("C913914", ("C_0603",), "1 µF 16 V X7R, ±10%, 0603; check effective capacitance under bias.", values=("1uF 16V X7R",))
rule("C307441", ("C_0402",), "1 nF 50 V C0G, ±5%, 0402; load-switch slew capacitor.", values=("1nF C0G",))
rule("C25092", ("R_0402",), "22 Ω ±1%, 62.5 mW.", values=("22R", "22R 1%"))
rule("C25741", ("R_0402",), "100 kΩ ±1%, 62.5 mW.", values=("100k", "100k 1%"))
rule("C26083", ("R_0402",), "1 MΩ ±1%, 62.5 mW.", values=("1M", "1M 1%"))
rule("C25900", ("R_0402",), "4.7 kΩ ±1%, 62.5 mW.", values=("4.7k", "4.7k 1%"))
rule("C25792", ("R_0402",), "47 kΩ ±1%, 62.5 mW.", values=("47k", "47k 1%"))
rule("C23901509", ("R_0402",), "2.7 kΩ ±0.1%, 62.5 mW; meets ±1% design requirement.", values=("2.7k 1%",))
rule("C52269", ("R_0402",), "4.42 kΩ ±1%, 62.5 mW; charger ISET resistor.", values=("4.42k 1%", "4.42k 1% (~200mA)"))
rule("C517715", ("R_0402",), "330 kΩ ±0.5%, 62.5 mW; meets ±1% design requirement.", values=("330k 1%",))
rule("C25767", ("R_0402",), "220 kΩ ±1%, 62.5 mW.", values=("220k 1%",))
rule("C185427", ("R_0402",), "316 kΩ ±1%, 62.5 mW, ±100 ppm/°C; R20 feedback selection sets 3.328 V nominal. See component-selection.md for static tolerance limits; no current price/stock quote.")
rule("C2981707", ("Crystal_SMD_3225-4Pin_3.2x2.5mm",), "32 MHz fundamental, CL 9 pF, 50 Ω max ESR, pads 1/3 active 2/4 case GND. Verify oscillator startup and loading on the prototype.", aliases=("Suzhou Liming 3225-32-9-10-10/A", "Liming 3225-32-9-10-10/A"))


@dataclass(frozen=True)
class DesignPart:
    ref: str
    value: str
    footprint: str
    mpn: str
    dnp: bool
    virtual: bool = False


def load_design(path: Path) -> list[DesignPart]:
    spec = importlib.util.spec_from_file_location("_pebble_schematic_design", path)
    if spec is None or spec.loader is None or not path.is_file():
        raise ValueError(f"Schematic design table not found: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        return [DesignPart(part.ref, part.value, module.S[part.symbol].footprint, part.mpn or "", part.dnp,
                           part.symbol in getattr(module, "VIRTUAL", ()))
                for part in module.P if not part.ref.startswith("#")]
    finally:
        sys.modules.pop(spec.name, None)


def check_xml(path: Path, parts: list[DesignPart]) -> None:
    components = ElementTree.parse(path).findall("./components/comp")
    indexed = {c.attrib["ref"]: c for c in components}
    if len(indexed) != len(components):
        raise ValueError(f"Duplicate component reference in {path}")
    for p in parts:
        c = indexed.pop(p.ref, None)
        if c is None:
            raise ValueError(f"{p.ref} absent from {path}")
        actual = (c.findtext("value", ""), c.findtext("footprint", ""),
                  c.findtext("fields/field[@name='MPN']", ""), c.find("property[@name='dnp']") is not None)
        if actual != (p.value, p.footprint, p.mpn, p.dnp):
            raise ValueError(f"{p.ref} value, footprint, MPN or DNP differs from {path}")
    if indexed:
        raise ValueError(f"Unexpected references in {path}: {', '.join(sorted(indexed))}")


def ordered_ref(ref: str):
    match = re.fullmatch(r"([A-Za-z]+)(\d+)", ref)
    if match is None:
        return ref, -1
    return match.group(1), int(match.group(2))


@dataclass(frozen=True)
class Row:
    design: DesignPart
    disposition: str
    status: str
    selected: Rule | None = None
    notes: str = ""

    @property
    def offer(self):
        return self.selected.part if self.selected else None


# Recognize explicit copper structures, not every connector or anything with a
# tentative footprint. A DNP component is still enumerated even if its MPN is unknown.
def classify(part: DesignPart) -> Row:
    fp = part.footprint.casefold()
    if part.virtual or fp.startswith(("testpoint:", "mountinghole:")):
        return Row(part, "PCB_FEATURE", "NO_COMPONENT", notes="Bare PCB feature; no purchased board component.")
    if part.dnp:
        return Row(part, "DNP", "DO_NOT_POPULATE", notes="Schematic DNP; excluded from all prices and JLC output.")
    if part.ref == "J3" and "mc042g" in normalized(part.value):
        return Row(part, "MANUAL_OPTION", "SYSTEM_OPTION", notes="Optional direct-solder OLED daughter module, not a separate 1x4 header. Verify supplier variant and physical pin-1 order; outside PCBA and partial board price.")
    if not part.footprint:
        return Row(part, "FIT", "UNRESOLVED", notes="No schematic footprint assigned.")
    selected = EXACT.get(normalized(part.mpn or part.value))
    if selected and not selected.fits(part.footprint):
        return Row(part, "FIT", "FOOTPRINT_MISMATCH", notes=f"{selected.part.mpn} catalog match not qualified for this footprint.")
    if not selected and (not part.mpn or normalized(part.mpn) == normalized(part.value)):
        fits = [rule for rule in PASSIVE.get(normalized(part.value), ()) if rule.fits(part.footprint)]
        if len(fits) == 1:
            selected = fits[0]
    if not selected:
        if part.ref == "R20" and normalized(part.value) == "312k 1%":
            return Row(part, "FIT", "DESIGN_REVIEW", notes="Exact 312 kΩ ±1% 0402 order code not verified; do not substitute 316 kΩ without recalculating and approving the regulator output.")
        if part.ref.startswith("Y") and part.value == "32MHz CL=9pF":
            crystal = EXACT[normalized("C2981707")].part
            return Row(part, "FIT", "DESIGN_REVIEW", notes=f"Schematic clock order code pending. Candidate {crystal.mpn} / {crystal.code}; {crystal.lcsc_url}; confirm ESR, startup, load and land pattern before selection.")
        return Row(part, "FIT", "UNRESOLVED", notes="No exact compatible sourcing rule; do not order from this row.")
    return Row(part, "FIT", "CATALOG_VERIFIED", selected, selected.evidence)


def materialize(parts: list[DesignPart]) -> list[Row]:
    duplicate = [ref for ref, count in Counter(part.ref for part in parts).items() if count > 1]
    if duplicate or not parts:
        raise ValueError(f"Empty table or duplicate reference(s): {', '.join(duplicate)}")
    return [classify(part) for part in sorted(parts, key=lambda part: ordered_ref(part.ref))]


def decimal_text(price: Decimal | None) -> str:
    return format(price, "f") if price is not None else ""


ENGINEERING_COLUMNS = (
    "Reference", "Quantity", "Value", "Footprint", "Population", "Schematic MPN", "Sourcing status",
    "Manufacturer", "Manufacturer Part Number", "Package", "LCSC Part #", "JLCPCB Part #",
    "LCSC URL", "JLCPCB URL", "Snapshot UTC", "LCSC stock snapshot", "LCSC MOQ", "LCSC order multiple", "USD/unit at MOQ",
    *(f"USD/unit at {count} pcs" for count in BANDS), "Substitution review only", "Notes",
)


def engineering_csv(rows: list[Row], writer):
    writer.writerow(ENGINEERING_COLUMNS)
    for row in rows:
        p, o = row.design, row.offer
        core = (p.ref, int(row.disposition == "FIT"), p.value, p.footprint, row.disposition, p.mpn, row.status)
        catalog = ((o.manufacturer, o.mpn, o.package, o.code, o.code if o.jlc else "", o.lcsc_url,
                    o.jlc_url, o.as_of, o.stock, o.moq, o.multiple, decimal_text(o.price(o.moq)) if o.moq else "",
                    *(decimal_text(o.price(count)) for count in BANDS), row.selected.alternate) if o else ("",) * 16)
        writer.writerow((*core, *catalog, row.notes))


def jlc_csv(rows: list[Row], writer):
    writer.writerow(("Comment", "Designator", "Footprint", "LCSC Part #"))
    grouped = defaultdict(list)
    for row in rows:
        if row.offer and row.offer.jlc:
            p, o = row.design, row.offer
            grouped[(o.mpn, p.footprint.split(":", 1)[-1], o.code)].append(p.ref)
    for (mpn, footprint, code), refs in sorted(grouped.items(), key=lambda item: ordered_ref(item[1][0])):
        writer.writerow((mpn, ",".join(refs), footprint, code))


def summarize(rows: list[Row], stream):
    pending = [row.design.ref for row in rows if row.disposition == "FIT" and not row.offer]
    counts = Counter(row.offer.code for row in rows if row.offer)
    jlc_missing = [row.design.ref for row in rows if row.disposition == "FIT" and not (row.offer and row.offer.jlc)]
    statuses = Counter(row.disposition for row in rows)
    print(f"Schematic: {statuses['FIT']} fit, {statuses['DNP']} DNP, {statuses['PCB_FEATURE']} bare PCB features, "
          f"{statuses['MANUAL_OPTION']} system option(s).\n"
          f"Pending catalog mapping: {', '.join(pending) or 'none'}.\n"
          f"Omitted from JLC review BOM (FIT refs only): {', '.join(jlc_missing) or 'none'}.", file=stream)
    print(f"LCSC material estimates (USD, snapshot {AS_OF}); not a checkout quote:", file=stream)
    for boards in BANDS:
        material = basket = Decimal(0)
        priced = available = 0
        absent = []
        for code, count in sorted(counts.items()):
            offer = CATALOG[code]
            needed = boards * count
            if offer.moq is None or offer.multiple is None:
                absent.append(f"{code} (no MOQ)")
                continue
            buy = max(offer.moq, ((needed + offer.multiple - 1) // offer.multiple) * offer.multiple)
            price = offer.price(buy)
            if price is None:
                absent.append(f"{code} (no USD tier)")
                continue
            material += needed * price
            priced += count
            if offer.stock is None or offer.stock < buy:
                absent.append(f"{code} (stock {offer.stock if offer.stock is not None else 'unverified'} < {buy})")
                continue
            basket += buy * price
            available += count
        print(f"  {boards:2} board(s): priced material ${material:.2f} ({priced}/{statuses['FIT']} fit refs; excludes surplus); "
              f"stock-qualified MOQ cart ${basket:.2f} ({available}/{statuses['FIT']} fit refs).", file=stream)
        if absent:
            print(f"      Cart omits: {', '.join(absent)}.", file=stream)
    print("Excludes PCB, optional OLED, off-board battery/antennas/dock, freight, tax, scrap, assembly and fees.", file=stream)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DESIGN, help="schematic's S/P design table (default: Pebble design.py)")
    parser.add_argument("--format", choices=("engineering", "jlc"), default="engineering")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--output", type=Path, help="write CSV here instead of stdout")
    output.add_argument("--check", action="store_true", help="compare the generated engineering CSV to exports/BOM.csv")
    parser.add_argument("--verify-xml", type=Path, nargs="?", const=XML, help="check values, footprints, MPNs and DNP against the generated KiCad XML")
    parser.add_argument("--summary", action="store_true", help="report partial material/cart estimates to stderr")
    parser.add_argument("--strict", action="store_true", help="fail if any FIT reference lacks a verified mapping for the chosen format")
    args = parser.parse_args(argv)
    if args.check and args.format != "engineering":
        parser.error("--check applies to the checked-in engineering BOM only")
    try:
        parts = load_design(args.source.resolve())
        rows = materialize(parts)
        if args.verify_xml:
            check_xml(args.verify_xml, parts)
    except (AttributeError, ImportError, OSError, KeyError, ValueError, ElementTree.ParseError) as exc:
        parser.error(str(exc))
    if args.summary:
        summarize(rows, sys.stderr)
    missing = [r.design.ref for r in rows if r.disposition == "FIT" and not (r.offer and (args.format != "jlc" or r.offer.jlc))]
    if args.strict and missing:
        print(f"Unmapped FIT references: {', '.join(missing)}", file=sys.stderr)
        return 1
    if missing and args.format == "jlc":
        print(f"Partial JLC review BOM omits FIT references: {', '.join(missing)}", file=sys.stderr)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    (engineering_csv if args.format == "engineering" else jlc_csv)(rows, writer)
    data = buffer.getvalue().encode("utf-8")
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_bytes() != data:
            print(f"BOM is stale: regenerate {OUTPUT}", file=sys.stderr)
            return 1
    elif args.output:
        args.output.write_bytes(data)
    else:
        sys.stdout.buffer.write(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
