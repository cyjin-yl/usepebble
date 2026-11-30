#include "pebble_recovery.h"

enum pb_boot_choice pb_recovery_choose(enum pb_reset_source reset, uint16_t previous_starts,
                                       bool (*pin_high)(void *),
                                       void (*wait_ms)(void *, uint32_t), void *ctx)
{
    if (reset != PB_RESET_FRESH && previous_starts >= PB_RECOVERY_STREAK) return PB_BOOT_FACTORY_STREAK;
    if (reset == PB_RESET_DEEP_SLEEP) return PB_BOOT_NORMAL;
    wait_ms(ctx, PB_RECOVERY_SAMPLE_MS);  /* External 10k/100nF settles before initial sample. */
    for (uint32_t elapsed = 0; ; elapsed += PB_RECOVERY_SAMPLE_MS) {
        if (pin_high(ctx)) return PB_BOOT_NORMAL;
        if (elapsed >= PB_RECOVERY_HOLD_MS) return PB_BOOT_FACTORY_BUTTON;
        wait_ms(ctx, PB_RECOVERY_SAMPLE_MS);
    }
}

void pb_health_init(struct pb_health *h, uint32_t now_ms)
{
    *h = (struct pb_health){ .started_ms = now_ms, .last_ms = now_ms };
}

enum pb_health_state pb_health_beat(struct pb_health *h, uint32_t now_ms, bool checks_ok)
{
    if (h->state != PB_HEALTH_PENDING) return h->state;
    const uint32_t elapsed = now_ms - h->started_ms, gap = now_ms - h->last_ms;
    if (!checks_ok || elapsed >= PB_HEALTH_DEADLINE_MS || gap > 2u * PB_HEALTH_SAMPLE_MS) {
        return h->state = PB_HEALTH_FAILED;
    }
    if (gap < PB_HEALTH_SAMPLE_MS - 50u) return PB_HEALTH_PENDING;
    h->last_ms = now_ms;
    ++h->count;
    if (h->count >= PB_HEALTH_MIN_BEATS && elapsed >= PB_HEALTH_MIN_MS) h->state = PB_HEALTH_PASSED;
    return h->state;
}
