# Host fault injection

These counts come from executing the actual portable C modules. The fixture simulates UART, rails and flash; no hardware was flashed.

| Campaign | Passed | Attempts | Rate |
| --- | ---: | ---: | ---: |
| HID truncation | 8,192 | 8,192 | 100.00% |
| HID CRC/header bit flip | 8,192 | 8,192 | 100.00% |
| HID release / enable scheduling | 8,192 | 8,192 | 100.00% |
| CH flash cut sweep + clean retry | 600 | 600 | 100.00% |
| CH mixed faults + clean retry | 1,000 | 1,000 | 100.00% |
| S3 OTA upload / storage faults | 10,000 | 10,000 | 100.00% |
| S3 rapid-reboot / rollback model | 30,000 | 30,000 | 100.00% |
| S3 boot health and deadlines | 4,000 | 4,000 | 100.00% |
| S3 PAIR bounce / tick wrap | 4,000 | 4,000 | 100.00% |

A HID send result proves only a local write and drain. The scheduling suite serializes release/enable order as required by the core, injects loss of readiness between route and write, tests button bounce and hold-at-boot suppression, and verifies other channels do not receive the release. It does not test concurrent calls into non-reentrant code or guarantee release on a physical BLE peer.

CH recovery means it refused to boot an invalid app. Some cuts leave the old or complete new image usable. Every scenario then uses a complete clean pass, not a statistical assumption that blind retries always get through. The flash model permits torn operations within the requested erase or program unit, not arbitrary damage elsewhere.

ESP OTA exercises actual streaming validation with a fake storage adapter; the reboot harness checks the recovery selector and models ESP-IDF OTA state transitions, not execution of the ROM or the IDF flash driver.

## Raw deterministic results

```text
seed=0x58f32a01 HID truncation=2048/2048 CRC/header bit flip=2048/2048 serialized release/enable/power-loss=2048/2048
seed=0x58f32a02 HID truncation=2048/2048 CRC/header bit flip=2048/2048 serialized release/enable/power-loss=2048/2048
seed=0x58f32a03 HID truncation=2048/2048 CRC/header bit flip=2048/2048 serialized release/enable/power-loss=2048/2048
seed=0x58f32a04 HID truncation=2048/2048 CRC/header bit flip=2048/2048 serialized release/enable/power-loss=2048/2048
power-cut sweep: operations=75 cuts=600 old=1 recovery=597 committed=2 partial_boots=0 retries_ok=600
random faults: seed=0x582f2026 trials=1000 blank=498 installed=502 cuts=641 no_cut=359 old=74 recovery=564 committed=3 partial_boots=0 retries_ok=1000
random fault breakdown: metadata_erase=7 app_erase=11 app_program=269 metadata_program=20 commit_program=8 uart_power_cut=326 dropped=2629 corrupt=2745 truncated=2719 duplicated=2587
pebble: route and wire frames, neutral release, confirmed power-off and button tests passed
pebble recovery SHA-256: 4 known-answer vectors + malformed hex passed
pebble randomized OTA faults: seed=0x514afed0 count=10000, abortive reboot=831, passed=814, select uncertain=1695
pebble randomized rapid-reboot model: seed=0x75b00823 count=30000, button factory=7431, streak factory=10619, trials=4385, confirmed=1446, rolled back=2249
pebble randomized probation: seed=0x0368c877 count=4000, passed=982, rejected=3018
pebble randomized PAIR bounce/wrap: seed=0x5e44d091 count=4000, single=4027, double=988
```
