# Target dependency notices

This target links WCH's `LIBCH58xBLE.a` and `libISP583.a` and compiles selected
startup, peripheral and RTC sources from
[`openwch/ch583`](https://github.com/openwch/ch583/tree/bd508ad7ceed48377619837051412a651952857f),
commit `bd508ad7ceed48377619837051412a651952857f`.

Copyright (c) 2021 Nanjing Qinheng Microelectronics Co., Ltd. The upstream
source-file notices restrict the software, modified or not, and binary to
microcontrollers manufactured by Nanjing Qinheng Microelectronics. This build
targets that manufacturer's **CH582F**. Keep these notices with redistributed
firmware. The repository's Apache-2.0 license is retained as `WCH-LICENSE.txt`;
the dependency checkout preserves each upstream file's own notice.

`Link.ld` is adapted from the SDK linker script to reserve a 4 KiB stack and
assert RAM separation. `main.c` follows the public WCH initialization sequence,
with Pebble's checked storage callbacks and board-specific runtime. The original
SDK itself is not modified. The Pebble GATT service and portable runtime are
project code rather than copies of WCH's HID keyboard example.

The Linux compiler archive and checksum are those published in WCH's official
Arduino board-manager index. The archive contains GNU GCC/binutils, runtime and
C library licenses. Dependency installation keeps their complete distribution;
no toolchain binaries are vendored into this repository. The compiler executable
is checked against the pinned fingerprint before every target build. Compiler
runtime exceptions and C library notices remain applicable to linked artifacts.
