#include "bootloader_common.h"
#include "bootloader_utility.h"
#include "esp_log.h"
#include "esp_rom_gpio.h"
#include "esp_rom_sys.h"
#include "hal/gpio_ll.h"
#include "hal/wdt_hal.h"
#include "pebble_recovery.h"

/* ESP-IDF bootloader hooks are weak. Force extraction of this object. */
void bootloader_hooks_include(void) {}

static bool pin_high(void *ctx)
{
    (void)ctx;
    return gpio_ll_get_level(&GPIO, PB_PAIR_GPIO) != 0;
}

static void delay_ms(void *ctx, uint32_t ms)
{
    (void)ctx;
    esp_rom_delay_us(ms * 1000u);
}

static void feed_boot_wdt(void)
{
    wdt_hal_context_t ctx = RWDT_HAL_CONTEXT_DEFAULT();
    wdt_hal_write_protect_disable(&ctx);
    wdt_hal_feed(&ctx);
    wdt_hal_write_protect_enable(&ctx);
}

void bootloader_after_init(void)
{
    /* ESP32-S3 0x01 aliases chip power-on, chip brownout and chip super-WDT.
     * Treat all three as fresh: an RTC record is not dependable on that path. */
    const soc_reset_reason_t raw = esp_rom_get_reset_reason(0);
    const enum pb_reset_source reset = raw == RESET_REASON_CHIP_POWER_ON || raw == RESET_REASON_SYS_BROWN_OUT
        ? PB_RESET_FRESH : raw == RESET_REASON_CORE_DEEP_SLEEP ? PB_RESET_DEEP_SLEEP : PB_RESET_WARM;
    if (reset == PB_RESET_FRESH) bootloader_common_reset_rtc_retain_mem();
    const uint16_t streak = bootloader_common_get_rtc_retain_mem_reboot_counter();
    if (reset != PB_RESET_DEEP_SLEEP) {
        esp_rom_gpio_pad_select_gpio(PB_PAIR_GPIO);
        gpio_ll_output_disable(&GPIO, PB_PAIR_GPIO);
        gpio_ll_input_enable(&GPIO, PB_PAIR_GPIO);
        esp_rom_gpio_pad_pullup_only(PB_PAIR_GPIO);
    }
    /* Bound the physical sample and flash verification with independent RTC
     * watchdog budgets. Never feed in the sampling loop. */
    feed_boot_wdt();
    const enum pb_boot_choice selected = pb_recovery_choose(reset, streak, pin_high, delay_ms, NULL);
    if (selected == PB_BOOT_NORMAL) return;
    feed_boot_wdt();
    ESP_LOGI("pebble-boot", "%s; direct factory recovery (raw reset %u, prior starts %u)",
             selected == PB_BOOT_FACTORY_BUTTON ? "PAIR held" : "startup streak",
             (unsigned)raw, (unsigned)streak);
    bootloader_state_t installed = { 0 };
    if (!bootloader_utility_load_partition_table(&installed) || !installed.factory.size) {
        ESP_LOGE("pebble-boot", "Factory partition unavailable; use ROM download mode");
        bootloader_reset();
        return;
    }
    /* Do not call the normal selector: that can mark an OTA trial aborted.
     * Exclude all alternate partitions so an invalid factory image never
     * falls through to third-party code while PAIR_N is held. */
    const bootloader_state_t factory_only = { .factory = installed.factory };
    bootloader_utility_load_boot_image(&factory_only, FACTORY_INDEX);
}
