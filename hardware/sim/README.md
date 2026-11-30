# Pebble A0 simulation and verification

These are executable engineering models of the checked A0 board and host-executed firmware fault fixtures. **They are not bench measurements, field reliability percentages, USB compliance, or proof that the board can be fabricated safely.** The circuit reports list assumptions and what to measure next.

| Campaign | Working inputs | Numerical results / shareable image |
| --- | --- | --- |
| Power path and 4 × CH582F load transients | [`power.cir`](power.cir), [`power.py`](power.py) | [Power report](power-results.md) · [3.3 V rail transient](power-rail-transient.png) |
| USB FS, UART and battery ADC | [`si_run.py`](si_run.py), [`si_geometry.py`](si_geometry.py), [`si_models.py`](si_models.py) | [SI report](signal-results.md) · [USB](si_usb.png) · [UART](si_uart.png) · [ADC](si_adc.png) · [numerical JSON](si_metrics.json) |
| UART/HID, ESP OTA and CH resident updates | [`hid-faults.c`](hid-faults.c), [`faults.py`](faults.py), [ESP32-S3](../../firmware/pebble-s3/), [CH582F](../../firmware/ch58x-hid/) | [Fault report and deterministic seeds](fault-results.md) · [Fault injection results](firmware-fault-injection.png) |

## Reproduce

Requires ngspice, Python with NumPy and Matplotlib, a C11 compiler and GNU Make. The power and signal-integrity scripts run ngspice transient analyses (tested with version 45), rather than rendering precomputed waveforms. From the repository root, for example:

```sh
nix shell --impure --expr 'let p = (builtins.getFlake "nixpkgs").legacyPackages.${builtins.currentSystem}; in [ p.ngspice (p.python3.withPackages (x: [ x.numpy x.matplotlib ])) ]' \
  -c sh -ec '
    out=$(mktemp -d)
    python3 hardware/sim/power.py --out "$out/power"
    python3 hardware/sim/si_run.py --out "$out/signal"
    python3 hardware/sim/faults.py --output "$out/faults"
    printf "Simulation results: %s\n" "$out"
  '
```

The output flags keep regenerated files out of the checked-in simulation directory. Omit them to refresh the checked-in results.

For quick host checks, `sh hardware/sim/run-hid-faults.sh` runs the serialized S3-transmitter / button / CH58x-receiver campaign, and `sh hardware/sim/run-ch-packer.sh` verifies that Python-packed frames are accepted by the C loader but that a truncated stream cannot commit. The two firmware Makefiles also run the normal suites (`make -C firmware/pebble-s3 test` and `make -C firmware/ch58x-hid test`). For update implementation and recovery procedures, see [Firmware flashing and anti-brick](../../docs/firmware-flashing-anti-brick.md).
