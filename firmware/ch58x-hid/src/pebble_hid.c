#include "pebble_hid.h"
#include <string.h>

uint16_t ph_crc16_ccitt_false(const uint8_t *data, size_t len)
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
    case PH_OP_KEYBOARD: return PH_KEYBOARD_LEN;
    case PH_OP_MOUSE: return PH_MOUSE_LEN;
    case PH_OP_DIGITIZER: return PH_DIGITIZER_LEN;
    case PH_OP_PAIR:
    case PH_OP_CLEAR_BONDS:
    case PH_OP_DISCONNECT: return 0;
    case PH_OP_SELECT_BOND:
    case PH_OP_FORGET_BOND: return 1;
    default: return -1;
    }
}

static bool has_bond(const struct ph_core *c, uint16_t slot)
{
    return slot < c->capacity && (c->bonds[slot / 8u] & (1u << (slot % 8u)));
}

static void configure_ble(const struct ph_core *c)
{
    if (!c->hal || !c->capacity || c->blocked || !c->hal->ble_configure) {
        return;
    }
    if (c->pairing_ms) {
        c->hal->ble_configure(c->context, PH_BLE_PAIRING, c->pair_slot);
    } else if (has_bond(c, c->selected)) {
        c->hal->ble_configure(c->context, PH_BLE_RECONNECT, c->selected);
    } else {
        c->hal->ble_configure(c->context, PH_BLE_IDLE, PH_NO_SLOT);
    }
}

bool ph_core_init_registry(struct ph_core *c, const struct ph_hal *hal, void *context,
                          const uint8_t *bitmap, size_t bitmap_len,
                          uint16_t capacity, uint16_t selected_slot)
{
    memset(c, 0, sizeof(*c));
    c->hal = hal;
    c->context = context;
    c->selected = c->pair_slot = PH_NO_SLOT;
    c->blocked = true;
    if (!hal || !capacity || capacity > PH_BOND_SLOTS ||
        bitmap_len != (size_t)((capacity + 7u) / 8u) || !bitmap) return false;
    c->capacity = capacity;
    memcpy(c->bonds, bitmap, bitmap_len);
    if (capacity % 8u) c->bonds[bitmap_len - 1u] &= (uint8_t)((1u << (capacity % 8u)) - 1u);
    c->selected = has_bond(c, selected_slot) ? selected_slot : PH_NO_SLOT;
    c->blocked = false;
    configure_ble(c);
    return true;
}

void ph_core_init(struct ph_core *c, const struct ph_hal *hal, void *context,
                  uint8_t bond_mask, uint16_t selected_slot)
{
    /* Small-mask convenience initializer for legacy host fixtures. Products
     * must restore their complete store with ph_core_init_registry. */
    (void)ph_core_init_registry(c, hal, context, &bond_mask, 1, 4, selected_slot);
}

static bool quiesce(struct ph_core *c)
{
    if (!c->hal || !c->capacity) { c->blocked = true; return false; }
    if (c->selected == PH_NO_SLOT) { c->blocked = false; return true; }
    c->blocked = true;
    if (!c->hal->ble_release_disconnect ||
        !c->hal->ble_release_disconnect(c->context, c->selected)) return false;
    c->blocked = false;
    return true;
}

bool ph_core_disconnect(struct ph_core *c)
{
    if (!quiesce(c)) return false;
    c->selected = c->pair_slot = PH_NO_SLOT;
    c->pairing_ms = 0;
    configure_ble(c);
    return true;
}

bool ph_core_select_bond(struct ph_core *c, uint16_t slot)
{
    if (!has_bond(c, slot)) {
        /* Invalid selection must never leave subsequent input on the old peer. */
        (void)ph_core_disconnect(c);
        c->blocked = true;
        return false;
    }
    if (c->selected == slot && !c->pairing_ms && !c->blocked) return true;
    if (!quiesce(c)) return false;
    c->selected = slot;
    c->pair_slot = PH_NO_SLOT;
    c->pairing_ms = 0;
    c->blocked = false;
    configure_ble(c);
    return true;
}

bool ph_core_forget_bond(struct ph_core *c, uint16_t slot)
{
    if (!has_bond(c, slot) || !c->hal->ble_forget_bond) return false;
    if (c->selected == slot && !ph_core_disconnect(c)) return false;
    if (!c->hal->ble_forget_bond(c->context, slot)) return false;
    c->bonds[slot / 8u] &= (uint8_t)~(1u << (slot % 8u));
    return true;
}

static void stop_pairing(struct ph_core *c)
{
    c->pairing_ms = 0;
    c->pair_slot = PH_NO_SLOT;
    configure_ble(c);
}

