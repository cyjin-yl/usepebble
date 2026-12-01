#ifndef PEBBLE_GATEWAY_H
#define PEBBLE_GATEWAY_H

#include "pebble.h"

/* USB console lines carry hex, so recovery commands and partial binary input
 * cannot be confused. CRC is framing integrity, not authorization. */
#define PB_GATEWAY_PREFIX "@PB1 "
#define PB_GATEWAY_REQUEST_MAX 30u
#define PB_GATEWAY_REPLY_BYTES 19u
#define PB_GATEWAY_LINE_MAX 68u
#define PB_GATEWAY_CACHE 8u

#define PB_GW_STATUS 0u
#define PB_GW_ENABLE 1u
#define PB_GW_SEND 2u
#define PB_GW_DISABLE 3u

struct pb_gateway {
    struct pb_controller *controller;
    uint8_t qualified_channels;
    uint8_t next_cache;
    uint8_t request_size[PB_GATEWAY_CACHE];
    uint8_t requests[PB_GATEWAY_CACHE][PB_GATEWAY_REQUEST_MAX];
    uint8_t replies[PB_GATEWAY_CACHE][PB_GATEWAY_REPLY_BYTES];
};

/* qualified_channels is a locally configured board/power profile, not a host
 * claim. Zero permits status only. A0 has no rail-PG or BLE response wires. */
void pb_gateway_init(struct pb_gateway *gateway, struct pb_controller *controller,
                     uint8_t qualified_channels);
/* Returns a complete response without newline, or zero for malformed framing.
 * The caller provides PB_GATEWAY_LINE_MAX bytes. Repeated recent tokens return
 * their cached result without replaying I/O; conflicting reuse is rejected. */
size_t pb_gateway_line(struct pb_gateway *gateway, const char *line,
                       char *response, size_t capacity);

#endif
