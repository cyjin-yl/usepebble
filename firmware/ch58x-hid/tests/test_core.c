#include "airkvm.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static const uint8_t keyboard[] = {
    0xa5, 0x5a, 1, 1, 8, 0, 2, 0, 4, 0, 0, 0, 0, 0, 0x89, 0x9c,
};
static const uint8_t mouse[] = { 0xa5, 0x5a, 1, 2, 4, 0, 5, 0x80, 0x7f, 0xff, 0x27, 0x91 };
static const uint8_t pen[] = { 0xa5, 0x5a, 1, 3, 5, 0, 3, 0xff, 0x7f, 0, 0, 0xcb, 0x13 };
static const uint8_t pair[] = { 0xa5, 0x5a, 1, 0x10, 0, 0, 0x17, 0xb1 };
static const uint8_t clear[] = { 0xa5, 0x5a, 1, 0x11, 0, 0, 0x27, 0x86 };
static const uint8_t select_two[] = { 0xa5, 0x5a, 1, 0x12, 1, 0, 2, 0xe0, 0x5a };

struct fake_hal {
    bool usb;
    uint8_t ready_ble_slot;
    bool can_clear;
    unsigned clears;
    unsigned mode_changes;
    enum ak_ble_mode mode;
    uint8_t mode_slot;
    unsigned sent;
    enum ak_transport transport;
    uint8_t id;
    uint8_t data[AK_MAX_PAYLOAD];
    size_t len;
};

static bool usb_ready(void *ctx) { return ((struct fake_hal *)ctx)->usb; }
static bool ble_ready(void *ctx, uint8_t slot)
{
    return ((struct fake_hal *)ctx)->ready_ble_slot == slot;
}
static void hid_send(void *ctx, enum ak_transport transport, uint8_t id,
                     const uint8_t *payload, size_t len)
{
    struct fake_hal *f = ctx;
    ++f->sent;
    f->transport = transport;
    f->id = id;
    f->len = len;
    assert(len <= sizeof(f->data));
    memcpy(f->data, payload, len);
}
static void ble_configure(void *ctx, enum ak_ble_mode mode, uint8_t slot)
{
    struct fake_hal *f = ctx;
    ++f->mode_changes;
    f->mode = mode;
    f->mode_slot = slot;
}
static bool ble_clear(void *ctx)
{
    struct fake_hal *f = ctx;
    ++f->clears;
    return f->can_clear;
}

static const struct ak_hal hal = { usb_ready, ble_ready, hid_send, ble_configure, ble_clear };
#define FEED(core, a) ak_core_receive((core), (a), sizeof(a))

static void fix_crc(uint8_t *frame, size_t len)
{
    uint16_t crc = ak_crc16_ccitt_false(frame + 2, len - 4u);
    frame[len - 2u] = (uint8_t)crc;
    frame[len - 1u] = (uint8_t)(crc >> 8);
}

