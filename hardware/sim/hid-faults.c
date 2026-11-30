/* Host simulation of the actual S3 HID sender, PAIR button and CH58x parser.
 * A single executor serializes calls; the HAL can lose power after routing. */
#include "pebble_hid.h"
#include "pebble.h"

#include <assert.h>
#include <inttypes.h>
#include <stdio.h>

#define TRIALS 2048u

struct sink {
    unsigned reports;
    unsigned releases;
    bool key_down;
};

struct board {
    struct ph_core radio[PB_CHANNELS];
    struct sink sink[PB_CHANNELS];
    unsigned powered;
    uint8_t routed;
    bool cut_on_route;
    bool drained;
};

static uint32_t rnd(uint32_t *s)
{
    *s ^= *s << 13;
    *s ^= *s >> 17;
    *s ^= *s << 5;
    return *s;
}

static bool usb_ready(void *ctx) { (void)ctx; return true; }

static void report(void *ctx, enum ph_transport transport, uint8_t id,
                   const uint8_t *payload, size_t size)
{
    struct sink *s = ctx;
    assert(transport == PH_USB);
    ++s->reports;
    if (id == PH_REPORT_KEYBOARD) {
        assert(size == PH_KEYBOARD_LEN);
        s->key_down = payload[2] != 0;
        if (!s->key_down) ++s->releases;
    }
}

static const struct ph_hal radio_hal = { .usb_ready = usb_ready, .hid_send = report };

static unsigned bit(uint8_t ch) { return 1u << (ch - 1u); }

static bool park(void *ctx)
{
    ((struct board *)ctx)->routed = 0;
    return true;
}

static bool enable(void *ctx, uint8_t ch)
{
    struct board *b = ctx;
    assert(!b->routed);
    b->powered |= bit(ch);
    return true;
}

static bool ready(void *ctx, uint8_t ch)
{
    return (((struct board *)ctx)->powered & bit(ch)) != 0u;
}

static bool route(void *ctx, uint8_t ch)
{
    struct board *b = ctx;
    assert(!b->routed && ready(b, ch));
    b->routed = ch;
    if (b->cut_on_route) {
        b->powered &= ~bit(ch);
        b->cut_on_route = false;
    }
    return true;
}

static bool transmit(void *ctx, const uint8_t *frame, size_t len)
{
    struct board *b = ctx;
    assert(b->routed && ready(b, b->routed));
    ph_core_receive(&b->radio[b->routed - 1u], frame, len);
    b->drained = true;
    return true;
}

static bool drain(void *ctx) { ((struct board *)ctx)->drained = true; return true; }

static bool disable(void *ctx, uint8_t ch)
{
    struct board *b = ctx;
    assert(!b->routed && b->drained);
    b->powered &= ~bit(ch);
    return true;
}

static const struct pb_hal board_hal = {
    .park_tx = park, .enable_power = enable, .channel_ready = ready,
    .route_tx = route, .write_and_drain = transmit, .drain_tx = drain,
    .disable_power = disable,
};

static void wire_trial(uint32_t *rng, bool corruption)
{
    /* Published keyboard test vector, with no embedded SOF. */
    static const uint8_t good[] = { 0xa5, 0x5a, 1, 1, 8, 0, 2, 0, 4, 0, 0, 0, 0, 0, 0x89, 0x9c };
    uint8_t bad[sizeof(good)];
    unsigned length = sizeof(bad);
    for (unsigned i = 0; i < length; ++i) bad[i] = good[i];
    if (corruption) {
        const unsigned index = 2u + rnd(rng) % (length - 2u);
        bad[index] ^= (uint8_t)(1u << (rnd(rng) % 8u));
    } else {
        length = 1u + rnd(rng) % (length - 1u);
    }
    struct sink s = {0};
    struct ph_core parser;
    ph_core_init(&parser, &radio_hal, &s, 0, PH_NO_SLOT);
    ph_core_receive(&parser, bad, length);
    assert(s.reports == 0);
    /* With or without an inter-byte timeout, a following good frame recovers. */
    if (rnd(rng) & 1u) ph_core_uart_reset(&parser);
    for (unsigned i = 0; i < sizeof(good);) {
        unsigned chunk = 1u + rnd(rng) % (sizeof(good) - i);
        ph_core_receive(&parser, good + i, chunk);
        i += chunk;
    }
    assert(s.reports == 1 && s.key_down);
}

