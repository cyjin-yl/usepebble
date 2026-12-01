CC ?= cc
AR ?= ar
CFLAGS ?= -Os -g
BUILD_DIR ?= build
HID_DIR := ../ch58x-hid
WARNINGS := -std=c11 -Wall -Wextra -Wpedantic -Werror
INCLUDES := -Iinclude -I$(HID_DIR)/include

.PHONY: all test clean
all: $(BUILD_DIR)/libpebble.a

$(BUILD_DIR):
	mkdir -p $@

$(BUILD_DIR)/pebble.o: $(HID_DIR)/include/pebble_hid.h
$(BUILD_DIR)/%.o: src/%.c include/pebble.h | $(BUILD_DIR)
	$(CC) $(INCLUDES) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) -c $< -o $@

$(BUILD_DIR)/pebble_hid.o: $(HID_DIR)/src/pebble_hid.c $(HID_DIR)/include/pebble_hid.h | $(BUILD_DIR)
	$(CC) $(INCLUDES) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) -c $< -o $@

$(BUILD_DIR)/ota.o $(BUILD_DIR)/sha256.o: include/pebble_ota.h
$(BUILD_DIR)/recovery.o: include/pebble_recovery.h

$(BUILD_DIR)/gateway.o: include/pebble_gateway.h
$(BUILD_DIR)/libpebble.a: $(addprefix $(BUILD_DIR)/,pebble.o gateway.o button.o ota.o sha256.o recovery.o pebble_hid.o)
	$(AR) rcs $@ $^

$(BUILD_DIR)/test_pebble: tests/test_pebble.c include/pebble.h $(BUILD_DIR)/libpebble.a
	$(CC) $(INCLUDES) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) $(LDFLAGS) -o $@ $< $(BUILD_DIR)/libpebble.a $(LDLIBS)

$(BUILD_DIR)/test_recovery: tests/test_recovery.c include/pebble_ota.h include/pebble_recovery.h $(BUILD_DIR)/libpebble.a
	$(CC) $(INCLUDES) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) $(LDFLAGS) -o $@ $< $(BUILD_DIR)/libpebble.a $(LDLIBS)

$(BUILD_DIR)/test_gateway: tests/test_gateway.c include/pebble_gateway.h $(BUILD_DIR)/libpebble.a
	$(CC) $(INCLUDES) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) $(LDFLAGS) -o $@ $< $(BUILD_DIR)/libpebble.a $(LDLIBS)

test: $(BUILD_DIR)/test_pebble $(BUILD_DIR)/test_recovery $(BUILD_DIR)/test_gateway
	$(abspath $(BUILD_DIR)/test_pebble)
	$(abspath $(BUILD_DIR)/test_recovery)
	$(abspath $(BUILD_DIR)/test_gateway)

clean:
	rm -rf -- $(BUILD_DIR)
