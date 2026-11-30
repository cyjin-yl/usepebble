#include "airkvm.h"

uint16_t ak_crc16_ccitt_false(const uint8_t *data, size_t len)
{
    uint16_t crc = 0xffffu;
    while (len--) {
        crc = (uint16_t)(crc ^ ((uint16_t)*data++ << 8));
        for (unsigned bit = 0; bit < 8u; ++bit) {
            const uint16_t poly = (crc & 0x8000u) ? 0x1021u : 0u;
            crc = (uint16_t)((crc << 1) ^ poly);
        }
    }
    return crc;
}

static uint16_t le16(const uint8_t *p)
{
    return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static int payload_length(uint8_t opcode)
{
    switch (opcode) {
    case AK_OP_KEYBOARD: return AK_KEYBOARD_LEN;
    case AK_OP_MOUSE: return AK_MOUSE_LEN;
    case AK_OP_DIGITIZER: return AK_DIGITIZER_LEN;
    case AK_OP_PAIR:
    case AK_OP_CLEAR_BONDS: return 0;
    case AK_OP_SELECT_BOND: return 1;
    default: return -1;
    }
}

static bool has_bond(const struct ak_core *c, uint8_t slot)
{
    return slot < AK_BOND_SLOTS && (c->bonds & (1u << slot));
}

static void configure_ble(const struct ak_core *c)
{
    if (!c->hal->ble_configure) {
        return;
    }
    if (c->pairing_ms) {
        c->hal->ble_configure(c->context, AK_BLE_PAIRING, c->pair_slot);
    } else if (has_bond(c, c->selected)) {
        c->hal->ble_configure(c->context, AK_BLE_RECONNECT, c->selected);
    } else {
        c->hal->ble_configure(c->context, AK_BLE_IDLE, AK_NO_SLOT);
    }
}

void ak_core_init(struct ak_core *c, const struct ak_hal *hal, void *context,
                  uint8_t bond_mask, uint8_t selected_slot)
{
    c->hal = hal;
    c->context = context;
    c->used = 0;
    c->pairing_ms = 0;
    c->bonds = (uint8_t)(bond_mask & ((1u << AK_BOND_SLOTS) - 1u));
    c->pair_slot = AK_NO_SLOT;
    c->selected = has_bond(c, selected_slot) ? selected_slot : AK_NO_SLOT;
    configure_ble(c);
}

static void stop_pairing(struct ak_core *c)
{
    c->pairing_ms = 0;
    c->pair_slot = AK_NO_SLOT;
    configure_ble(c);
}

void ak_core_tick(struct ak_core *c, uint32_t elapsed_ms)
{
    if (c->pairing_ms) {
        if (elapsed_ms >= c->pairing_ms) {
            stop_pairing(c);
        } else {
            c->pairing_ms -= elapsed_ms;
        }
    }
}

bool ak_core_bond_saved(struct ak_core *c, uint8_t slot)
{
    if (!c->pairing_ms || slot != c->pair_slot || slot >= AK_BOND_SLOTS) {
        return false;
    }
    c->bonds = (uint8_t)(c->bonds | (1u << slot));
    c->selected = slot;
    stop_pairing(c);
    return true;
}

static void start_pairing(struct ak_core *c)
{
    if (c->pairing_ms) {
        c->pairing_ms = AK_PAIRING_MS;
        return;
    }
    if (!c->hal->ble_configure) {
        return;
    }
    for (uint8_t slot = 0; slot < AK_BOND_SLOTS; ++slot) {
        if (!has_bond(c, slot)) {
            c->pair_slot = slot;
            c->pairing_ms = AK_PAIRING_MS;
            configure_ble(c);
            break;
        }
    }
}

static void send_hid(const struct ak_core *c, uint8_t report, const uint8_t *data,
                     size_t len)
{
    if (!c->hal->hid_send) {
        return;
    }
    /* Never mirror a report onto multiple hosts. */
    if (c->hal->usb_ready && c->hal->usb_ready(c->context)) {
        c->hal->hid_send(c->context, AK_USB, report, data, len);
    } else if (!c->pairing_ms && has_bond(c, c->selected) && c->hal->ble_ready &&
               c->hal->ble_ready(c->context, c->selected)) {
        c->hal->hid_send(c->context, AK_BLE, report, data, len);
    }
}

static void dispatch(struct ak_core *c, uint8_t opcode, const uint8_t *data)
{
    switch (opcode) {
    case AK_OP_KEYBOARD:
        if (data[1] == 0u) {
            send_hid(c, AK_REPORT_KEYBOARD, data, AK_KEYBOARD_LEN);
        }
        break;
    case AK_OP_MOUSE:
        send_hid(c, AK_REPORT_MOUSE, data, AK_MOUSE_LEN);
        break;
    case AK_OP_DIGITIZER:
        if ((data[0] & 0xfcu) == 0u && le16(data + 1) <= 32767u &&
            le16(data + 3) <= 32767u) {
            send_hid(c, AK_REPORT_DIGITIZER, data, AK_DIGITIZER_LEN);
        }
        break;
    case AK_OP_PAIR:
        start_pairing(c);
        break;
    case AK_OP_CLEAR_BONDS:
        if (c->hal->ble_clear_bonds && c->hal->ble_clear_bonds(c->context)) {
            c->bonds = 0;
            c->selected = AK_NO_SLOT;
            stop_pairing(c);
        }
        break;
    case AK_OP_SELECT_BOND:
        if (!has_bond(c, data[0])) {
            /* A following HID frame must not go to the previously selected peer. */
            if (c->selected != AK_NO_SLOT) {
                c->selected = AK_NO_SLOT;
                if (!c->pairing_ms) {
                    configure_ble(c);
                }
            }
        } else if (c->selected != data[0] || c->pairing_ms) {
            c->selected = data[0];
            stop_pairing(c);
        }
        break;
    }
}

static void discard_prefix(struct ak_core *c, size_t count)
{
    c->used -= count;
    for (size_t i = 0; i < c->used; ++i) {
        c->frame[i] = c->frame[i + count];
    }
}

static void parse(struct ak_core *c)
{
    while (c->used) {
        const uint8_t *f = c->frame;
        if (f[0] != AK_SOF_FIRST || (c->used >= 2u && f[1] != AK_SOF_SECOND) ||
            (c->used >= 3u && f[2] != AK_VERSION)) {
            discard_prefix(c, 1);
            continue;
        }
        if (c->used < 4u) {
            return;
        }
        const int expected = payload_length(f[3]);
        if (expected < 0 || (c->used >= 5u && f[4] != (uint8_t)expected) ||
            (c->used >= 6u && f[5] != 0u)) {
            discard_prefix(c, 1);
            continue;
        }
        const size_t n = (size_t)expected;
        const size_t size = 8u + n;
        if (c->used < size) {
            return;
        }
        if (ak_crc16_ccitt_false(f + 2, 4u + n) == le16(f + 6u + n)) {
            dispatch(c, f[3], f + 6);
            discard_prefix(c, size);
        } else {
            /* A fresh SOF might already be inside the rejected candidate. */
            discard_prefix(c, 1);
        }
    }
}

void ak_core_receive(struct ak_core *c, const uint8_t *data, size_t len)
{
    /* parse() always consumes or rejects a candidate of AK_MAX_FRAME bytes. */
    for (size_t i = 0; i < len; ++i) {
        c->frame[c->used++] = data[i];
        parse(c);
    }
}

void ak_core_uart_reset(struct ak_core *c)
{
    c->used = 0;
}
