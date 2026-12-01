CC ?= cc
AR ?= ar
CFLAGS ?= -Os -g
BUILD_DIR ?= build
WARNINGS = -std=c11 -Wall -Wextra -Wpedantic -Werror
CORE = $(BUILD_DIR)/pebble_hid.o $(BUILD_DIR)/hid.o
BOOT = $(BUILD_DIR)/bootloader.o

.PHONY: all test test-faults clean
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

test: $(BUILD_DIR)/test_core $(BUILD_DIR)/test_bootloader
	$(abspath $(BUILD_DIR)/test_core)
	$(abspath $(BUILD_DIR)/test_bootloader)

test-faults: $(BUILD_DIR)/test_bootloader
	$(abspath $(BUILD_DIR)/test_bootloader) --faults-only

clean:
	rm -rf -- $(BUILD_DIR)
