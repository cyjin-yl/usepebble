#include "pebble.h"
#include "pebble_hid.h"

static bool valid_channel(const struct pb_controller *pb, uint8_t channel)
{
    return channel >= 1u && channel <= pb->fitted_channels && channel <= pb->active_limit;
}

static bool valid_payload(uint8_t opcode, const uint8_t *data, size_t len)
{
    if (len && !data) {
        return false;
    }
    switch (opcode) {
    case PH_OP_KEYBOARD: return len == PH_KEYBOARD_LEN && data[1] == 0;
    case PH_OP_MOUSE: return len == PH_MOUSE_LEN;
    case PH_OP_DIGITIZER:
        return len == PH_DIGITIZER_LEN && (data[0] & 0xfcu) == 0 &&
               (data[2] & 0x80u) == 0 && (data[4] & 0x80u) == 0;
    case PH_OP_PAIR:
    case PH_OP_CLEAR_BONDS:
    case PH_OP_DISCONNECT: return len == 0;
    case PH_OP_SELECT_BOND:
    case PH_OP_FORGET_BOND: return len == 1;
    default: return false;
    }
}

static enum pb_result latch_fault(struct pb_controller *pb)
{
    pb->faulted = true;
    return PB_IO_FAULT;
}

enum pb_result pb_init_sku(struct pb_controller *pb, const struct pb_hal *hal, void *context,
                           uint8_t fitted_channels, uint8_t active_limit)
{
    pb->hal = hal;
    pb->context = context;
    pb->faulted = true;
    pb->fitted_channels = fitted_channels;
    pb->active_limit = active_limit;
    pb->powered_mask = 0;
    if (!fitted_channels || fitted_channels > PB_CHANNELS || !active_limit || active_limit > fitted_channels) return PB_INVALID;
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

enum pb_result pb_init(struct pb_controller *pb, const struct pb_hal *hal, void *context)
{
    return pb_init_sku(pb, hal, context, PB_CHANNELS, PB_CHANNELS);
}

enum pb_result pb_enable(struct pb_controller *pb, uint8_t channel)
{
    if (!valid_channel(pb, channel)) {
        return PB_INVALID;
    }
    if (pb->faulted) {
        return PB_IO_FAULT;
    }
    if (!pb->hal->park_tx(pb->context) || !pb->hal->enable_power(pb->context, channel)) {
        return latch_fault(pb);
    }
    pb->powered_mask |= (uint8_t)(1u << (channel - 1u));
    return PB_LOCAL_OK;
}

enum pb_result pb_disable(struct pb_controller *pb, uint8_t channel, bool locally_confirmed)
{
    if (!valid_channel(pb, channel)) {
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
    pb->powered_mask &= (uint8_t)~(1u << (channel - 1u));
    return PB_LOCAL_OK;
}

enum pb_result pb_send(struct pb_controller *pb, uint8_t channel, uint8_t opcode,
                       const uint8_t *payload, size_t len)
{
    if (!valid_channel(pb, channel) || !valid_payload(opcode, payload, len)) {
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

    uint8_t frame[PH_MAX_FRAME] = { PH_SOF_FIRST, PH_SOF_SECOND, PH_VERSION, opcode,
                                   (uint8_t)len, 0 };
    for (size_t i = 0; i < len; ++i) {
        frame[6u + i] = payload[i];
    }
    const uint16_t crc = ph_crc16_ccitt_false(frame + 2, 4u + len);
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
    if (!valid_channel(pb, channel) || x > 32767u || y > 32767u) {
        return PB_INVALID;
    }
    const uint8_t keys[PH_KEYBOARD_LEN] = { 0 };
    const uint8_t mouse[PH_MOUSE_LEN] = { 0 };
    const uint8_t pen[PH_DIGITIZER_LEN] = { 0, (uint8_t)x, (uint8_t)(x >> 8),
                                           (uint8_t)y, (uint8_t)(y >> 8) };
    enum pb_result result = pb_send(pb, channel, PH_OP_KEYBOARD, keys, sizeof(keys));
    if (result == PB_LOCAL_OK) {
        result = pb_send(pb, channel, PH_OP_MOUSE, mouse, sizeof(mouse));
    }
    if (result == PB_LOCAL_OK) {
        result = pb_send(pb, channel, PH_OP_DIGITIZER, pen, sizeof(pen));
    }
    return result;
}


enum pb_result pb_set_active_limit(struct pb_controller *pb, uint8_t limit, bool locally_confirmed)
{
    if (!limit || limit > pb->fitted_channels) return PB_INVALID;
    if (pb->faulted) return PB_IO_FAULT;
    if (limit < pb->active_limit && !locally_confirmed) return PB_NOT_AUTHORIZED;
    for (uint8_t channel = pb->active_limit; channel > limit; --channel) {
        if ((pb->powered_mask & (1u << (channel - 1u))) || pb->hal->channel_ready(pb->context, channel)) {
            enum pb_result result = pb_neutralize(pb, channel, 0, 0);
            if (result != PB_LOCAL_OK) return result;
            result = pb_disable(pb, channel, true);
            if (result != PB_LOCAL_OK) return result;
        }
    }
    pb->active_limit = limit;
    return PB_LOCAL_OK;
}