static void test_reports(void)
{
    struct fake_hal f = { .usb = true, .ready_ble_slot = 2 };
    struct ak_core c;
    uint8_t stream[sizeof(mouse) + sizeof(pen)];
    assert(ak_crc16_ccitt_false((const uint8_t *)"123456789", 9) == 0x29b1);
    ak_core_init(&c, &hal, &f, 1u << 2, 2);
    assert(f.mode == AK_BLE_RECONNECT && f.mode_slot == 2);
    ak_core_receive(&c, keyboard, sizeof(keyboard) - 1u);
    assert(f.sent == 0);
    ak_core_receive(&c, keyboard + sizeof(keyboard) - 1u, 1);
    assert(f.sent == 1 && f.id == AK_REPORT_KEYBOARD && f.len == AK_KEYBOARD_LEN);
    assert(f.transport == AK_USB && memcmp(f.data, keyboard + 6, f.len) == 0);
    uint8_t packet[9];
    assert(ak_usb_input_packet(packet, sizeof(packet), f.id, f.data, f.len) == 9);
    assert(packet[0] == 1 && memcmp(packet + 1, f.data, f.len) == 0);
    assert(ak_usb_input_packet(packet, 8, f.id, f.data, f.len) == 0);
    assert(ak_usb_input_packet(packet, sizeof(packet), 0, f.data, f.len) == 0);
    assert(ak_usb_input_packet(packet, sizeof(packet), 2, f.data, f.len) == 0);

    f.usb = false;
    FEED(&c, mouse);
    assert(f.sent == 2 && f.transport == AK_BLE && f.id == AK_REPORT_MOUSE);
    assert(f.len == AK_MOUSE_LEN && memcmp(f.data, mouse + 6, f.len) == 0);
    memcpy(stream, mouse, sizeof(mouse));
    memcpy(stream + sizeof(mouse), pen, sizeof(pen));
    FEED(&c, stream);
    assert(f.sent == 4 && f.id == AK_REPORT_DIGITIZER && f.len == AK_DIGITIZER_LEN);
    assert(memcmp(f.data, pen + 6, f.len) == 0);
    uint8_t unoccupied[sizeof(select_two)];
    memcpy(unoccupied, select_two, sizeof(unoccupied));
    unoccupied[6] = 0;
    fix_crc(unoccupied, sizeof(unoccupied));
    FEED(&c, unoccupied);
    assert(f.mode == AK_BLE_IDLE && f.mode_slot == AK_NO_SLOT);
    FEED(&c, keyboard);
    assert(f.sent == 4);
}

static void test_resync_and_validation(void)
{
    struct fake_hal f = { .usb = true };
    struct ak_core c;
    ak_core_init(&c, &hal, &f, 0, AK_NO_SLOT);
    const uint8_t noise[] = {
        0xff, 0x5a, 0xa5, 0x5a, 2, 0xa5, 0x5a, 1, 0xff,
        0xa5, 0x5a, 1, 1, 0xff, 0xff, 0xa5, 0x5a, 1, 1, 8, 0xff, 0xa5,
    };
    FEED(&c, noise);
    FEED(&c, mouse);
    assert(f.sent == 1);
    uint8_t report[sizeof(pen)];
    memcpy(report, pen, sizeof(pen));
    report[sizeof(report) - 1u] ^= 1u;
    FEED(&c, report);
    assert(f.sent == 1);

    memcpy(report, pen, sizeof(pen));
    report[6] = 0x83; /* reserved flags */
    fix_crc(report, sizeof(report));
    FEED(&c, report);
    report[6] = 3;
    report[8] = 0x80; /* coordinate outside 0..32767 */
    fix_crc(report, sizeof(report));
    FEED(&c, report);
    uint8_t keys[sizeof(keyboard)];
    memcpy(keys, keyboard, sizeof(keys));
    keys[7] = 1; /* nonzero keyboard reserved byte */
    fix_crc(keys, sizeof(keys));
    FEED(&c, keys);
    assert(f.sent == 1);

    /* Embedded SOF in valid payload isn't mistaken for framing. */
    keys[7] = 0;
    keys[8] = AK_SOF_FIRST;
    keys[9] = AK_SOF_SECOND;
    fix_crc(keys, sizeof(keys));
    FEED(&c, keys);
    assert(f.sent == 2);

    /* Truncated frame may consume a new SOF before CRC rejects it. */
    ak_core_receive(&c, keyboard, sizeof(keyboard) - 4u);
    FEED(&c, mouse);
    assert(f.sent == 3 && f.id == AK_REPORT_MOUSE);

    ak_core_receive(&c, keyboard, 7);
    ak_core_uart_reset(&c);
    ak_core_receive(&c, keyboard + 7, sizeof(keyboard) - 7u);
    assert(f.sent == 3);
    FEED(&c, keyboard);
    assert(f.sent == 4);
}

