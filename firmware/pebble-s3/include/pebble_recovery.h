#ifndef AIRKVM_PEBBLE_RECOVERY_H
#define AIRKVM_PEBBLE_RECOVERY_H

#include <stdbool.h>
#include <stdint.h>

#define PB_PAIR_GPIO 2
#define PB_RECOVERY_SAMPLE_MS 5u
#define PB_RECOVERY_HOLD_MS 5000u
#define PB_RECOVERY_STREAK 3u

enum pb_reset_source { PB_RESET_FRESH, PB_RESET_WARM, PB_RESET_DEEP_SLEEP };
enum pb_boot_choice { PB_BOOT_NORMAL, PB_BOOT_FACTORY_BUTTON, PB_BOOT_FACTORY_STREAK };

/* The SDK's CRC-checked RTC count covers successful image starts, including
 * factory. Known power/brownout starts use zero. No flash mutation here. The
 * physical hold requires continuous sampled low after GPIO/RC settle. */
enum pb_boot_choice pb_recovery_choose(enum pb_reset_source reset, uint16_t previous_starts,
                                       bool (*pin_high)(void *),
                                       void (*wait_ms)(void *, uint32_t), void *ctx);

#define PB_HEALTH_SAMPLE_MS 500u
#define PB_HEALTH_MIN_BEATS 8u
#define PB_HEALTH_MIN_MS 4000u
#define PB_HEALTH_DEADLINE_MS 7000u

enum pb_health_state { PB_HEALTH_PENDING, PB_HEALTH_PASSED, PB_HEALTH_FAILED };
struct pb_health {
    uint32_t started_ms, last_ms;
    unsigned count;
    enum pb_health_state state;
};

/* Millisecond time may wrap. Only accept timely, repeated hardware and
 * watchdog check results. No storage changes until the window passes. */
void pb_health_init(struct pb_health *health, uint32_t now_ms);
enum pb_health_state pb_health_beat(struct pb_health *health, uint32_t now_ms, bool checks_ok);

#endif
