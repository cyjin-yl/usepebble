#include "pebble.h"
#include "pebble_hid.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

struct fake_board {
    uint8_t enabled;
    uint8_t ready;
    uint8_t routed;
    bool route_fails;
    bool tx_fails;
    bool park_fails;
    bool drain_fails;
    bool disable_fails;
    bool power_lost_on_route;
    size_t events_len;
    char events[128];
    unsigned written;
    uint8_t channels[8];
    uint8_t frames[8][PH_MAX_FRAME];
    size_t sizes[8];
};

static uint8_t bit(uint8_t channel) { return (uint8_t)(1u << (channel - 1u)); }

static void event(struct fake_board *f, char e)
{
    assert(f->events_len + 1 < sizeof(f->events));
    f->events[f->events_len++] = e;
    f->events[f->events_len] = '\0';
}

static bool park(void *context)
{
    struct fake_board *f = context;
    event(f, 'P');
    if (!f->park_fails) {
        f->routed = 0;
    }
    return !f->park_fails;
}

static bool enable(void *context, uint8_t ch)
{
    struct fake_board *f = context;
    event(f, 'E');
    assert(!f->routed);
    f->enabled |= bit(ch);
    return true;
}

static bool ready(void *context, uint8_t ch)
{
    struct fake_board *f = context;
    event(f, '?');
    return (f->ready & f->enabled & bit(ch)) != 0;
}

static bool route(void *context, uint8_t ch)
{
    struct fake_board *f = context;
    event(f, 'R');
    assert(!f->routed && (f->ready & f->enabled & bit(ch)));
    f->routed = ch;
    if (f->power_lost_on_route) {
        f->ready &= (uint8_t)~bit(ch);
    }
    return !f->route_fails;
}

static bool write_and_drain(void *context, const uint8_t *frame, size_t len)
{
    struct fake_board *f = context;
    event(f, 'W');
    assert(f->routed && (f->ready & f->enabled & bit(f->routed)));
    assert(f->written < 8 && len <= PH_MAX_FRAME);
    f->channels[f->written] = f->routed;
    f->sizes[f->written] = len;
    memcpy(f->frames[f->written], frame, len);
    ++f->written;
    return !f->tx_fails;
}

static bool drain(void *context)
{
    struct fake_board *f = context;
    event(f, 'D');
    return !f->drain_fails;
}

static bool disable(void *context, uint8_t ch)
{
    struct fake_board *f = context;
    assert(!f->routed && f->events_len >= 2);
    assert(f->events[f->events_len - 2] == 'D' && f->events[f->events_len - 1] == 'P');
    event(f, 'O');
    if (f->disable_fails) {
        return false;
    }
    f->enabled &= (uint8_t)~bit(ch);
    f->ready &= (uint8_t)~bit(ch);
    return true;
}

static const struct pb_hal hal = {
    .park_tx = park,
    .enable_power = enable,
    .drain_tx = drain,
    .disable_power = disable,
    .channel_ready = ready,
    .route_tx = route,
    .write_and_drain = write_and_drain,
};

