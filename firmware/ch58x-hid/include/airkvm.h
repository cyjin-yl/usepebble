#ifndef AIRKVM_H
#define AIRKVM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define AK_SOF_FIRST 0xa5u
#define AK_SOF_SECOND 0x5au
#define AK_VERSION 1u
#define AK_MAX_PAYLOAD 8u
#define AK_MAX_FRAME (8u + AK_MAX_PAYLOAD)
#define AK_BOND_SLOTS 4u
#define AK_NO_SLOT 0xffu
#define AK_PAIRING_MS 60000u

#define AK_OP_KEYBOARD 0x01u
#define AK_OP_MOUSE 0x02u
#define AK_OP_DIGITIZER 0x03u
#define AK_OP_PAIR 0x10u
#define AK_OP_CLEAR_BONDS 0x11u
#define AK_OP_SELECT_BOND 0x12u

#define AK_REPORT_KEYBOARD 1u
#define AK_REPORT_MOUSE 2u
#define AK_REPORT_DIGITIZER 3u
#define AK_KEYBOARD_LEN 8u
#define AK_MOUSE_LEN 4u
#define AK_DIGITIZER_LEN 5u

/* One USB HID interface and one BLE HOGP service share the report map. */
extern const uint8_t ak_hid_report_map[];
extern const size_t ak_hid_report_map_len;
extern const uint8_t ak_usb_config_descriptor[];
extern const size_t ak_usb_config_descriptor_len;

struct ak_ble_report_ref {
    uint8_t id;
    uint8_t type; /* HID Report Reference type: 1 = Input */
    uint8_t length;
};
extern const struct ak_ble_report_ref ak_ble_input_reports[3];

/* USB interrupt-IN packet prefix helper; dst needs 1 + payload_len bytes.
 * Buffers must be disjoint or dst == payload for in-place conversion.
 * BLE notifications instead contain the unprefixed payload. */
size_t ak_usb_input_packet(uint8_t *dst, size_t capacity, uint8_t id,
                           const uint8_t *payload, size_t payload_len);

uint16_t ak_crc16_ccitt_false(const uint8_t *data, size_t len);

enum ak_transport { AK_USB, AK_BLE };
enum ak_ble_mode { AK_BLE_IDLE, AK_BLE_RECONNECT, AK_BLE_PAIRING };

struct ak_hal {
    bool (*usb_ready)(void *context);
    bool (*ble_ready)(void *context, uint8_t selected_slot);
    /* Submit or queue a copied report (payload is only valid during this call). */
    void (*hid_send)(void *context, enum ak_transport transport, uint8_t id,
                     const uint8_t *payload, size_t len);
    /* Desired mode; slot is AK_NO_SLOT when idle. No UART reply. */
    void (*ble_configure)(void *context, enum ak_ble_mode mode, uint8_t slot);
    /* True only if the persistent bond store was successfully cleared. */
    bool (*ble_clear_bonds)(void *context);
};

/* Concrete storage for bare-metal allocation. Treat fields as private. */
struct ak_core {
    const struct ak_hal *hal;
    void *context;
    uint8_t frame[AK_MAX_FRAME];
    size_t used;
    uint32_t pairing_ms;
    uint8_t bonds;
    uint8_t selected;
    uint8_t pair_slot;
};

/* All calls (including HAL events) must be serialized, not reentrant. The
 * initial mask/selected values come from the board's persistent bond store. */
void ak_core_init(struct ak_core *core, const struct ak_hal *hal, void *context,
                  uint8_t bond_mask, uint8_t selected_slot);
void ak_core_receive(struct ak_core *core, const uint8_t *data, size_t len);
/* Invoke after a UART overrun or a board-defined inter-byte timeout. */
void ak_core_uart_reset(struct ak_core *core);
void ak_core_tick(struct ak_core *core, uint32_t elapsed_ms);
/* Call only after bonding succeeds and the reserved slot is persisted. */
bool ak_core_bond_saved(struct ak_core *core, uint8_t slot);

#endif
