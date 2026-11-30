# Pebble A0 procurement review — 30 Nov 2026

**Partial estimate, not a build order.** The [engineering BOM](../exports/BOM.csv) lists one row per physical schematic designator. It uses [the schematic design table](../scripts/design.py) for values, KiCad footprints, population and requested MPNs. Exact public catalog listings are separate columns. Generic passives map only to a reviewed value/rating/footprint combination; an unrecognized exact schematic MPN is not silently substituted. `DNP`, `PCB_FEATURE` and `MANUAL_OPTION` rows have zero standard fitted quantity. Copper test/ISP/dock pads and mounting holes are not catalog parts.

From the repository root, with Python 3.10+ and no network dependencies:

```sh
python3 hardware/pcb/scripts/procurement.py --output hardware/pcb/exports/BOM.csv
python3 hardware/pcb/scripts/procurement.py --check --verify-xml --summary
python3 hardware/pcb/scripts/procurement.py --format jlc --verify-xml --output /tmp/Pebble-JLC-review-BOM.csv
```

`--verify-xml` checks that all refdes, values, footprints, schematic MPNs and DNP markers agree with KiCad's `exports/AirKVM-Pebble.xml`; it is not a package or PCB sign-off. The grouped JLC-format CSV contains only populated mappings independently found in the JLCPCB catalog; unresolved fitted references are printed to stderr and excluded. `--strict` turns missing mappings into exit 1 before emitting output. JLC library presence does not confirm stock, rotation, assembly service eligibility (including the J2 through-hole header), or mechanical fit. Do not upload this partial export as a production BOM. `generate_schematic.py` writes `Schematic-BOM.csv` separately.

## Prices and coverage

USD snapshot retrieved **2026-11-30 UTC**. Direct LCSC and JLCPCB links are in each mapped BOM row. Unit cost and availability are from the public LCSC product page data (`props.pageProps.webData` in `__NEXT_DATA__`: `productPriceList[].ladder`, `usdPrice`, `minBuyNumber`, `split`, and `stockNumber`). The headline/SEO price is often the highest-volume tier and is not used. JLCPCB's price and assembly inventory are separate and not estimated here. The script keeps the checked snapshot fixed until a maintainer explicitly refreshes it.

