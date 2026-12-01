/* Exercise the actual target service against the pinned public WCH types.
 * Only GATT/link/buffer backend calls are fixtures; no radio is simulated. */
#include "pebble_gatt.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

const uint8_t primaryServiceUUID[2] = {0x00, 0x28};
const uint8_t characterUUID[2] = {0x03, 0x28};
const uint8_t clientCharCfgUUID[2] = {0x02, 0x29};
static gattAttribute_t *table;
static gattServiceCBs_t *callbacks;
static gattCharCfg_t *configs[3];
static unsigned registered_configs, notifications, freed;
static uint8_t link_flags, send_status;
static bool allocation_failure;
static uint8_t received[8];
static uint16_t received_length;

bStatus_t GATTServApp_RegisterService(gattAttribute_t *attributes, uint16_t count,
                                     uint8_t key_size, gattServiceCBs_t *service_callbacks)
{
    assert(count == 19 && key_size == 16);
    table = attributes; callbacks = service_callbacks;
    for (unsigned i = 0; i < count; ++i) attributes[i].handle = (uint16_t)(i + 1u);
    return SUCCESS;
}

void GATTServApp_InitCharCfg(uint16_t connection, gattCharCfg_t *configuration)
{
    assert(connection == INVALID_CONNHANDLE);
    bool known = false;
    for (unsigned i = 0; i < registered_configs; ++i) if (configs[i] == configuration) known = true;
    if (!known) { assert(registered_configs < 3); configs[registered_configs++] = configuration; }
    for (unsigned i = 0; i < GATT_MAX_NUM_CONN; ++i) {
        configuration[i].connHandle = INVALID_CONNHANDLE; configuration[i].value = 0;
    }
}

uint16_t GATTServApp_ReadCharCfg(uint16_t connection, gattCharCfg_t *configuration)
{
    for (unsigned i = 0; i < GATT_MAX_NUM_CONN; ++i)
        if (configuration[i].connHandle == connection) return configuration[i].value;
    return 0;
}

bStatus_t GATTServApp_ProcessCCCWriteReq(uint16_t connection, gattAttribute_t *attribute,
                                        uint8_t *value, uint16_t length, uint16_t offset,
                                        uint16_t valid)
{
    if (offset) return ATT_ERR_INVALID_OFFSET;
    if (length != 2) return ATT_ERR_INVALID_VALUE_SIZE;
    const uint16_t requested = (uint16_t)(value[0] | ((uint16_t)value[1] << 8));
    if (requested & (uint16_t)~valid) return ATT_ERR_INVALID_VALUE;
    gattCharCfg_t *configuration = (gattCharCfg_t *)attribute->pValue;
    configuration[0].connHandle = connection; configuration[0].value = (uint8_t)requested;
    return SUCCESS;
}

uint8_t linkDB_State(uint16_t connection, uint8_t flags)
{
    return connection == 7 && (link_flags & flags) == flags;
}

void *GATT_bm_alloc(uint16_t connection, uint8_t opcode, uint16_t length,
                    uint16_t *allocated, uint8_t flag)
{
    (void)allocated; (void)flag;
    assert(connection == 7 && opcode == ATT_HANDLE_VALUE_NOTI);
    return allocation_failure ? NULL : malloc(length);
}

void GATT_bm_free(gattMsg_t *message, uint8_t opcode)
{
    assert(opcode == ATT_HANDLE_VALUE_NOTI);
    free(message->handleValueNoti.pValue); ++freed;
}

bStatus_t GATT_Notification(uint16_t connection, attHandleValueNoti_t *notification, uint8_t authenticated)
{
    assert(connection == 7 && authenticated == FALSE);
    if (send_status != SUCCESS) return send_status;
    assert(notification->len <= sizeof(received));
    memcpy(received, notification->pValue, notification->len);
    received_length = notification->len;
    free(notification->pValue); /* real stack owns the buffer after SUCCESS */
    ++notifications;
    return SUCCESS;
}

int main(void)
{
    assert(pebble_gatt_init() == SUCCESS);
    assert(pebble_gatt_subscriptions(7) == 0);
    /* Actual SDK order: GAPBondMgr_LinkEst restores CCCDs, then CONNECTED.
     * Host need not write CCCDs again on a bonded reconnect. */
    configs[0][0].connHandle = 7; configs[0][0].value = GATT_CLIENT_CFG_NOTIFY;
    pebble_gatt_connected();
    assert(pebble_gatt_subscriptions(7) == 1);
    uint8_t key[8] = {2, 0, 4};
    assert(pebble_gatt_send(7, 1, key, 8) == bleIncorrectMode);
    link_flags = LINK_CONNECTED | LINK_BOUND | LINK_ENCRYPTED;
    assert(pebble_gatt_send(7, 1, key, 8) == SUCCESS && notifications == 1);
    assert(received_length == 8 && memcmp(received, key, 8) == 0); /* no USB report ID prefix */
    assert(pebble_gatt_send(7, 2, key, 4) == bleIncorrectMode); /* per-report CCCD */
    allocation_failure = true;
    assert(pebble_gatt_send(7, 1, key, 8) == bleMemAllocError && notifications == 1);
    allocation_failure = false; send_status = MSG_BUFFER_NOT_AVAIL;
    assert(pebble_gatt_send(7, 1, key, 8) == MSG_BUFFER_NOT_AVAIL && freed == 1);
    send_status = SUCCESS;
    uint8_t out[256]; uint16_t length = 0;
    assert(callbacks->pfnReadAttrCB(7, &table[6], out, &length, 10, sizeof(out), ATT_READ_BLOB_REQ) == SUCCESS);
    assert(length == ph_hid_report_map_len - 10 && memcmp(out, ph_hid_report_map + 10, length) == 0);
    assert(callbacks->pfnReadAttrCB(7, &table[6], out, &length, ph_hid_report_map_len + 1, sizeof(out), ATT_READ_BLOB_REQ) == ATT_ERR_INVALID_OFFSET);
    uint8_t control = 0;
    assert(callbacks->pfnWriteAttrCB(7, &table[4], &control, 1, 0, ATT_WRITE_CMD) == SUCCESS);
    assert(pebble_gatt_suspended() && pebble_gatt_send(7, 1, key, 8) == bleIncorrectMode);
    control = 1;
    assert(callbacks->pfnWriteAttrCB(7, &table[4], &control, 1, 0, ATT_WRITE_CMD) == SUCCESS);
    assert(!pebble_gatt_suspended());
    pebble_gatt_reset();
    assert(pebble_gatt_subscriptions(7) == 0);
    puts("CH582 GATT: encrypted/per-report gating, restored CCCD lifecycle, buffer failures and report-map reads passed");
    return 0;
}
