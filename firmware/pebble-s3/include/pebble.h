#ifndef PEBBLE_CONTROLLER_H
#define PEBBLE_CONTROLLER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PB_CHANNELS 4u

enum pb_result {
    PB_LOCAL_OK,  /* Local operation completed; never a radio/host ACK. */
    PB_INVALID,
    PB_NOT_READY,
    PB_IO_FAULT,
    PB_NOT_AUTHORIZED,
};

struct pb_hal {
    /* Detach the UART from all pads. Abort outstanding TX if necessary. Leave
     * all ESP TX pads high-Z with internal pulls disabled; board pull-ups
     * provide idle high. Return true only once every pad is parked. */
    bool (*park_tx)(void *context);
    /* Idempotently assert one load enable. Do not toggle other channels. */
    bool (*enable_power)(void *context, uint8_t channel);
    /* Bounded wait for UART idle, through the last stop bit, without aborting.
     * Used before a deliberate power-off. */
    bool (*drain_tx)(void *context);
    /* Idempotently deassert only this load enable after drain and park. Make
     * channel_ready false before returning success; no rail voltage implied. */
    bool (*disable_power)(void *context, uint8_t channel);
    /* Board readiness policy satisfied: wired rail/buffer PG when available,
     * otherwise an explicitly qualified startup/operating profile. A0 has no
     * per-rail PG; its elapsed guard must not be reported as voltage telemetry. */
    bool (*channel_ready)(void *context, uint8_t channel);
    /* Select exactly one ready branch, starting from UART idle. */
    bool (*route_tx)(void *context, uint8_t channel);
    /* Synchronous bounded frame write; true only after the last stop bit. */
    bool (*write_and_drain)(void *context, const uint8_t *frame, size_t len);
};

struct pb_controller {
    const struct pb_hal *hal;
    void *context;
    bool faulted;
    uint8_t fitted_channels;
    uint8_t active_limit;
    uint8_t powered_mask;
};

/* Channels are numbered 1-4, as on the board. Calls must be serialized in
 * one control task, not reentered from HAL callbacks or ISR context. */
enum pb_result pb_init(struct pb_controller *pb, const struct pb_hal *hal, void *context);
/* Read fitted_channels from the board variant, never from an untrusted host.
 * active_limit may be reduced at runtime, and cannot exceed fitted channels. */
enum pb_result pb_init_sku(struct pb_controller *pb, const struct pb_hal *hal, void *context,
                           uint8_t fitted_channels, uint8_t active_limit);
/* Deliberate reduction releases and drains each removed radio before power
 * off. Failure preserves the old logical limit and reports the local failure;
 * already disabled rails stay off. No BLE-delivery acknowledgement implied. */
enum pb_result pb_set_active_limit(struct pb_controller *pb, uint8_t limit, bool locally_confirmed);
enum pb_result pb_enable(struct pb_controller *pb, uint8_t channel);
/* Separate from release: the caller must authorize and confirm safe local
 * power-off for this channel. False performs no I/O. A drained UART report,
 * a UART fault, or a button event alone never constitutes that confirmation. */
enum pb_result pb_disable(struct pb_controller *pb, uint8_t channel, bool locally_confirmed);
enum pb_result pb_send(struct pb_controller *pb, uint8_t channel, uint8_t opcode,
                       const uint8_t *payload, size_t len);
/* Best-effort neutral reports, not power-off. Supply the last pen coordinates
 * (0..32767), or zeroes if no pen position is known. */
enum pb_result pb_neutralize(struct pb_controller *pb, uint8_t channel,
                             uint16_t x, uint16_t y);

#define PB_BUTTON_DEBOUNCE_MS 25u
#define PB_BUTTON_DOUBLE_MS 300u

enum pb_button_event { PB_BUTTON_NONE, PB_BUTTON_SINGLE, PB_BUTTON_DOUBLE };

struct pb_button {
    uint32_t raw_since_ms;
    uint32_t first_release_ms;
    bool raw_high;
    bool stable_high;
    bool pressed;
    bool pending;
};

/* Feed the active-low PAIR_N pin level (true = high) at regular intervals.
 * now_ms is a monotonic millisecond counter modulo 2^32. These functions only
 * classify clicks; an event has no effect on the controller or load switches. */
void pb_button_init(struct pb_button *button, bool pin_high, uint32_t now_ms);
enum pb_button_event pb_button_sample(struct pb_button *button, bool pin_high,
                                      uint32_t now_ms);

#endif
