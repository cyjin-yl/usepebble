/* Pebble report-only HID service, using the public WCH V2.1 GATT API.
 * No boot protocol, fabricated battery level, USB VID/PID or vendor identity. */
#include "pebble_gatt.h"
#include <string.h>

static const uint8_t hid_uuid[] = {0x12, 0x18};
static const uint8_t info_uuid[] = {0x4a, 0x2a};
static const uint8_t control_uuid[] = {0x4c, 0x2a};
static const uint8_t map_uuid[] = {0x4b, 0x2a};
static const uint8_t report_uuid[] = {0x4d, 0x2a};
static const uint8_t reference_uuid[] = {0x08, 0x29};
static const gattAttrType_t hid_service = {ATT_BT_UUID_SIZE, hid_uuid};
static const uint8_t info[] = {0x11, 0x01, 0, 0x02};
static uint8_t read_props = GATT_PROP_READ;
static uint8_t control_props = GATT_PROP_WRITE_NO_RSP;
static uint8_t report_props = GATT_PROP_READ | GATT_PROP_NOTIFY;
static uint8_t control;
static uint8_t last_report[3][PH_MAX_PAYLOAD];
static uint8_t refs[3][2] = {{1, 1}, {2, 1}, {3, 1}};
static gattCharCfg_t configurations[3][GATT_MAX_NUM_CONN];
static bool suspended;

enum { INFO_VALUE = 2, CONTROL_VALUE = 4, MAP_VALUE = 6,
       KEYBOARD_VALUE = 8, MOUSE_VALUE = 12, DIGITIZER_VALUE = 16 };

#define ATTRIBUTE(uuid, permissions, value) {{ATT_BT_UUID_SIZE, uuid}, permissions, 0, (uint8_t *)(value)}
#define INPUT_REPORT(index) \
    ATTRIBUTE(characterUUID, GATT_PERMIT_READ, &report_props), \
    ATTRIBUTE(report_uuid, GATT_PERMIT_ENCRYPT_READ, last_report[index]), \
    ATTRIBUTE(clientCharCfgUUID, GATT_PERMIT_READ | GATT_PERMIT_ENCRYPT_WRITE, configurations[index]), \
    ATTRIBUTE(reference_uuid, GATT_PERMIT_READ, refs[index])

static gattAttribute_t attributes[] = {
    ATTRIBUTE(primaryServiceUUID, GATT_PERMIT_READ, &hid_service),
    ATTRIBUTE(characterUUID, GATT_PERMIT_READ, &read_props),
    ATTRIBUTE(info_uuid, GATT_PERMIT_ENCRYPT_READ, info),
    ATTRIBUTE(characterUUID, GATT_PERMIT_READ, &control_props),
    ATTRIBUTE(control_uuid, GATT_PERMIT_ENCRYPT_WRITE, &control),
    ATTRIBUTE(characterUUID, GATT_PERMIT_READ, &read_props),
    ATTRIBUTE(map_uuid, GATT_PERMIT_ENCRYPT_READ, ph_hid_report_map),
    INPUT_REPORT(0), INPUT_REPORT(1), INPUT_REPORT(2),
};

static uint8_t read_attribute(uint16_t connection, gattAttribute_t *attribute,
                              uint8_t *out, uint16_t *length, uint16_t offset,
                              uint16_t max_length, uint8_t method)
{
    (void)method;
    const uint8_t *value = NULL;
    size_t size = 0;
    *length = 0;
    if (attribute == &attributes[INFO_VALUE]) { value = info; size = sizeof(info); }
    else if (attribute == &attributes[MAP_VALUE]) { value = ph_hid_report_map; size = ph_hid_report_map_len; }
    for (unsigned i = 0; i < 3; ++i) {
        if (attribute == &attributes[KEYBOARD_VALUE + 4u * i]) {
            value = last_report[i]; size = ph_ble_input_reports[i].length;
        } else if (attribute->pValue == refs[i]) { value = refs[i]; size = 2; }
        else if (attribute->pValue == (uint8_t *)configurations[i]) {
            if (offset) return ATT_ERR_INVALID_OFFSET;
            if (max_length < 2) return ATT_ERR_INVALID_VALUE_SIZE;
            const uint16_t config = GATTServApp_ReadCharCfg(connection, configurations[i]);
            out[0] = (uint8_t)config; out[1] = (uint8_t)(config >> 8); *length = 2;
            return SUCCESS;
        }
    }
    if (!value) return ATT_ERR_ATTR_NOT_FOUND;
    if (offset > size) return ATT_ERR_INVALID_OFFSET;
    *length = (uint16_t)((size - offset < max_length) ? size - offset : max_length);
    memcpy(out, value + offset, *length);
    return SUCCESS;
}

