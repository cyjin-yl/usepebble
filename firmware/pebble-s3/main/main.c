#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "bootloader_common.h"
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "pebble.h"
#include "pebble_recovery.h"
#include "recovery_http.h"
#include "radio_gateway.h"
#include "pebble_gateway.h"

#if !CONFIG_IDF_TARGET_ESP32S3 || !CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE || \
    !CONFIG_ESPTOOLPY_FLASHSIZE_8MB || CONFIG_SPIRAM || !CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG || \
    !CONFIG_BOOTLOADER_WDT_ENABLE || !CONFIG_ESP_TASK_WDT_INIT || !CONFIG_ESP_TASK_WDT_PANIC || \
    !CONFIG_BOOTLOADER_CUSTOM_RESERVE_RTC || !CONFIG_ESP_MAIN_TASK_AFFINITY_CPU0
#error "Use the checked-in ESP32-S3 N8 factory defaults (8 MB, no PSRAM, USB console and OTA rollback)"
#endif
#if CONFIG_SECURE_BOOT || CONFIG_SECURE_FLASH_ENC_ENABLED || CONFIG_BOOTLOADER_SKIP_VALIDATE_IN_DEEP_SLEEP
#error "Secure boot, encryption and deep sleep fast-path require a reviewed partition/recovery policy"
#endif
#if CONFIG_ESP_WIFI_NVS_ENABLED || CONFIG_ESP_PHY_CALIBRATION_AND_DATA_STORAGE
#error "Factory recovery Wi-Fi must not depend on application NVS"
#endif

#if CONFIG_PEBBLE_FITTED_CHANNELS < 1 || CONFIG_PEBBLE_FITTED_CHANNELS > 4
#error "Pebble fitted radio count must match a 1-4 channel assembly variant"
#endif

static const char *TAG = "pebble";
#define PIN(n) (UINT64_C(1) << (n))
#define PB_USB_PRESENT_N GPIO_NUM_16
static bool factory, board_ready;
static i2c_master_bus_handle_t i2c_bus;

static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

static esp_err_t safe_pins(void)
{
    const gpio_config_t parked = {
        .pin_bit_mask = PIN(8) | PIN(9) | PIN(10) | PIN(11) | PIN(14),
        .mode = GPIO_MODE_INPUT,
    };
    const gpio_config_t inputs = {
        .pin_bit_mask = PIN(PB_PAIR_GPIO) | PIN(PB_USB_PRESENT_N), .mode = GPIO_MODE_INPUT,
    };
    esp_err_t err = gpio_config(&parked);
    if (err != ESP_OK) return err;
    err = gpio_config(&inputs);
    if (err != ESP_OK) return err;

    const gpio_config_t dark = {
        .pin_bit_mask = PIN(4) | PIN(5) | PIN(6) | PIN(7) | PIN(15) | PIN(17),
        .mode = GPIO_MODE_OUTPUT,
    };
    for (unsigned i = 0; i < 32; ++i) {
        if (dark.pin_bit_mask & PIN(i)) {
            err = gpio_set_level((gpio_num_t)i, 0);  /* Preload before enabling output. */
            if (err != ESP_OK) return err;
        }
    }
    return gpio_config(&dark); /* CH rails off; BQ24074 remains in USB100. */
}

static esp_err_t i2c_init(void)
{
    const i2c_master_bus_config_t cfg = {
        .i2c_port = I2C_NUM_0, .sda_io_num = GPIO_NUM_12, .scl_io_num = GPIO_NUM_13,
        .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = false,   /* Use the board's 4.7k network. */
    };
    return i2c_new_master_bus(&cfg, &i2c_bus);   /* No unqualified panel/accessory writes. */
}

static bool i2c_lines_idle(void)
{
    return gpio_get_level(GPIO_NUM_12) && gpio_get_level(GPIO_NUM_13);
}

static bool i2c_check(void)
{
    if (!i2c_lines_idle()) return false;
    /* Address-only diagnostic. A missing optional OLED is a valid NACK; a
     * timeout or stuck-low bus is not. This neither renders nor identifies a panel. */
    const esp_err_t result = i2c_master_probe(i2c_bus, 0x3c, 50);
    return (result == ESP_OK || result == ESP_ERR_NOT_FOUND) && i2c_lines_idle();
}

static bool ota_health_window(const esp_partition_t *running)
{
    esp_ota_img_states_t image_state;
    if (!board_ready || !running || esp_ota_get_state_partition(running, &image_state) != ESP_OK ||
        (image_state != ESP_OTA_IMG_PENDING_VERIFY && image_state != ESP_OTA_IMG_VALID)) return false;
    if (esp_task_wdt_add(NULL) != ESP_OK) return false;
    struct pb_health health;
    pb_health_init(&health, now_ms());
    enum pb_health_state state;
    do {
        vTaskDelay(pdMS_TO_TICKS(PB_HEALTH_SAMPLE_MS));
        const bool checks = i2c_check() && esp_task_wdt_reset() == ESP_OK;
        state = pb_health_beat(&health, now_ms(), checks);
    } while (state == PB_HEALTH_PENDING);
    if (esp_task_wdt_delete(NULL) != ESP_OK || state != PB_HEALTH_PASSED) return false;
    if (image_state == ESP_OTA_IMG_PENDING_VERIFY && esp_ota_mark_app_valid_cancel_rollback() != ESP_OK) return false;
    bootloader_common_reset_rtc_retain_mem();
    ESP_LOGI(TAG, "OTA boot health window passed; startup streak cleared");
    return true;
}

