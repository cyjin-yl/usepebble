#ifndef PEBBLE_HID_H
#define PEBBLE_HID_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PH_SOF_FIRST 0xa5u
#define PH_SOF_SECOND 0x5au
#define PH_VERSION 1u
#define PH_MAX_PAYLOAD 8u
#define PH_MAX_FRAME (8u + PH_MAX_PAYLOAD)
#define PH_BOND_SLOTS 256u
#define PH_BOND_BYTES (PH_BOND_SLOTS / 8u)
#define PH_NO_SLOT 0xffffu
#define PH_PAIRING_MS 60000u

#define PH_OP_KEYBOARD 0x01u
#define PH_OP_MOUSE 0x02u
#define PH_OP_DIGITIZER 0x03u
#define PH_OP_PAIR 0x10u
#define PH_OP_CLEAR_BONDS 0x11u
#define PH_OP_SELECT_BOND 0x12u
#define PH_OP_DISCONNECT 0x13u
#define PH_OP_FORGET_BOND 0x14u

#define PH_REPORT_KEYBOARD 1u
#define PH_REPORT_MOUSE 2u
#define PH_REPORT_DIGITIZER 3u
#define PH_KEYBOARD_LEN 8u
#define PH_MOUSE_LEN 4u
#define PH_DIGITIZER_LEN 5u

/* One USB HID interface and one BLE HOGP service share the report map. */
extern const uint8_t ph_hid_report_map[];
extern const size_t ph_hid_report_map_len;
extern const uint8_t ph_usb_config_descriptor[];
extern const size_t ph_usb_config_descriptor_len;

struct ph_ble_report_ref {
    uint8_t id;
    uint8_t type; /* HID Report Reference type: 1 = Input */
    uint8_t length;
};
extern const struct ph_ble_report_ref ph_ble_input_reports[3];

/* USB interrupt-IN packet prefix helper; dst needs 1 + payload_len bytes.
 * Buffers must be disjoint or dst == payload for in-place conversion.
 * BLE notifications instead contain the unprefixed payload. */
size_t ph_usb_input_packet(uint8_t *dst, size_t capacity, uint8_t id,
                           const uint8_t *payload, size_t payload_len);

uint16_t ph_crc16_ccitt_false(const uint8_t *data, size_t len);

enum ph_transport { PH_USB, PH_BLE };
enum ph_ble_mode { PH_BLE_IDLE, PH_BLE_RECONNECT, PH_BLE_PAIRING };

struct ph_hal {
    bool (*usb_ready)(void *context);
    bool (*ble_ready)(void *context, uint16_t selected_slot);
    /* Submit or queue a copied report (payload is only valid during this call). */
    void (*hid_send)(void *context, enum ph_transport transport, uint8_t id,
                     const uint8_t *payload, size_t len);
    /* Desired mode; slot is PH_NO_SLOT when idle. No UART reply. */
    void (*ble_configure)(void *context, enum ph_ble_mode mode, uint16_t slot);
    /* True only if the persistent bond store was successfully cleared. */
    bool (*ble_clear_bonds)(void *context);
    /* Return true only after neutral keyboard/mouse/digitizer reports have
     * drained and the previous peer's disconnect event has been observed.
     * A queued request is false; retry from the serialized control task after
     * stack events. Missing/failed hooks block further BLE HID forwarding. */
    bool (*ble_release_disconnect)(void *context, uint16_t previous_slot);
    /* True only once this key record is durably deleted; never evict silently. */
    bool (*ble_forget_bond)(void *context, uint16_t slot);
};

/* Concrete storage for bare-metal allocation. Treat fields as private. */
struct ph_core {
    const struct ph_hal *hal;
    void *context;
    uint8_t frame[PH_MAX_FRAME];
    size_t used;
    uint32_t pairing_ms;
    uint8_t bonds[PH_BOND_BYTES];
    uint16_t capacity;
    uint16_t selected;
    uint16_t pair_slot;
    bool blocked;
};

/* All calls (including HAL events) must be serialized, not reentrant. The
 * initial mask/selected values come from the board's persistent bond store. */
void ph_core_init(struct ph_core *core, const struct ph_hal *hal, void *context,
                  uint8_t bond_mask, uint16_t selected_slot);
/* Product initializer: 128 or 256 remembered bonds per radio. A bitmap is
 * occupancy only; the board HAL owns the actual keys and atomic persistence.
 * capacity accepts 1..256 for host fixtures, and is independent of the 1..4
 * simultaneously powered radio count. False leaves the core blocked. */
bool ph_core_init_registry(struct ph_core *core, const struct ph_hal *hal, void *context,
                          const uint8_t *bitmap, size_t bitmap_len,
                          uint16_t capacity, uint16_t selected_slot);
void ph_core_receive(struct ph_core *core, const uint8_t *data, size_t len);
/* Invoke after a UART overrun or a board-defined inter-byte timeout. */
void ph_core_uart_reset(struct ph_core *core);
void ph_core_tick(struct ph_core *core, uint32_t elapsed_ms);
/* Call only after bonding succeeds and the reserved slot is persisted. */
bool ph_core_bond_saved(struct ph_core *core, uint16_t slot);
bool ph_core_select_bond(struct ph_core *core, uint16_t slot);
bool ph_core_disconnect(struct ph_core *core);
bool ph_core_forget_bond(struct ph_core *core, uint16_t slot);

#endif
