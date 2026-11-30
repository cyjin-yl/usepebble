#include "pebble.h"
#include "airkvm.h"

static bool valid_channel(uint8_t channel)
{
    return channel >= 1u && channel <= PB_CHANNELS;
}

static bool valid_payload(uint8_t opcode, const uint8_t *data, size_t len)
{
    if (len && !data) {
        return false;
    }
    switch (opcode) {
    case AK_OP_KEYBOARD: return len == AK_KEYBOARD_LEN && data[1] == 0;
    case AK_OP_MOUSE: return len == AK_MOUSE_LEN;
    case AK_OP_DIGITIZER:
        return len == AK_DIGITIZER_LEN && (data[0] & 0xfcu) == 0 &&
               (data[2] & 0x80u) == 0 && (data[4] & 0x80u) == 0;
    case AK_OP_PAIR:
    case AK_OP_CLEAR_BONDS: return len == 0;
    case AK_OP_SELECT_BOND: return len == 1 && data[0] < AK_BOND_SLOTS;
    default: return false;
    }
}

static enum pb_result latch_fault(struct pb_controller *pb)
{
    pb->faulted = true;
    return PB_IO_FAULT;
}

enum pb_result pb_init(struct pb_controller *pb, const struct pb_hal *hal, void *context)
{
    pb->hal = hal;
    pb->context = context;
    pb->faulted = true;
    if (!hal || !hal->park_tx || !hal->enable_power || !hal->drain_tx ||
        !hal->disable_power || !hal->channel_ready || !hal->route_tx ||
        !hal->write_and_drain) {
        return PB_INVALID;
    }
    if (!hal->park_tx(context)) {
        return PB_IO_FAULT;
    }
    pb->faulted = false;
    return PB_LOCAL_OK;
}

enum pb_result pb_enable(struct pb_controller *pb, uint8_t channel)
{
    if (!valid_channel(channel)) {
        return PB_INVALID;
    }
    if (pb->faulted) {
        return PB_IO_FAULT;
    }
    if (!pb->hal->park_tx(pb->context) || !pb->hal->enable_power(pb->context, channel)) {
        return latch_fault(pb);
    }
    return PB_LOCAL_OK;
}

enum pb_result pb_disable(struct pb_controller *pb, uint8_t channel, bool locally_confirmed)
{
    if (!valid_channel(channel)) {
        return PB_INVALID;
    }
    if (!locally_confirmed) {
        return PB_NOT_AUTHORIZED;
    }
    if (pb->faulted) {
        return PB_IO_FAULT;
    }
    if (!pb->hal->drain_tx(pb->context)) {
        /* Emergency park may abort, so never proceed to the power switch. */
        (void)pb->hal->park_tx(pb->context);
        return latch_fault(pb);
    }
    if (!pb->hal->park_tx(pb->context) || !pb->hal->disable_power(pb->context, channel)) {
        return latch_fault(pb);
    }
    return PB_LOCAL_OK;
}

enum pb_result pb_send(struct pb_controller *pb, uint8_t channel, uint8_t opcode,
                       const uint8_t *payload, size_t len)
{
    if (!valid_channel(channel) || !valid_payload(opcode, payload, len)) {
        return PB_INVALID;
    }
    if (pb->faulted) {
        return PB_IO_FAULT;
    }
    if (!pb->hal->channel_ready(pb->context, channel)) {
        return PB_NOT_READY;
    }
    if (!pb->hal->park_tx(pb->context)) {
        return latch_fault(pb);
    }
    if (!pb->hal->route_tx(pb->context, channel)) {
        (void)pb->hal->park_tx(pb->context);
        return latch_fault(pb);
    }
    if (!pb->hal->channel_ready(pb->context, channel)) {
        if (!pb->hal->park_tx(pb->context)) {
            return latch_fault(pb);
        }
        return PB_NOT_READY;
    }

    uint8_t frame[AK_MAX_FRAME] = { AK_SOF_FIRST, AK_SOF_SECOND, AK_VERSION, opcode,
                                   (uint8_t)len, 0 };
    for (size_t i = 0; i < len; ++i) {
        frame[6u + i] = payload[i];
    }
    const uint16_t crc = ak_crc16_ccitt_false(frame + 2, 4u + len);
    frame[6u + len] = (uint8_t)crc;
    frame[7u + len] = (uint8_t)(crc >> 8);

    const bool drained = pb->hal->write_and_drain(pb->context, frame, len + 8u);
    const bool parked = pb->hal->park_tx(pb->context);
    if (!drained || !parked) {
        return latch_fault(pb);
    }
    return PB_LOCAL_OK;
}

enum pb_result pb_neutralize(struct pb_controller *pb, uint8_t channel,
                             uint16_t x, uint16_t y)
{
    if (!valid_channel(channel) || x > 32767u || y > 32767u) {
        return PB_INVALID;
    }
    const uint8_t keys[AK_KEYBOARD_LEN] = { 0 };
    const uint8_t mouse[AK_MOUSE_LEN] = { 0 };
    const uint8_t pen[AK_DIGITIZER_LEN] = { 0, (uint8_t)x, (uint8_t)(x >> 8),
                                           (uint8_t)y, (uint8_t)(y >> 8) };
    enum pb_result result = pb_send(pb, channel, AK_OP_KEYBOARD, keys, sizeof(keys));
    if (result == PB_LOCAL_OK) {
        result = pb_send(pb, channel, AK_OP_MOUSE, mouse, sizeof(mouse));
    }
    if (result == PB_LOCAL_OK) {
        result = pb_send(pb, channel, AK_OP_DIGITIZER, pen, sizeof(pen));
    }
    return result;
}