static void status(void)
{
    printf("fitted_channels=%u radio_gateway=usb-local-v1 ble_ack=unavailable\n", (unsigned)CONFIG_PEBBLE_FITTED_CHANNELS);
    const esp_partition_t *running = esp_ota_get_running_partition();
    const esp_partition_t *boot = esp_ota_get_boot_partition();
    esp_ota_img_states_t state;
    printf("running=%s boot=%s reset=%u board_init=%s rtc_starts=%u\n", running ? running->label : "?",
           boot ? boot->label : "?", (unsigned)esp_reset_reason(), board_ready ? "ok" : "fault",
           (unsigned)bootloader_common_get_rtc_retain_mem_reboot_counter());
    if (boot && esp_ota_get_state_partition(boot, &state) == ESP_OK)
        printf("boot_ota_state=%u (0=new, 1=pending, 2=valid, 3=invalid, 4=aborted)\n", (unsigned)state);
}

static void command(const char *line)
{
    char reply[PB_GATEWAY_LINE_MAX];
    if (pebble_radio_gateway_command(line, reply, sizeof(reply))) {
        puts(reply);
    } else if (!strncmp(line, PB_GATEWAY_PREFIX, sizeof(PB_GATEWAY_PREFIX) - 1)) {
        puts("Invalid gateway frame.");
    } else if (!strcmp(line, "status")) {
        status();
    } else if (!strcmp(line, "ap")) {
        if (!factory || gpio_get_level(PB_USB_PRESENT_N)) {
            puts("Recovery AP requires factory mode and USB-C VBUS.");
            return;
        }
        const esp_err_t err = pebble_recovery_ap_start();
        if (err != ESP_OK) printf("AP error: %s\n", esp_err_to_name(err));
    } else if (!strcmp(line, "off") && factory) {
        pebble_recovery_ap_stop();
        puts("Recovery AP stop requested.");
    } else if (!strcmp(line, "reboot")) {
        pebble_recovery_ap_stop();
        esp_restart();
    } else if (!strcmp(line, "resume") && factory) {
        /* Deliberate local escape from the streak latch (or a pending trial
         * bypassed by PAIR). Do not confirm it; let normal IDF rollback run. */
        pebble_recovery_ap_stop();
        bootloader_common_reset_rtc_retain_mem();
        esp_restart();
    } else {
        puts(factory ? "Commands: status, ap, off, reboot, resume" : "Commands: status, reboot");
    }
    fflush(stdout);
}

static void run_console(void)
{
    usb_serial_jtag_driver_config_t cfg = { .tx_buffer_size = 1024, .rx_buffer_size = 256 };
    const esp_err_t err = usb_serial_jtag_driver_install(&cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "USB CDC driver: %s", esp_err_to_name(err));
        return;
    }
    usb_serial_jtag_vfs_use_driver();
    puts("Pebble recovery console; type status or help.");
    char line[PB_GATEWAY_LINE_MAX];
    size_t length = 0;
    bool rejected = false;
    uint32_t last_input_ms = now_ms();
    struct pb_button button;
    pb_button_init(&button, gpio_get_level(PB_PAIR_GPIO), (uint32_t)(esp_timer_get_time() / 1000));
    for (;;) {
        uint8_t data[32];
        const int got = usb_serial_jtag_read_bytes(data, sizeof(data), pdMS_TO_TICKS(10));
        /* A disconnected host must not leave a half-frame waiting for a
         * future writer's newline. Human recovery commands keep normal typing
         * behavior; only machine-prefixed input has the bounded byte window. */
        if (length && line[0] == '@' && (uint32_t)(now_ms() - last_input_ms) > 250u) {
            length = 0;
            rejected = false;
        }
        if (got > 0) last_input_ms = now_ms();
        for (int i = 0; i < got; ++i) {
            const uint8_t ch = data[i];
            if (ch == '\r' || ch == '\n') {
                if (rejected) puts("Invalid command.");
                else if (length) {
                    line[length] = '\0';
                    command(line);
                }
                length = 0;
                rejected = false;
            } else if (!rejected) {
                if (length < sizeof(line) - 1 && ch >= 0x20 && ch <= 0x7e) line[length++] = (char)ch;
                else rejected = true;
            }
        }
        const enum pb_button_event event = pb_button_sample(&button, gpio_get_level(PB_PAIR_GPIO),
                                              (uint32_t)(esp_timer_get_time() / 1000));
        if (event != PB_BUTTON_NONE)
            ESP_LOGI(TAG, "PAIR event: %s (diagnostic only)", event == PB_BUTTON_SINGLE ? "single" : "double");
        if (factory) {
            if (gpio_get_level(PB_USB_PRESENT_N)) pebble_recovery_ap_stop();
            else pebble_recovery_ap_poll();
        }
        vTaskDelay(1);   /* Do not starve the idle tasks (watchdog enabled). */
    }
}

void app_main(void)
{
    const esp_err_t gpio_status = safe_pins();
    const esp_err_t i2c_status = i2c_init();
    board_ready = gpio_status == ESP_OK && i2c_status == ESP_OK;
    if (!board_ready) ESP_LOGE(TAG, "Board setup GPIO=%s I2C=%s", esp_err_to_name(gpio_status), esp_err_to_name(i2c_status));
    const esp_partition_t *running = esp_ota_get_running_partition();
    factory = running && running->subtype == ESP_PARTITION_SUBTYPE_APP_FACTORY;
    if (!factory && !ota_health_window(running)) {
        ESP_LOGE(TAG, "OTA boot health failed; rebooting without confirmation");
        esp_restart();
    }
    pebble_radio_gateway_init(board_ready, !factory);
    run_console();
}
