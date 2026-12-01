#include "pebble_gateway.h"
#include "pebble_hid.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct board {
    uint8_t powered, route;
    bool fail_tx, fail_drain;
    unsigned writes, enables, disables;
};
static bool park(void *ctx) { ((struct board *)ctx)->route = 0; return true; }
static bool enable(void *ctx, uint8_t ch) { struct board *b = ctx; b->powered |= (uint8_t)(1u << (ch - 1)); ++b->enables; return true; }
static bool drain(void *ctx) { return !((struct board *)ctx)->fail_drain; }
static bool disable(void *ctx, uint8_t ch) { struct board *b = ctx; assert(!b->route); b->powered &= (uint8_t)~(1u << (ch - 1)); ++b->disables; return true; }
static bool ready(void *ctx, uint8_t ch) { return (((struct board *)ctx)->powered & (1u << (ch - 1))) != 0; }
static bool route(void *ctx, uint8_t ch) { struct board *b = ctx; assert(!b->route && ready(ctx, ch)); b->route = ch; return true; }
static bool write_frame(void *ctx, const uint8_t *frame, size_t length)
{
    struct board *b = ctx;
    assert(b->route && length <= PH_MAX_FRAME);
    assert(frame[0] == 0xa5 && frame[1] == 0x5a && frame[2] == 1);
    const uint16_t crc = ph_crc16_ccitt_false(frame + 2, length - 4);
    assert(frame[length - 2] == (uint8_t)crc && frame[length - 1] == (uint8_t)(crc >> 8));
    ++b->writes;
    return !b->fail_tx;
}
static const struct pb_hal hal = {park, enable, drain, disable, ready, route, write_frame};

static void make_line(char *line, uint8_t token, uint8_t op, uint8_t ch, const uint8_t *data, uint8_t length)
{
    uint8_t request[PB_GATEWAY_REQUEST_MAX] = {1, token};
    request[9] = op; request[10] = ch; request[11] = length;
    if (length) memcpy(request + 12, data, length);
    const uint16_t crc = ph_crc16_ccitt_false(request, 12 + length);
    request[12 + length] = (uint8_t)crc; request[13 + length] = (uint8_t)(crc >> 8);
    strcpy(line, PB_GATEWAY_PREFIX);
    for (unsigned i = 0; i < 14u + length; ++i) sprintf(line + 5 + i * 2, "%02x", request[i]);
}

static uint8_t response_byte(const char *response, unsigned index)
{
    unsigned value;
    assert(sscanf(response + 5 + index * 2, "%2x", &value) == 1);
    return (uint8_t)value;
}

static void tests(void)
{
    struct board b = {0}; struct pb_controller pb; struct pb_gateway g;
    char request[PB_GATEWAY_LINE_MAX], reply[PB_GATEWAY_LINE_MAX], previous[PB_GATEWAY_LINE_MAX];
    assert(pb_init_sku(&pb, &hal, &b, 2, 2) == PB_LOCAL_OK);
    pb_gateway_init(&g, &pb, 0);
    make_line(request, 1, PB_GW_STATUS, 0, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) == 43);
    assert(response_byte(reply, 9) == PB_LOCAL_OK && response_byte(reply, 10) == 2);
    assert(response_byte(reply, 15) == 0 && response_byte(reply, 16) == 0);
    make_line(request, 2, PB_GW_ENABLE, 1, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_NOT_AUTHORIZED);
    assert(b.enables == 0);

    pb_gateway_init(&g, &pb, 2);
    make_line(request, 3, PB_GW_ENABLE, 2, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_LOCAL_OK);
    strcpy(previous, reply);
    assert(response_byte(reply, 12) == 2 && response_byte(reply, 13) == 2 && b.enables == 1);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && !strcmp(previous, reply) && b.enables == 1);
    make_line(request, 3, PB_GW_ENABLE, 1, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_INVALID);
    assert(b.enables == 1 && b.powered == 2);

    const uint8_t key[] = {PH_OP_KEYBOARD, 0, 0, 4, 0, 0, 0, 0, 0};
    make_line(request, 4, PB_GW_SEND, 2, key, sizeof(key));
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_LOCAL_OK);
    assert(b.writes == 1 && b.route == 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && b.writes == 1);
    request[8] = 'z';
    assert(!pb_gateway_line(&g, request, reply, sizeof(reply)) && b.writes == 1);
    make_line(request, 5, PB_GW_SEND, 1, key, sizeof(key));
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_NOT_READY);
    make_line(request, 6, PB_GW_ENABLE, 3, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_INVALID);
    make_line(request, 7, PB_GW_DISABLE, 2, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_LOCAL_OK);
    assert(b.writes == 4 && b.disables == 1 && b.powered == 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && b.disables == 1);

    make_line(request, 8, PB_GW_ENABLE, 2, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)));
    b.fail_tx = true;
    make_line(request, 9, PB_GW_DISABLE, 2, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_IO_FAULT);
    assert(pb.faulted && b.powered == 2 && b.disables == 1 && !b.route);
    make_line(request, 10, PB_GW_SEND, 2, key, sizeof(key));
    const unsigned written = b.writes;
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 9) == PB_IO_FAULT && b.writes == written);
    make_line(request, 11, PB_GW_STATUS, 0, NULL, 0);
    assert(pb_gateway_line(&g, request, reply, sizeof(reply)) && response_byte(reply, 14) == 1);
    assert(!pb_gateway_line(&g, request, reply, 3));
    assert(!pb_gateway_line(&g, "status", reply, sizeof(reply)));
    puts("gateway: framing, replay, qualification, routing, shutdown and fault tests passed");
}

int main(int argc, char **argv)
{
    if (argc > 1 && !strcmp(argv[1], "--stdio")) {
        struct board b = {.fail_tx = argc > 2 && !strcmp(argv[2], "--fail-tx")};
        struct pb_controller pb; struct pb_gateway g;
        assert(pb_init_sku(&pb, &hal, &b, 2, 2) == PB_LOCAL_OK);
        pb_gateway_init(&g, &pb, argc > 2 && !strcmp(argv[2], "--unqualified") ? 0 : 2);
        char line[PB_GATEWAY_LINE_MAX], reply[PB_GATEWAY_LINE_MAX];
        while (fgets(line, sizeof(line), stdin)) {
            line[strcspn(line, "\r\n")] = '\0';
            if (pb_gateway_line(&g, line, reply, sizeof(reply))) {
                puts(reply); fflush(stdout);
            }
        }
        return 0;
    }
    tests();
    return 0;
}