static void test_independent_routes(void)
{
    const uint8_t key[] = { 2, 0, 4, 0, 0, 0, 0, 0 };
    const uint8_t mouse[] = { 5, 0x80, 0x7f, 0xff };
    const uint8_t key_wire[] = { 0xa5, 0x5a, 1, 1, 8, 0, 2, 0, 4, 0, 0, 0, 0, 0, 0x89, 0x9c };
    const uint8_t mouse_wire[] = { 0xa5, 0x5a, 1, 2, 4, 0, 5, 0x80, 0x7f, 0xff, 0x27, 0x91 };
    struct pb_controller pb;
    struct fake_board f = { 0 };
    assert(pb_init(&pb, &hal, &f) == PB_LOCAL_OK);
    assert(pb_enable(&pb, 0) == PB_INVALID);
    assert(pb_enable(&pb, 3) == PB_LOCAL_OK);
    assert(pb_enable(&pb, 1) == PB_LOCAL_OK);
    assert(f.enabled == (bit(3) | bit(1)));
    assert(pb_send(&pb, 3, PH_OP_KEYBOARD, key, sizeof(key)) == PB_NOT_READY);
    assert(strcmp(f.events, "PPEPE?") == 0 && !f.written);

    f.ready = f.enabled;
    assert(pb_send(&pb, 3, PH_OP_KEYBOARD, key, sizeof(key)) == PB_LOCAL_OK);
    assert(pb_send(&pb, 1, PH_OP_MOUSE, mouse, sizeof(mouse)) == PB_LOCAL_OK);
    assert(strcmp(f.events, "PPEPE??PR?WP?PR?WP") == 0);
    assert(!f.routed && f.enabled == (bit(3) | bit(1)));
    assert(f.written == 2 && f.channels[0] == 3 && f.channels[1] == 1);
    assert(f.sizes[0] == sizeof(key_wire) && memcmp(f.frames[0], key_wire, sizeof(key_wire)) == 0);
    assert(f.sizes[1] == sizeof(mouse_wire) && memcmp(f.frames[1], mouse_wire, sizeof(mouse_wire)) == 0);
}

static void test_neutralize_and_validation(void)
{
    struct pb_controller pb;
    struct fake_board f = { .ready = 1, .enabled = 1 };
    assert(pb_init(&pb, &hal, &f) == PB_LOCAL_OK);
    const uint8_t invalid_pen[] = { 3, 0xff, 0x80, 0, 0 };
    const uint8_t invalid_slot[2] = { 4, 0 };
    assert(pb_send(&pb, 1, PH_OP_MOUSE, NULL, PH_MOUSE_LEN) == PB_INVALID);
    assert(pb_send(&pb, 1, 0xff, NULL, 0) == PB_INVALID);
    assert(pb_send(&pb, 1, PH_OP_SELECT_BOND, invalid_slot, sizeof(invalid_slot)) == PB_INVALID);
    assert(pb_send(&pb, 1, PH_OP_DIGITIZER, invalid_pen, sizeof(invalid_pen)) == PB_INVALID);
    assert(pb_neutralize(&pb, 1, 0x8000, 0) == PB_INVALID);
    assert(strcmp(f.events, "P") == 0);
    assert(pb_neutralize(&pb, 1, 0x1234, 0x5678) == PB_LOCAL_OK);
    assert(f.written == 3 && f.enabled == 1 && !f.routed);
    const uint8_t zero_keys[PH_KEYBOARD_LEN] = { 0 };
    const uint8_t zero_mouse[PH_MOUSE_LEN] = { 0 };
    const uint8_t pen_up[] = { 0, 0x34, 0x12, 0x78, 0x56 };
    assert(f.frames[0][3] == PH_OP_KEYBOARD && memcmp(f.frames[0] + 6, zero_keys, sizeof(zero_keys)) == 0);
    assert(f.frames[1][3] == PH_OP_MOUSE && memcmp(f.frames[1] + 6, zero_mouse, sizeof(zero_mouse)) == 0);
    assert(f.frames[2][3] == PH_OP_DIGITIZER && memcmp(f.frames[2] + 6, pen_up, sizeof(pen_up)) == 0);
}

static void test_route_and_tx_faults(void)
{
    struct pb_controller pb;
    struct fake_board f = { .ready = 1, .enabled = 1, .power_lost_on_route = true };
    assert(pb_init(&pb, &hal, &f) == PB_LOCAL_OK);
    assert(pb_send(&pb, 1, PH_OP_PAIR, NULL, 0) == PB_NOT_READY);
    assert(!f.routed && !f.written && !pb.faulted);
    f.power_lost_on_route = false;
    f.ready = 1;
    f.route_fails = true;
    assert(pb_send(&pb, 1, PH_OP_PAIR, NULL, 0) == PB_IO_FAULT);
    assert(!f.routed && !f.written && pb.faulted);
    assert(pb_enable(&pb, 2) == PB_IO_FAULT && f.enabled == 1);

    f.route_fails = false;
    f.tx_fails = true;
    assert(pb_init(&pb, &hal, &f) == PB_LOCAL_OK);
    assert(pb_neutralize(&pb, 1, 0, 0) == PB_IO_FAULT);
    assert(!f.routed && pb.faulted && f.written == 1);
    assert(pb_neutralize(&pb, 1, 0, 0) == PB_IO_FAULT && f.written == 1);
    assert(pb_disable(&pb, 1, true) == PB_IO_FAULT && f.enabled == 1);
    assert(!strchr(f.events, 'D') && !strchr(f.events, 'O'));

    f.park_fails = true;
    assert(pb_init(&pb, &hal, &f) == PB_IO_FAULT);
    assert(pb_enable(&pb, 2) == PB_IO_FAULT && f.enabled == 1);
}

