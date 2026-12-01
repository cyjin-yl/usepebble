#!/usr/bin/env python3
"""Compile and link the real CH582F target with the locked WCH dependencies."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LOCK = json.loads((HERE / "dependencies.json").read_text())


def run(argv):
    completed = subprocess.run(list(map(str, argv)), text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if completed.returncode:
        raise RuntimeError(completed.stdout + "\nCommand: " + " ".join(map(str, argv)))
    if completed.stdout.strip():
        print(completed.stdout.strip())
    return completed.stdout


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--toolchain", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "build/ch582f")
    args = parser.parse_args()
    sdk, toolchain, out = args.sdk.resolve(), args.toolchain.resolve(), args.output.resolve()
    commit = subprocess.check_output(["git", "-C", sdk, "rev-parse", "HEAD"], text=True).strip()
    if commit != LOCK["sdk_commit"]:
        raise SystemExit(f"WCH SDK must be {LOCK['sdk_commit']}, got {commit}")
    if subprocess.check_output(["git", "-C", sdk, "status", "--porcelain", "--untracked-files=no"], text=True).strip():
        raise SystemExit("WCH SDK tracked files are modified; use a clean locked checkout.")
    prefix = toolchain / "bin/riscv-none-embed-"
    gcc = Path(str(prefix) + "gcc")
    if sha(gcc) != LOCK["compiler_sha256"]:
        raise SystemExit("WCH GCC binary differs from the locked Linux x86-64 compiler.")
    out.mkdir(parents=True, exist_ok=True)
    source = sdk / "EVT/EXAM/SRC"
    ble = sdk / "EVT/EXAM/BLE"
    app_sources = [ROOT / "src/pebble_hid.c", ROOT / "src/hid.c", ROOT / "src/ch582_runtime.c",
                   HERE / "pebble_gatt.c", HERE / "main.c"]
    sdk_sources = [source / "Startup/startup_CH583.S", source / "RVMSIS/core_riscv.c", ble / "HAL/RTC.c"]
    sdk_sources += [source / f"StdPeriphDriver/CH58x_{driver}.c" for driver in
                    ("adc", "clk", "flash", "gpio", "pwr", "sys", "uart1")]
    includes = [ROOT / "include", HERE, source / "StdPeriphDriver/inc", source / "RVMSIS",
                ble / "LIB", ble / "HAL/include"]
    flags = ["-march=rv32imac", "-mabi=ilp32", "-mcmodel=medany", "-msmall-data-limit=8", "-mno-save-restore",
             "-Os", "-g", "-ffunction-sections", "-fdata-sections", "-fno-common", "-std=gnu11",
             "-fno-strict-aliasing", "-Wall", "-Wextra", "-Wno-unused-parameter", "-DCLK_OSC32K=1",
             "-DFREQ_SYS=60000000", f"-fdebug-prefix-map={ROOT}=pebble", f"-fdebug-prefix-map={sdk}=wch-sdk"]
    flags += [f"-I{include}" for include in includes]
    objects = []

    def compile_one(item):
        index, path = item
        obj = out / f"{index:02}_{path.stem}.o"
        extra = ["-Werror"] if path in app_sources else []
        run([gcc, *flags, *extra, "-c", path, "-o", obj])
        return obj

    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(compile_one, item) for item in enumerate(app_sources + sdk_sources)]
        failures = []
        for future in futures:
            try:
                objects.append(future.result())
            except RuntimeError as error:
                failures.append(str(error))
        if failures:
            raise SystemExit("\n".join(failures))
    elf = out / "pebble-ch582f-standalone.elf"
    binary = elf.with_suffix(".bin")
    ihex = elf.with_suffix(".hex")
    libraries = [ble / "LIB/LIBCH58xBLE.a", source / "StdPeriphDriver/libISP583.a"]
    run([gcc, *flags, "-nostartfiles", "--specs=nano.specs", "--specs=nosys.specs", "-T", HERE / "Link.ld",
         "-Wl,--gc-sections", "-Wl,--print-memory-usage", f"-Wl,-Map={elf.with_suffix('.map')}",
         "-o", elf, *objects, "-Wl,--start-group", *libraries, "-lc", "-lm", "-lgcc", "-Wl,--end-group"])
    run([str(prefix) + "objcopy", "-O", "binary", elf, binary])
    run([str(prefix) + "objcopy", "-O", "ihex", elf, ihex])
    size = run([str(prefix) + "size", elf])
    symbols = run([str(prefix) + "nm", "-u", elf])
    if symbols.strip():
        raise SystemExit("Target contains unresolved symbols")
    content = elf.read_bytes()
    if content[:6] != b"\x7fELF\x01\x01":
        raise SystemExit("Expected a little-endian ELF32 target")
    entry, headers = struct.unpack_from("<II", content, 24)
    header_size, header_count = struct.unpack_from("<HH", content, 42)
    flash_end = 0
    for index in range(header_count):
        kind, _, _, physical, file_size, _, _, _ = struct.unpack_from("<8I", content, headers + index * header_size)
        if kind == 1 and file_size:
            if physical + file_size > 448 * 1024:
                raise SystemExit("Load image extends outside user CodeFlash")
            flash_end = max(flash_end, physical + file_size)
    if entry != 0 or binary.stat().st_size != flash_end:
        raise SystemExit("Standalone target must start at zero and contain only CodeFlash load data")
    defined = subprocess.check_output([str(prefix) + "nm", "-n", elf], text=True)
    addresses = {line.split()[2]: int(line.split()[0], 16) for line in defined.splitlines() if len(line.split()) == 3}
    ram_gap = addresses["_susrstack"] - addresses["_ebss"]
    if ram_gap < 0:
        raise SystemExit("Static RAM overlaps the reserved stack")
    manifest = {**LOCK, "status": "cross-compiled-not-hardware-qualified", "flash_origin": "0x00000000",
                "artifacts": {p.name: {"sha256": sha(p), "bytes": p.stat().st_size} for p in (elf, binary, ihex)},
                "sdk_libraries": {p.name: sha(p) for p in libraries}, "size_output": size.strip(),
                "source_sha256": {str(p.relative_to(ROOT)): sha(p) for p in app_sources +
                    [ROOT / "include/pebble_hid.h", ROOT / "include/ch582_runtime.h",
                     HERE / "pebble_gatt.h", HERE / "CONFIG.h"]},
                "linker_script_sha256": sha(HERE / "Link.ld"),
                "flash_load_end_exclusive": hex(flash_end), "flash_free_bytes": 448 * 1024 - flash_end,
                "reserved_stack_bytes": addresses["_eusrstack"] - addresses["_susrstack"],
                "static_ram_to_stack_gap_bytes": ram_gap,
                "dataflash_physical_range": ["0x00077000", "0x000773ff"],
                "hardware_flashed": False, "hardware_pairing_verified": False}
    (out / "build-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for name in ("WCH-LICENSE.txt", "NOTICE.md"):
        shutil.copyfile(HERE / name, out / name)
    license_dir = out / "runtime-licenses"
    license_dir.mkdir(exist_ok=True)
    for relative in ("gcc-8.2.0/COPYING.RUNTIME", "gcc-8.2.0/COPYING3",
                     "newlib-3.0.0/COPYING.NEWLIB", "newlib-3.0.0/COPYING.LIBGLOSS"):
        shutil.copyfile(toolchain / "distro-info/licenses" / relative, license_dir / relative.replace("/", "-"))
    print(f"Built {elf}")


if __name__ == "__main__":
    main()