| Exact selected part | LCSC / JLC ID | 1 pc USD/unit | 5 pcs USD/unit | 10 pcs USD/unit | Lowest MOQ USD/unit |
| --- | --- | ---: | ---: | ---: | ---: |
| WCH CH582F | [C3001175](https://www.lcsc.com/product-detail/C3001175.html) | 1.1355 | 1.1355 | 0.9583 | 1.1355 at 1 |
| Espressif ESP32-S3-MINI-1-N8 | [C2913206](https://www.lcsc.com/product-detail/C2913206.html) | 4.7617 | 4.7617 | 4.1895 | 4.7617 at 1 |
| Samsung CL05B104KO5NNNC, 100 nF X7R | [C1525](https://www.lcsc.com/product-detail/C1525.html) | — | — | — | 0.0029 at 100 |
| Hirose U.FL-R-SMT-1(10) | [C88373](https://www.lcsc.com/product-detail/C88373.html) | — | 0.2095 | 0.2095 | 0.2095 at 5 |

A blank price means no listed purchasable exact-quantity tier (e.g. an MOQ or order multiple) or no verified quote. Catalog prices for zero-stock items are reference prices only. The summary combines identical IDs, rounds each order up to MOQ/order multiple, and selects the applicable tier. `Priced material` counts only the parts used, even if their listing is unavailable on the snapshot; `stock-qualified MOQ cart` counts full purchase quantities including surplus and omits lines without sufficient snapshot stock. The two totals have different coverage. Neither includes PCB fabrication, optional OLED, off-board battery/NTC/harness, external antennas/pigtails, dock/enclosure hardware, freight, tax, assembly, scrap or setup/feeder costs.

| Boards | Priced material | Fit refs covered | Stock-qualified MOQ cart | Fit refs covered |
| ---: | ---: | ---: | ---: | ---: |
| 1 | $22.20 | 119 / 124 | $30.03 | 111 / 124 |
| 5 | $107.46 | 119 / 124 | $105.10 | 111 / 124 |
| 10 | $193.18 | 119 / 124 | $148.46 | 107 / 124 |

The lower 10-board cart total does not mean it is cheaper to build: it omits the four CH582F refs per board entirely because the catalog snapshot could not fill the full line.

## Order blockers and alternatives

- **R20**: exact 312 kΩ, ±1%, 0402 order code not verified. A 316 kΩ part such as [Yageo RC0402FR-07316KL](https://www.lcsc.com/product-detail/C185427.html) changes the programmed voltage; it is not a drop-in sourcing substitution. Change the schematic and recalculate the feedback tolerance if this option is approved.
- **Y100–Y400**: [LIMING 3225-32-9-10-10/A, C2981707](https://www.lcsc.com/product-detail/C2981707.html) is a verified catalog candidate, not the final selection. Its [manufacturer drawing](https://datasheet.lcsc.com/datasheet/pdf/275ffff9a5a30e490c8e8f45891955b2.pdf?productCode=C2981707) specifies fundamental mode, max. 50 Ω ESR at 32 MHz, pads 1/3 active and pads 2/4 case ground; the listing specifies 9 pF. Snapshot $0.1047/unit at 5, no one-piece tier. Confirm drive/loading, oscillator startup, frequency error and land pattern against the [WCH datasheet](https://file.wch.cn/download/file?id=353) before approving.
- **D1/D2**: Exact onsemi SS14FL has zero immediate LCSC stock and is [listed obsolete by DigiKey](https://www.digikey.com/en/products/detail/onsemi/SS14FL/5305065). [Diodes B240S1F-7, C3001607](https://www.lcsc.com/product-detail/C3001607.html) is a catalog-verified 40 V, 2 A SOD-123F candidate, not approved as a drop-in. Check forward voltage and thermal/leakage budgets and compare the [land and polarity drawing](https://www.diodes.com/datasheet/download/B240S1F.pdf). Plain `SS14` in SMA is not the same footprint.
- **J1 / U2** have exact cut-tape channels outside LCSC: [GCT USB4105-GF-A at DigiKey](https://www.digikey.com/en/products/detail/gct/USB4105-GF-A/11198441) and [TI TPD2E2U06DCKR at DigiKey](https://www.digikey.com/en/products/detail/texas-instruments/TPD2E2U06DCKR/11502208). Different USB-C connector shells, stakes and pad rows are not interchangeable just because both are 16-contact USB 2.0.
- **J2**: [JST PH drawing](https://www.jst.com/wp-content/uploads/2025/06/ePH.pdf) confirms the three-contact top-entry `B3B-PH-K-S` and 2 mm pitch with Ø0.70–0.80 mm hole range; the KiCad vertical 3-pin footprint has Ø0.75 mm drills. Verify battery harness polarity and the actual assembly process. The protected cell itself is off-board.
- **J3**: optional direct-solder display, no separate header charged. The [Ronboe family product page](https://www.ronboe.com/shop/mc042gx/) lists the white `MC042GW` SKU and advertises $1.30 for the family (vendor listing, not a one-piece checkout quote). Confirm the received module's pin order, pitch, orientation and display driver compatibility; the price is outside the board subtotal.
- **U1 alternative**: [ESP32-S3-MINI-1-N4R2, C3013941](https://www.lcsc.com/product-detail/C3013941.html) uses the same PCB-antenna land pattern per the [Espressif module datasheet](https://documentation.espressif.com/esp32-s3-mini-1_mini-1u_datasheet_en.html) but has 4 MB flash and 2 MB PSRAM instead of 8 MB flash with no PSRAM. Review firmware builds/partitions and RF clearances before substituting. The external antenna `-1U` is not approved. The 1 µF and regulator-capacitor alternate IDs in the BOM retain matching nominal capacitance/rating/size; validate DC-bias and effective capacitance before changing them.
- **10-board stock check:** four CH582F per board need 40 parts; LCSC returned only 24 available at the capture. Do not treat partial stock coverage as a complete 10-board quote.
