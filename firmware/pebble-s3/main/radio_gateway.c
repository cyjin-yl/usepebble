#include "radio_gateway.h"
#include "pebble_gateway.h"
#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "sdkconfig.h"
#include <string.h>

/* The A0 PCB has neither CH RX nor per-rail PG. This adapter reports GPIO
 * intent and a locally qualified startup interval, never voltage or BLE state.
 * Unknown/USB-only profiles keep qualified_channels at zero. */
static struct pb_controller controller;
static struct pb_gateway gateway;
static uint8_t enabled;
static uint32_t enabled_ms[PB_CHANNELS];
static bool driver_ready;
#define RADIO_UART UART_NUM_1

static uint32_t milliseconds(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

static bool park(void *context)
{
    (void)context;
    bool okay = true;
    /* Reset restores GPIO mux and detaches the UART matrix output. Do every
     * pad even after a failure. On an I/O fault the core refuses another route
     * until reboot, so a partial internal FIFO can never reach another radio. */
    for (unsigned ch = 0; ch < PB_CHANNELS; ++ch) {
        const gpio_num_t pin = (gpio_num_t)(8u + ch);
        if (gpio_reset_pin(pin) != ESP_OK) okay = false;
        if (gpio_set_direction(pin, GPIO_MODE_INPUT) != ESP_OK) okay = false;
        if (gpio_set_pull_mode(pin, GPIO_FLOATING) != ESP_OK) okay = false;
    }
    return okay;
}

static bool enable(void *context, uint8_t channel)
{
    (void)context;
    const uint8_t bit = (uint8_t)(1u << (channel - 1u));
    if (!(enabled & bit)) {
        if (gpio_set_level((gpio_num_t)(channel + 3u), 1) != ESP_OK) return false;
        enabled_ms[channel - 1u] = milliseconds();
        enabled |= bit;
    }
    return true;
}

static bool drain(void *context)
{
    (void)context;
    return driver_ready && uart_wait_tx_done(RADIO_UART, pdMS_TO_TICKS(50)) == ESP_OK;
}

static bool disable(void *context, uint8_t channel)
{
    (void)context;
    if (gpio_set_level((gpio_num_t)(channel + 3u), 0) != ESP_OK) return false;
    enabled &= (uint8_t)~(1u << (channel - 1u));
    return true;
}

static bool ready(void *context, uint8_t channel)
{
    (void)context;
    return driver_ready && channel >= 1 && channel <= CONFIG_PEBBLE_QUALIFIED_CHANNELS &&
           CONFIG_PEBBLE_RADIO_STARTUP_GUARD_MS > 0 &&
           (enabled & (1u << (channel - 1u))) &&
           (uint32_t)(milliseconds() - enabled_ms[channel - 1u]) >= CONFIG_PEBBLE_RADIO_STARTUP_GUARD_MS;
}

static bool route(void *context, uint8_t channel)
{
    return ready(context, channel) && drain(context) &&
           uart_set_pin(RADIO_UART, (int)channel + 7, UART_PIN_NO_CHANGE,
                        UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE) == ESP_OK;
}

static bool write_and_drain(void *context, const uint8_t *frame, size_t length)
{
    /* No TX ring: uart_tx_chars copies only what fits in the 128-byte FIFO
     * without an unbounded blocking write. HID frames have at most 16 bytes. */
    return driver_ready && uart_tx_chars(RADIO_UART, (const char *)frame, (uint32_t)length) == (int)length && drain(context);
}

static const struct pb_hal hal = {
    .park_tx = park, .enable_power = enable, .drain_tx = drain,
    .disable_power = disable, .channel_ready = ready, .route_tx = route,
    .write_and_drain = write_and_drain,
};

void pebble_radio_gateway_init(bool board_ready, bool normal_application)
{
    const uart_config_t uart = {
        .baud_rate = 115200, .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE, .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT,
    };
    /* Factory recovery keeps its existing no-radio behavior, including no
     * enabling by a stale host request after rollback. Status still replies. */
    const bool qualified = board_ready && normal_application && CONFIG_PEBBLE_QUALIFIED_CHANNELS > 0 &&
                           CONFIG_PEBBLE_QUALIFIED_CHANNELS <= CONFIG_PEBBLE_FITTED_CHANNELS &&
                           CONFIG_PEBBLE_RADIO_STARTUP_GUARD_MS > 0;
    enabled = 0;
    driver_ready = qualified && uart_param_config(RADIO_UART, &uart) == ESP_OK &&
                   uart_driver_install(RADIO_UART, 256, 0, 0, NULL, 0) == ESP_OK;
    const enum pb_result initialized = pb_init_sku(&controller, &hal, NULL,
        CONFIG_PEBBLE_FITTED_CHANNELS, CONFIG_PEBBLE_FITTED_CHANNELS);
    if (!board_ready || (qualified && !driver_ready)) controller.faulted = true;
    pb_gateway_init(&gateway, &controller, initialized == PB_LOCAL_OK && driver_ready ? CONFIG_PEBBLE_QUALIFIED_CHANNELS : 0);
}

bool pebble_radio_gateway_command(const char *line, char *response, size_t capacity)
{
    return pb_gateway_line(&gateway, line, response, capacity) != 0;
}
