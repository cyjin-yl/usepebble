#include "pebble_gateway.h"
#include "pebble_hid.h"
#include <string.h>

static int unhex(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

void pb_gateway_init(struct pb_gateway *g, struct pb_controller *controller,
                     uint8_t qualified_channels)
{
    memset(g, 0, sizeof(*g));
    g->controller = controller;
    if (controller && qualified_channels <= controller->fitted_channels)
        g->qualified_channels = qualified_channels;
}

static enum pb_result execute(struct pb_gateway *g, const uint8_t *r)
{
    struct pb_controller *pb = g->controller;
    const uint8_t op = r[9], channel = r[10], n = r[11];
    if (op == PB_GW_STATUS) return channel == 0 && n == 0 ? PB_LOCAL_OK : PB_INVALID;
    if (!pb || pb->faulted) return PB_IO_FAULT;
    if (!channel || channel > pb->fitted_channels || channel > pb->active_limit) return PB_INVALID;
    if (!g->qualified_channels || channel > g->qualified_channels) return PB_NOT_AUTHORIZED;
    switch (op) {
    case PB_GW_ENABLE:
        return n == 0 ? pb_enable(pb, channel) : PB_INVALID;
    case PB_GW_SEND:
        return n >= 1 ? pb_send(pb, channel, r[12], r + 13, n - 1u) : PB_INVALID;
    case PB_GW_DISABLE:
        /* This explicit command authorizes a local rail cut only. First send
         * neutral reports; any failure preserves the rail and reports failure. */
        if (n != 0) return PB_INVALID;
        if (!(pb->powered_mask & (1u << (channel - 1u)))) return PB_LOCAL_OK;
        {
            enum pb_result result = pb_neutralize(pb, channel, 0, 0);
            return result == PB_LOCAL_OK ? pb_disable(pb, channel, true) : result;
        }
    default: return PB_INVALID;
    }
}

static void state(struct pb_gateway *g, uint8_t *reply, enum pb_result result)
{
    struct pb_controller *pb = g->controller;
    reply[9] = (uint8_t)result;
    reply[10] = pb ? pb->fitted_channels : 0;
    reply[11] = pb ? pb->active_limit : 0;
    reply[12] = pb ? pb->powered_mask : 0;
    reply[13] = 0;
    reply[14] = !pb || pb->faulted;
    reply[15] = g->qualified_channels;
    reply[16] = 0; /* BLE ACK support: physically absent on A0. */
    if (pb && !pb->faulted) {
        for (uint8_t ch = 1; ch <= pb->fitted_channels; ++ch)
            if (pb->hal->channel_ready(pb->context, ch)) reply[13] |= (uint8_t)(1u << (ch - 1u));
    }
    const uint16_t crc = ph_crc16_ccitt_false(reply, PB_GATEWAY_REPLY_BYTES - 2);
    reply[17] = (uint8_t)crc;
    reply[18] = (uint8_t)(crc >> 8);
}

size_t pb_gateway_line(struct pb_gateway *g, const char *line, char *response, size_t capacity)
{
    static const char hex[] = "0123456789abcdef";
    const size_t prefix = sizeof(PB_GATEWAY_PREFIX) - 1;
    if (!line || !response || capacity < prefix + PB_GATEWAY_REPLY_BYTES * 2u + 1u ||
        strncmp(line, PB_GATEWAY_PREFIX, prefix)) return 0;
    uint8_t request[PB_GATEWAY_REQUEST_MAX], reply[PB_GATEWAY_REPLY_BYTES] = { 1 };
    size_t digits = 0;
    while (digits <= PB_GATEWAY_REQUEST_MAX * 2u && line[prefix + digits]) ++digits;
    if (digits < 28u || digits > PB_GATEWAY_REQUEST_MAX * 2u || digits % 2u) return 0;
    const size_t n = digits / 2u;
    for (size_t i = 0; i < n; ++i) {
        const int a = unhex(line[prefix + i * 2u]), b = unhex(line[prefix + i * 2u + 1u]);
        if (a < 0 || b < 0) return 0;
        request[i] = (uint8_t)((a << 4) | b);
    }
    const uint16_t crc = ph_crc16_ccitt_false(request, n - 2u);
    if (request[0] != 1 || request[11] + 14u != n ||
        request[n - 2] != (uint8_t)crc || request[n - 1] != (uint8_t)(crc >> 8)) return 0;
    memcpy(reply + 1, request + 1, 8);
    for (size_t i = 0; i < PB_GATEWAY_CACHE; ++i) {
        if (!g->request_size[i] || memcmp(g->requests[i] + 1, request + 1, 8)) continue;
        if (g->request_size[i] == n && !memcmp(g->requests[i], request, n))
            memcpy(reply, g->replies[i], sizeof(reply));
        else state(g, reply, PB_INVALID);
        goto encode;
    }
    state(g, reply, execute(g, request));
    {
        const size_t entry = g->next_cache;
        memcpy(g->requests[entry], request, n);
        memcpy(g->replies[entry], reply, sizeof(reply));
        g->request_size[entry] = (uint8_t)n;
        g->next_cache = (uint8_t)((entry + 1u) % PB_GATEWAY_CACHE);
    }
encode:
    memcpy(response, PB_GATEWAY_PREFIX, prefix);
    for (size_t i = 0; i < sizeof(reply); ++i) {
        response[prefix + i * 2] = hex[reply[i] >> 4];
        response[prefix + i * 2 + 1] = hex[reply[i] & 15u];
    }
    response[prefix + sizeof(reply) * 2] = '\0';
    return prefix + sizeof(reply) * 2;
}