static void test_explicit_disable(void)
{
    struct pb_controller pb;
    struct fake_board f = { .enabled = 9, .ready = 9 };
    struct pb_hal incomplete_hal = hal;
    incomplete_hal.disable_power = NULL;
    assert(pb_init(&pb, &incomplete_hal, &f) == PB_INVALID && !f.events_len);
    assert(pb_init(&pb, &hal, &f) == PB_LOCAL_OK);
    assert(pb_disable(&pb, 0, true) == PB_INVALID);
    assert(pb_disable(&pb, 5, true) == PB_INVALID);
    assert(pb_disable(&pb, 4, false) == PB_NOT_AUTHORIZED);
    assert(strcmp(f.events, "P") == 0 && f.enabled == 9);

    assert(pb_send(&pb, 4, PH_OP_PAIR, NULL, 0) == PB_LOCAL_OK);
    assert(pb_disable(&pb, 4, true) == PB_LOCAL_OK);
    assert(strcmp(f.events, "P?PR?WPDPO") == 0 && f.written == 1);
    assert(f.enabled == bit(1) && !f.routed);
    assert(pb_disable(&pb, 4, true) == PB_LOCAL_OK);
    assert(f.enabled == bit(1) && f.written == 1);
    assert(pb_send(&pb, 4, PH_OP_PAIR, NULL, 0) == PB_NOT_READY);
    assert(pb_send(&pb, 1, PH_OP_PAIR, NULL, 0) == PB_LOCAL_OK);
    assert(f.written == 2 && f.channels[1] == 1);
}

static void test_disable_faults(void)
{
    const char *const events[] = { "PDP", "PDP", "PDPO" };
    for (unsigned failure = 0; failure < 3; ++failure) {
        struct pb_controller pb;
        struct fake_board f = { .enabled = 3, .ready = 3 };
        assert(pb_init(&pb, &hal, &f) == PB_LOCAL_OK);
        f.drain_fails = failure == 0;
        f.park_fails = failure == 1;
        f.disable_fails = failure == 2;
        assert(pb_disable(&pb, 1, true) == PB_IO_FAULT);
        assert(pb.faulted && f.enabled == 3 && !f.written);
        assert(strcmp(f.events, events[failure]) == 0);
        assert(pb_disable(&pb, 2, true) == PB_IO_FAULT);
        assert(strcmp(f.events, events[failure]) == 0);
    }
}

