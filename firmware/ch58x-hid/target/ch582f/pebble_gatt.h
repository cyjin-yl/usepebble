#ifndef PEBBLE_CH582_GATT_H
#define PEBBLE_CH582_GATT_H
#include "CH58xBLE_LIB.h"
#include "pebble_hid.h"

bStatus_t pebble_gatt_init(void);
void pebble_gatt_reset(void);
/* SDK restores bonded CCCDs before the GAP CONNECTED callback. */
void pebble_gatt_connected(void);
uint8_t pebble_gatt_subscriptions(uint16_t connection);
bool pebble_gatt_suspended(void);
bStatus_t pebble_gatt_send(uint16_t connection, uint8_t id, const uint8_t *bytes, uint8_t length);
#endif