static bool release_event(uint32_t *rng, bool held_at_boot)
{
    struct pb_button button;
    uint32_t t = rnd(rng); /* Includes wrapped tick values when sampled past UINT32_MAX. */
    pb_button_init(&button, !held_at_boot, t);
    if (!held_at_boot) {
        assert(pb_button_sample(&button, false, ++t) == PB_BUTTON_NONE);
        t += PB_BUTTON_DEBOUNCE_MS;
        assert(pb_button_sample(&button, false, t) == PB_BUTTON_NONE);
    }
    assert(pb_button_sample(&button, true, ++t) == PB_BUTTON_NONE);
    t += 1u + rnd(rng) % (PB_BUTTON_DEBOUNCE_MS - 1u);
    assert(pb_button_sample(&button, false, t) == PB_BUTTON_NONE);
    assert(pb_button_sample(&button, true, ++t) == PB_BUTTON_NONE);
    t += PB_BUTTON_DEBOUNCE_MS;
    assert(pb_button_sample(&button, true, t) == PB_BUTTON_NONE);
    assert(pb_button_sample(&button, true, t + PB_BUTTON_DOUBLE_MS - 1u) == PB_BUTTON_NONE);
    const enum pb_button_event e = pb_button_sample(&button, true, t + PB_BUTTON_DOUBLE_MS);
    assert(e == (held_at_boot ? PB_BUTTON_NONE : PB_BUTTON_SINGLE));
    assert(pb_button_sample(&button, true, t + PB_BUTTON_DOUBLE_MS + 1u) == PB_BUTTON_NONE);
    return e == PB_BUTTON_SINGLE;
}

static void race_trial(uint32_t *rng)
{
    struct board b = {0};
    struct pb_controller pb;
    for (unsigned i = 0; i < PB_CHANNELS; ++i)
        ph_core_init(&b.radio[i], &radio_hal, &b.sink[i], 0, PH_NO_SLOT);
    assert(pb_init(&pb, &board_hal, &b) == PB_LOCAL_OK);
    const uint8_t from = (uint8_t)(1u + rnd(rng) % PB_CHANNELS);
    const uint8_t to = (uint8_t)(1u + (from - 1u + 1u + rnd(rng) % (PB_CHANNELS - 1u)) % PB_CHANNELS);
    const uint8_t press[PH_KEYBOARD_LEN] = { 0, 0, 4 };
    assert(from != to && pb_enable(&pb, from) == PB_LOCAL_OK);
    assert(pb_send(&pb, from, PH_OP_KEYBOARD, press, sizeof(press)) == PB_LOCAL_OK);
    const bool enable_first = (rnd(rng) & 1u) != 0;
    const bool held_at_boot = (rnd(rng) & 1u) != 0;
    const bool act = release_event(rng, held_at_boot);
    const bool lost_power = act && ((rnd(rng) & 1u) != 0);
    if (enable_first) assert(pb_enable(&pb, to) == PB_LOCAL_OK);
    if (act) {
        b.cut_on_route = lost_power;
        assert(pb_neutralize(&pb, from, 0, 0) == (lost_power ? PB_NOT_READY : PB_LOCAL_OK));
    }
    if (!enable_first) assert(pb_enable(&pb, to) == PB_LOCAL_OK);
    /* A click or a local UART drain never authorizes a power-off. */
    assert(pb_disable(&pb, from, false) == PB_NOT_AUTHORIZED);
    assert(!b.routed && b.powered == (bit(to) | (lost_power ? 0u : bit(from))));
    for (unsigned i = 0; i < PB_CHANNELS; ++i) {
        const bool released = act && !lost_power;
        assert(b.sink[i].reports == (i == from - 1u ? (released ? 4u : 1u) : 0u));
        assert(b.sink[i].releases == (unsigned)(i == from - 1u && released));
        assert(b.sink[i].key_down == (i == from - 1u && !released));
    }
    if (act && !lost_power) {
        b.drained = false;
        assert(pb_disable(&pb, from, true) == PB_LOCAL_OK && b.powered == bit(to));
    }
}

int main(void)
{
    static const uint32_t seeds[] = {0x58f32a01u, 0x58f32a02u, 0x58f32a03u, 0x58f32a04u};
    for (unsigned j = 0; j < sizeof(seeds) / sizeof(seeds[0]); ++j) {
        uint32_t state = seeds[j];
        for (unsigned i = 0; i < TRIALS; ++i) {
            wire_trial(&state, false);
            wire_trial(&state, true);
            race_trial(&state);
        }
        printf("seed=0x%08" PRIx32 " HID truncation=%u/%u CRC/header bit flip=%u/%u "
               "serialized release/enable/power-loss=%u/%u\n", seeds[j],
               TRIALS, TRIALS, TRIALS, TRIALS, TRIALS, TRIALS);
    }
    return 0;
}