void ph_core_tick(struct ph_core *c, uint32_t elapsed_ms)
{
    if (c->pairing_ms) {
        if (elapsed_ms >= c->pairing_ms) {
            stop_pairing(c);
        } else {
            c->pairing_ms -= elapsed_ms;
        }
    }
}

bool ph_core_bond_saved(struct ph_core *c, uint16_t slot)
{
    if (!c->pairing_ms || slot != c->pair_slot || slot >= c->capacity) {
        return false;
    }
    c->bonds[slot / 8u] |= (uint8_t)(1u << (slot % 8u));
    c->selected = slot;
    stop_pairing(c);
    return true;
}

static void start_pairing(struct ph_core *c)
{
    if (c->pairing_ms) {
        c->pairing_ms = PH_PAIRING_MS;
        return;
    }
    if (!c->hal || !c->capacity || !c->hal->ble_configure) {
        return;
    }
    /* An explicit pairing request can recover a rejected/unoccupied slot.
     * HID remains blocked until quiesce below confirms the previous peer is
     * released and disconnected; a failed/missing hook cannot start pairing. */
    for (uint16_t slot = 0; slot < c->capacity; ++slot) {
        if (!has_bond(c, slot)) {
            if (!quiesce(c)) return;
            c->pair_slot = slot;
            c->pairing_ms = PH_PAIRING_MS;
            configure_ble(c);
            break;
        }
    }
}

static void send_hid(const struct ph_core *c, uint8_t report, const uint8_t *data,
                     size_t len)
{
    if (!c->hal->hid_send) {
        return;
    }
    /* Never mirror a report onto multiple hosts. */
    if (c->hal->usb_ready && c->hal->usb_ready(c->context)) {
        c->hal->hid_send(c->context, PH_USB, report, data, len);
    } else if (!c->blocked && !c->pairing_ms && has_bond(c, c->selected) && c->hal->ble_ready &&
               c->hal->ble_ready(c->context, c->selected)) {
        c->hal->hid_send(c->context, PH_BLE, report, data, len);
    }
}

static void dispatch(struct ph_core *c, uint8_t opcode, const uint8_t *data)
{
    switch (opcode) {
    case PH_OP_KEYBOARD:
        if (data[1] == 0u) {
            send_hid(c, PH_REPORT_KEYBOARD, data, PH_KEYBOARD_LEN);
        }
        break;
    case PH_OP_MOUSE:
        send_hid(c, PH_REPORT_MOUSE, data, PH_MOUSE_LEN);
        break;
    case PH_OP_DIGITIZER:
        if ((data[0] & 0xfcu) == 0u && le16(data + 1) <= 32767u &&
            le16(data + 3) <= 32767u) {
            send_hid(c, PH_REPORT_DIGITIZER, data, PH_DIGITIZER_LEN);
        }
        break;
    case PH_OP_PAIR:
        start_pairing(c);
        break;
    case PH_OP_CLEAR_BONDS:
        if (quiesce(c) && c->hal->ble_clear_bonds && c->hal->ble_clear_bonds(c->context)) {
            memset(c->bonds, 0, sizeof(c->bonds));
            c->selected = PH_NO_SLOT;
            stop_pairing(c);
        }
        break;
    case PH_OP_SELECT_BOND:
        (void)ph_core_select_bond(c, data[0]);
        break;
    case PH_OP_DISCONNECT:
        (void)ph_core_disconnect(c);
        break;
    case PH_OP_FORGET_BOND:
        (void)ph_core_forget_bond(c, data[0]);
        break;
    }
}

static void discard_prefix(struct ph_core *c, size_t count)
{
    c->used -= count;
    for (size_t i = 0; i < c->used; ++i) {
        c->frame[i] = c->frame[i + count];
    }
}

static void parse(struct ph_core *c)
{
    while (c->used) {
        const uint8_t *f = c->frame;
        if (f[0] != PH_SOF_FIRST || (c->used >= 2u && f[1] != PH_SOF_SECOND) ||
            (c->used >= 3u && f[2] != PH_VERSION)) {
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
        if (ph_crc16_ccitt_false(f + 2, 4u + n) == le16(f + 6u + n)) {
            dispatch(c, f[3], f + 6);
            discard_prefix(c, size);
        } else {
            /* A fresh SOF might already be inside the rejected candidate. */
            discard_prefix(c, 1);
        }
    }
}

void ph_core_receive(struct ph_core *c, const uint8_t *data, size_t len)
{
    if (!c->hal || !c->capacity) return;
    /* parse() always consumes or rejects a candidate of PH_MAX_FRAME bytes. */
    for (size_t i = 0; i < len; ++i) {
        c->frame[c->used++] = data[i];
        parse(c);
    }
}

void ph_core_uart_reset(struct ph_core *c)
{
    c->used = 0;
}