static void test_sku_capacity_and_safe_reduction(void)
{
    for (uint8_t fitted = 1; fitted <= PB_CHANNELS; ++fitted) {
        struct pb_controller pb;
        struct fake_board f = { 0 };
        assert(pb_init_sku(&pb, &hal, &f, fitted, fitted) == PB_LOCAL_OK);
        assert(pb_enable(&pb, fitted) == PB_LOCAL_OK);
        assert(pb_enable(&pb, fitted + 1u) == PB_INVALID);
        assert(pb_set_active_limit(&pb, fitted + 1u, true) == PB_INVALID);
        f.ready = f.enabled;
        if (fitted > 1) {
            assert(pb_set_active_limit(&pb, 1, false) == PB_NOT_AUTHORIZED);
            assert(pb.active_limit == fitted && f.enabled);
            assert(pb_set_active_limit(&pb, 1, true) == PB_LOCAL_OK);
            assert(pb.active_limit == 1 && !f.enabled);
            assert(f.written == 3 && f.frames[0][3] == PH_OP_KEYBOARD);
            assert(f.frames[1][3] == PH_OP_MOUSE && f.frames[2][3] == PH_OP_DIGITIZER);
            assert(pb_enable(&pb, fitted) == PB_INVALID);
            assert(pb_set_active_limit(&pb, fitted, true) == PB_LOCAL_OK);
            assert(pb_enable(&pb, fitted) == PB_LOCAL_OK);
        }
    }
    struct pb_controller pb;
    struct fake_board f = { 0 };
    assert(pb_init_sku(&pb, &hal, &f, 0, 1) == PB_INVALID);
    assert(pb_init_sku(&pb, &hal, &f, 5, 4) == PB_INVALID);
    assert(pb_init_sku(&pb, &hal, &f, 1, 2) == PB_INVALID);
    assert(pb_init_sku(&pb, &hal, &f, 2, 2) == PB_LOCAL_OK);
    assert(pb_enable(&pb, 2) == PB_LOCAL_OK);
    f.ready = f.enabled;
    f.tx_fails = true;
    assert(pb_set_active_limit(&pb, 1, true) == PB_IO_FAULT);
    assert(pb.active_limit == 2 && f.enabled == bit(2) && pb.faulted);
    assert(!strchr(f.events, 'O')); /* failure never powers off before release */
}

static void test_button_clicks(void)
{
    struct pb_button b;
    pb_button_init(&b, true, 0);
    assert(pb_button_sample(&b, false, 1) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 5) == PB_BUTTON_NONE);  /* Press bounce. */
    assert(pb_button_sample(&b, false, 8) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 32) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 33) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 40) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 49) == PB_BUTTON_NONE);  /* Release bounce. */
    assert(pb_button_sample(&b, true, 52) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 76) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 77) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 376) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 377) == PB_BUTTON_SINGLE);
    assert(pb_button_sample(&b, true, 600) == PB_BUTTON_NONE);

    assert(pb_button_sample(&b, false, 610) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 635) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 640) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 665) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 700) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 725) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 740) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 765) == PB_BUTTON_DOUBLE);
    assert(pb_button_sample(&b, true, 1000) == PB_BUTTON_NONE);
}

static void test_button_boundaries(void)
{
    struct pb_button b;
    pb_button_init(&b, false, 0);
    assert(pb_button_sample(&b, true, 10) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 35) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 500) == PB_BUTTON_NONE); /* Held at boot. */

    pb_button_init(&b, true, 0);
    assert(pb_button_sample(&b, false, 5) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 30) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 35) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 60) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 300) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, 325) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 335) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 359) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 360) == PB_BUTTON_SINGLE); /* Exact deadline. */
    assert(pb_button_sample(&b, true, 660) == PB_BUTTON_SINGLE);

    pb_button_init(&b, true, UINT32_MAX - 100u);
    assert(pb_button_sample(&b, false, UINT32_MAX - 99u) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, UINT32_MAX - 74u) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, UINT32_MAX - 9u) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 14) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 15) == PB_BUTTON_NONE); /* Debounce across wrap. */
    assert(pb_button_sample(&b, true, 314) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 315) == PB_BUTTON_SINGLE);

    pb_button_init(&b, true, UINT32_MAX - 60u);
    assert(pb_button_sample(&b, false, UINT32_MAX - 59u) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, false, UINT32_MAX - 34u) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, UINT32_MAX - 30u) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, UINT32_MAX - 5u) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 293) == PB_BUTTON_NONE);
    assert(pb_button_sample(&b, true, 294) == PB_BUTTON_SINGLE); /* Window across wrap. */
}

int main(void)
{
    test_independent_routes();
    test_neutralize_and_validation();
    test_route_and_tx_faults();
    test_explicit_disable();
    test_disable_faults();
    test_button_clicks();
    test_sku_capacity_and_safe_reduction();
    test_button_boundaries();
    puts("pebble: route and wire frames, neutral release, confirmed power-off and button tests passed");
    return 0;
}