static uint8_t write_attribute(uint16_t connection, gattAttribute_t *attribute,
                               uint8_t *value, uint16_t length, uint16_t offset,
                               uint8_t method)
{
    (void)method;
    if (offset) return ATT_ERR_INVALID_OFFSET;
    if (!linkDB_State(connection, LINK_ENCRYPTED)) return ATT_ERR_INSUFFICIENT_ENCRYPT;
    for (unsigned i = 0; i < 3; ++i) {
        if (attribute->pValue == (uint8_t *)configurations[i])
            return GATTServApp_ProcessCCCWriteReq(connection, attribute, value, length, offset, GATT_CLIENT_CFG_NOTIFY);
    }
    if (attribute == &attributes[CONTROL_VALUE]) {
        if (length != 1) return ATT_ERR_INVALID_VALUE_SIZE;
        if (value[0] > 1) return ATT_ERR_INVALID_VALUE;
        control = value[0]; suspended = control == 0;
        return SUCCESS;
    }
    return ATT_ERR_WRITE_NOT_PERMITTED;
}

static gattServiceCBs_t callbacks = {read_attribute, write_attribute, NULL};

void pebble_gatt_reset(void)
{
    for (unsigned i = 0; i < 3; ++i) GATTServApp_InitCharCfg(INVALID_CONNHANDLE, configurations[i]);
    pebble_gatt_connected();
}

void pebble_gatt_connected(void)
{
    /* The pinned WCH role restores persistent CCCDs in GAPBondMgr_LinkEst
     * before invoking the application's CONNECTED callback. Do not clear
     * configurations here: some bonded hosts correctly rely on that restore. */
    memset(last_report, 0, sizeof(last_report));
    suspended = false;
}

bStatus_t pebble_gatt_init(void)
{
    pebble_gatt_reset();
    return GATTServApp_RegisterService(attributes, GATT_NUM_ATTRS(attributes),
                                      GATT_MAX_ENCRYPT_KEY_SIZE, &callbacks);
}

uint8_t pebble_gatt_subscriptions(uint16_t connection)
{
    uint8_t mask = 0;
    for (unsigned i = 0; i < 3; ++i) {
        if (GATTServApp_ReadCharCfg(connection, configurations[i]) & GATT_CLIENT_CFG_NOTIFY) mask |= 1u << i;
    }
    return mask;
}

bool pebble_gatt_suspended(void) { return suspended; }

bStatus_t pebble_gatt_send(uint16_t connection, uint8_t id, const uint8_t *bytes, uint8_t length)
{
    if (id < 1 || id > 3 || length != ph_ble_input_reports[id - 1u].length) return INVALIDPARAMETER;
    if (suspended || !linkDB_State(connection, LINK_ENCRYPTED) ||
        !(pebble_gatt_subscriptions(connection) & (1u << (id - 1u)))) return bleIncorrectMode;
    attHandleValueNoti_t notification = {0};
    notification.handle = attributes[KEYBOARD_VALUE + 4u * (id - 1u)].handle;
    notification.len = length;
    notification.pValue = GATT_bm_alloc(connection, ATT_HANDLE_VALUE_NOTI, length, NULL, 0);
    if (!notification.pValue) return bleMemAllocError;
    memcpy(notification.pValue, bytes, length);
    const bStatus_t status = GATT_Notification(connection, &notification, FALSE);
    if (status != SUCCESS) GATT_bm_free((gattMsg_t *)&notification, ATT_HANDLE_VALUE_NOTI);
    else memcpy(last_report[id - 1u], bytes, length);
    return status;
}
