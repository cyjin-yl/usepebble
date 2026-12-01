CC ?= cc
AR ?= ar
CFLAGS ?= -Os -g
BUILD_DIR ?= build
WARNINGS = -std=c11 -Wall -Wextra -Wpedantic -Werror
CORE = $(BUILD_DIR)/pebble_hid.o $(BUILD_DIR)/hid.o
BOOT = $(BUILD_DIR)/bootloader.o

.PHONY: all test test-faults test-target target-deps target-ch582f clean
all: $(BUILD_DIR)/libpebble.a $(BUILD_DIR)/libpebble-boot.a

$(BUILD_DIR):
	mkdir -p $@

$(BUILD_DIR)/%.o: src/%.c include/pebble_hid.h | $(BUILD_DIR)
	$(CC) -Iinclude $(CPPFLAGS) $(CFLAGS) $(WARNINGS) -c $< -o $@

$(BUILD_DIR)/libpebble.a: $(CORE)
	$(AR) rcs $@ $^

$(BUILD_DIR)/test_core: tests/test_core.c $(BUILD_DIR)/libpebble.a
	$(CC) -Iinclude $(CPPFLAGS) $(CFLAGS) $(WARNINGS) $(LDFLAGS) -o $@ $^ $(LDLIBS)

$(BOOT): src/bootloader.c include/bootloader.h Makefile | $(BUILD_DIR)
	$(CC) -Iinclude $(CPPFLAGS) $(CFLAGS) $(WARNINGS) -ffreestanding -c $< -o $@

$(BUILD_DIR)/libpebble-boot.a: $(BOOT)
	$(AR) rcs $@ $^

$(BUILD_DIR)/test_bootloader: tests/test_bootloader.c include/bootloader.h $(BUILD_DIR)/libpebble-boot.a
	$(CC) -Iinclude $(CPPFLAGS) $(CFLAGS) $(WARNINGS) $(LDFLAGS) -o $@ $< $(BUILD_DIR)/libpebble-boot.a $(LDLIBS)

$(BUILD_DIR)/test_ch582_runtime: tests/test_ch582_runtime.c src/ch582_runtime.c include/ch582_runtime.h include/pebble_hid.h | $(BUILD_DIR)
	$(CC) -Iinclude $(CPPFLAGS) $(CFLAGS) $(WARNINGS) $(LDFLAGS) -o $@ tests/test_ch582_runtime.c src/ch582_runtime.c $(LDLIBS)

test: $(BUILD_DIR)/test_core $(BUILD_DIR)/test_bootloader $(BUILD_DIR)/test_ch582_runtime
	$(abspath $(BUILD_DIR)/test_core)
	$(abspath $(BUILD_DIR)/test_bootloader)
	$(abspath $(BUILD_DIR)/test_ch582_runtime)

test-faults: $(BUILD_DIR)/test_bootloader
	$(abspath $(BUILD_DIR)/test_bootloader) --faults-only

WCH_SDK_ROOT ?= $(CURDIR)/.deps/ch583
WCH_TOOLCHAIN_DIR ?= $(CURDIR)/.deps/wch_gcc_8_linux-8.2.0

$(BUILD_DIR)/test_ch582_gatt: tests/test_ch582_gatt.c target/ch582f/pebble_gatt.c target/ch582f/pebble_gatt.h src/hid.c | $(BUILD_DIR)
	$(CC) -Iinclude -Itarget/ch582f -I"$(WCH_SDK_ROOT)/EVT/EXAM/BLE/LIB" $(CPPFLAGS) $(CFLAGS) $(WARNINGS) $(LDFLAGS) -o $@ tests/test_ch582_gatt.c target/ch582f/pebble_gatt.c src/hid.c $(LDLIBS)

test-target: $(BUILD_DIR)/test_ch582_gatt
	$(abspath $(BUILD_DIR)/test_ch582_gatt)

target-deps:
	python3 target/ch582f/bootstrap.py

target-ch582f:
	python3 target/ch582f/build.py --sdk "$(WCH_SDK_ROOT)" --toolchain "$(WCH_TOOLCHAIN_DIR)" --output "$(BUILD_DIR)/ch582f"

clean:
	rm -rf -- $(BUILD_DIR)