static void test_pairing(void)
{
    struct fake_hal f = { .ready_ble_slot = 2 };
    struct ak_core c;
    ak_core_init(&c, &hal, &f, 1u << 2, 0);
    assert(f.mode == AK_BLE_IDLE && f.mode_slot == AK_NO_SLOT);
    assert(!ak_core_bond_saved(&c, 2));
    FEED(&c, select_two);
    assert(f.mode == AK_BLE_RECONNECT && f.mode_slot == 2);
    FEED(&c, pair);
    assert(f.mode == AK_BLE_PAIRING && f.mode_slot == 0);
    assert(!ak_core_bond_saved(&c, 1));
    FEED(&c, mouse);
    assert(f.sent == 0);
    ak_core_tick(&c, AK_PAIRING_MS - 1u);
    assert(f.mode == AK_BLE_PAIRING);
    unsigned changes = f.mode_changes;
    FEED(&c, pair);
    assert(f.mode_changes == changes);
    ak_core_tick(&c, AK_PAIRING_MS - 1u);
    assert(f.mode == AK_BLE_PAIRING);
    ak_core_tick(&c, 1);
    assert(f.mode == AK_BLE_RECONNECT && f.mode_slot == 2);
    assert(!ak_core_bond_saved(&c, 0));

    FEED(&c, pair);
    assert(ak_core_bond_saved(&c, 0));
    assert(f.mode == AK_BLE_RECONNECT && f.mode_slot == 0);
    FEED(&c, pair);
    assert(f.mode == AK_BLE_PAIRING && f.mode_slot == 1);
    uint8_t bad_slot[sizeof(select_two)];
    memcpy(bad_slot, select_two, sizeof(bad_slot));
    bad_slot[6] = 255;
    fix_crc(bad_slot, sizeof(bad_slot));
    FEED(&c, bad_slot);
    assert(f.mode == AK_BLE_PAIRING);
    FEED(&c, select_two);
    assert(f.mode == AK_BLE_RECONNECT && f.mode_slot == 2);
    FEED(&c, pair);
    FEED(&c, clear);
    assert(f.clears == 1 && f.mode == AK_BLE_PAIRING);
    f.can_clear = true;
    FEED(&c, clear);
    assert(f.clears == 2 && f.mode == AK_BLE_IDLE);
    FEED(&c, select_two);
    assert(f.mode == AK_BLE_IDLE);

    ak_core_init(&c, &hal, &f, 0xff, 2);
    changes = f.mode_changes;
    FEED(&c, pair);
    assert(f.mode_changes == changes && f.mode == AK_BLE_RECONNECT);
}

static void test_descriptors(void)
{
    size_t bits[4] = { 0 };
    unsigned collections = 0;
    uint8_t count = 0, size = 0, id = 0;
    for (size_t i = 0; i < ak_hid_report_map_len;) {
        uint8_t item = ak_hid_report_map[i++];
        size_t len = (item & 3u) == 3u ? 4u : item & 3u;
        assert(i + len <= ak_hid_report_map_len);
        uint8_t first = len ? ak_hid_report_map[i] : 0;
        switch (item & 0xfcu) {
        case 0x74: size = first; break;
        case 0x84: id = first; break;
        case 0x94: count = first; break;
        case 0x80:
            assert(id >= 1 && id <= 3 && collections > 0);
            bits[id] += size * count;
            break;
        case 0xa0: ++collections; break;
        case 0xc0: assert(collections > 0); --collections; break;
        default: break;
        }
        i += len;
    }
    assert(!collections);
    for (size_t i = 0; i < 3; ++i) {
        const struct ak_ble_report_ref *ref = &ak_ble_input_reports[i];
        assert(ref->id == i + 1 && ref->type == 1);
        assert(bits[ref->id] == 8u * ref->length);
    }
    assert(ak_usb_config_descriptor_len == 34);
    assert(ak_usb_config_descriptor[2] == ak_usb_config_descriptor_len);
    assert(ak_usb_config_descriptor[3] == 0);
    assert(ak_usb_config_descriptor[25] == (ak_hid_report_map_len & 0xff));
    assert(ak_usb_config_descriptor[26] == (ak_hid_report_map_len >> 8));
    assert(ak_usb_config_descriptor[29] == 0x81);
    assert(ak_usb_config_descriptor[31] >= AK_KEYBOARD_LEN + 1);
}

int main(void)
{
    test_reports();
    test_resync_and_validation();
    test_pairing();
    test_descriptors();
    puts("firmware: UART parser, HID reports/descriptors, and pairing tests passed");
    return 0;
}
