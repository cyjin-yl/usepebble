#include "recovery_http.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "bootloader_common.h"
#include "bootloader_random.h"
#include "esp_event.h"
#include "esp_http_server.h"
#include "esp_image_format.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_ota_ops.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "pebble_ota.h"

#define AP_WINDOW_US (10LL * 60 * 1000 * 1000)
#define UPLOAD_WINDOW_US (120LL * 1000 * 1000)
static const char *TAG = "pebble-recovery";
static httpd_handle_t server;
static esp_netif_t *ap_netif;
static bool netif_inited, event_loop_inited, wifi_inited, wifi_started;
static int64_t expires_at;
static char ssid[24], pass[33], token[33];
static struct pb_ota ota; /* Accessed only by the single HTTP server task. */

struct flash_target {
    const esp_partition_t *part;
    esp_ota_handle_t handle;
};

static bool begin_flash(void *ctx, size_t size)
{
    struct flash_target *f = ctx;
    (void)size;
    return esp_ota_begin(f->part, OTA_WITH_SEQUENTIAL_WRITES, &f->handle) == ESP_OK;
}

static bool write_flash(void *ctx, const uint8_t *data, size_t size)
{
    struct flash_target *f = ctx;
    return esp_ota_write(f->handle, data, size) == ESP_OK;
}

static bool finish_flash(void *ctx, size_t size, const uint8_t expected[PB_SHA256_BYTES])
{
    const struct flash_target *f = ctx;
    if (esp_ota_end(f->handle) != ESP_OK) return false;
    /* Require exactly one ESP-IDF app image and hash the flash readback, not
     * just the transport, including for older images without an appended hash. */
    const esp_partition_pos_t pos = { .offset = f->part->address, .size = f->part->size };
    esp_image_metadata_t metadata = { 0 };
    if (esp_image_verify(ESP_IMAGE_VERIFY, &pos, &metadata) != ESP_OK || metadata.image_len != size)
        return false;
    struct pb_sha256 hash;
    uint8_t bytes[1024], digest[PB_SHA256_BYTES];
    pb_sha256_init(&hash);
    for (size_t i = 0; i < size; ) {
        const size_t n = size - i < sizeof(bytes) ? size - i : sizeof(bytes);
        if (esp_partition_read(f->part, i, bytes, n) != ESP_OK) return false;
        pb_sha256_update(&hash, bytes, n);
        i += n;
    }
    pb_sha256_final(&hash, digest);
    return !memcmp(digest, expected, sizeof(digest));
}

static bool select_flash(void *ctx)
{
    const struct flash_target *f = ctx;
    return esp_ota_set_boot_partition(f->part) == ESP_OK;
}

static void abort_flash(void *ctx)
{
    const struct flash_target *f = ctx;
    (void)esp_ota_abort(f->handle);
}

static const struct pb_ota_storage storage = {
    .begin = begin_flash, .write = write_flash, .finish = finish_flash,
    .select = select_flash, .abort = abort_flash,
};

static const esp_partition_t *inactive_slot(void)
{
    const esp_partition_t *running = esp_ota_get_running_partition();
    const esp_partition_t *boot = esp_ota_get_boot_partition();
    if (!running || running->subtype != ESP_PARTITION_SUBTYPE_APP_FACTORY || !boot) return NULL;

    esp_partition_subtype_t slot = ESP_PARTITION_SUBTYPE_APP_OTA_0;
    if (boot->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0 ||
        boot->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_1) {
        esp_ota_img_states_t state;
        if (esp_ota_get_state_partition(boot, &state) != ESP_OK || state != ESP_OTA_IMG_VALID)
            return NULL;  /* Resolve a previous trial before overwriting its fallback. */
        if (boot->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0)
            slot = ESP_PARTITION_SUBTYPE_APP_OTA_1;
    } else if (boot->subtype != ESP_PARTITION_SUBTYPE_APP_FACTORY) {
        return NULL;
    }
    const esp_partition_t *target = esp_partition_find_first(ESP_PARTITION_TYPE_APP, slot, NULL);
    return target && !esp_partition_check_identity(target, running) &&
           !esp_partition_check_identity(target, boot) ? target : NULL;
}

static esp_err_t reject(httpd_req_t *req, const char *status, const char *text)
{
    httpd_resp_set_status(req, status);
    httpd_resp_set_type(req, "text/plain; charset=utf-8");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    httpd_resp_set_hdr(req, "Connection", "close");
    (void)httpd_resp_sendstr(req, text);
    return ESP_FAIL;  /* Close instead of draining an invalid/abandoned upload. */
}

static esp_err_t upload(httpd_req_t *req)
{
    char given_token[sizeof(token)], hex[65], type[25];
    uint8_t digest[PB_SHA256_BYTES];
    const int64_t start = esp_timer_get_time();
    if (start >= expires_at) return reject(req, "403 Forbidden", "Recovery AP expired.\n");
    if (httpd_req_get_hdr_value_str(req, "X-Pebble-Token", given_token, sizeof(given_token)) != ESP_OK ||
        strlen(given_token) != sizeof(token) - 1)
        return reject(req, "403 Forbidden", "Local recovery token required.\n");
    unsigned diff = 0;
    for (size_t i = 0; i < sizeof(token) - 1; ++i) diff |= given_token[i] ^ token[i];
    if (diff) return reject(req, "403 Forbidden", "Bad local recovery token.\n");
    if (httpd_req_get_hdr_value_str(req, "Content-Type", type, sizeof(type)) != ESP_OK ||
        strcmp(type, "application/octet-stream") || httpd_req_get_hdr_value_len(req, "Transfer-Encoding") ||
        httpd_req_get_hdr_value_str(req, "X-Pebble-SHA256", hex, sizeof(hex)) != ESP_OK ||
        !pb_sha256_parse(hex, strlen(hex), digest))
        return reject(req, "400 Bad Request", "Send raw app bytes with a 64-digit SHA-256 header.\n");
    if (ota.state != PB_OTA_EMPTY && ota.state != PB_OTA_FAILED)
        return reject(req, "409 Conflict", "Selection already attempted; check USB status and reboot.\n");
    struct flash_target f = { .part = inactive_slot() };
    if (!f.part) return reject(req, "409 Conflict", "No safe inactive slot; resolve prior trial and re-enter recovery.\n");
    if (pb_ota_start(&ota, &storage, &f, req->content_len, f.part->size, digest) != PB_OTA_OK)
        return reject(req, "413 Content Too Large", "App length outside inactive slot limits.\n");

    uint8_t data[2048];
    size_t left = req->content_len;
    while (left) {
        if (esp_timer_get_time() >= expires_at || esp_timer_get_time() - start >= UPLOAD_WINDOW_US) {
            pb_ota_cancel(&ota);
            return reject(req, "408 Request Timeout", "Upload window expired; nothing selected.\n");
        }
        const int got = httpd_req_recv(req, (char *)data, left < sizeof(data) ? left : sizeof(data));
        if (got <= 0) {
            pb_ota_cancel(&ota);
            return reject(req, "408 Request Timeout", "Upload incomplete; nothing selected.\n");
        }
        const enum pb_ota_result result = pb_ota_feed(&ota, data, (size_t)got);
        if (result != PB_OTA_OK) {
            return result == PB_OTA_HEADER
                ? reject(req, "422 Unprocessable Content", "Not an ESP32-S3 app image.\n")
                : reject(req, "500 Internal Server Error", "Upload write failed; nothing selected.\n");
        }
        left -= (size_t)got;
    }
    if (esp_timer_get_time() >= expires_at || esp_timer_get_time() - start >= UPLOAD_WINDOW_US) {
        pb_ota_cancel(&ota);
        return reject(req, "408 Request Timeout", "Upload window expired; nothing selected.\n");
    }
    const enum pb_ota_result result = pb_ota_finish(&ota);
    if (result == PB_OTA_DIGEST)
        return reject(req, "422 Unprocessable Content", "SHA-256 mismatch; nothing selected.\n");
    if (result != PB_OTA_OK)
        return ota.state == PB_OTA_SELECT_UNCERTAIN
            ? reject(req, "500 Internal Server Error", "Boot selection result uncertain; inspect USB status.\n")
            : reject(req, "422 Unprocessable Content", "Flash image verification failed; nothing selected.\n");
    bootloader_common_reset_rtc_retain_mem();  /* This handler runs on CPU0. */
    ESP_LOGI(TAG, "Verified and selected %s for one trial boot", f.part->label);
    httpd_resp_set_type(req, "text/plain; charset=utf-8");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    return httpd_resp_sendstr(req, "Image staged for a trial. Release PAIR and enter reboot on USB.\n");
}

static const char web_page[] =
    "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
    "<title>Pebble recovery</title><h1>Pebble recovery</h1>"
    "<p>Select an ESP32-S3 app .bin, not a merged flash image. Verify its SHA-256 from a trusted source.</p>"
    "<form id=form><p><label>App <input id=bin type=file required></label></p>"
    "<p><label>SHA-256 <input id=sha pattern='[0-9a-fA-F]{64}' required></label></p>"
    "<p><label>USB session token <input id=token type=password required></label></p>"
    "<button>Stage for trial boot</button></form><pre id=out></pre>"
    "<script>const el=id=>document.getElementById(id);el('form').onsubmit=async e=>{"
    "e.preventDefault();const b=el('form').querySelector('button');b.disabled=true;"
    "el('out').textContent='Uploading…';try{const r=await fetch('/ota',{method:'POST',headers:"
    "{'Content-Type':'application/octet-stream','X-Pebble-SHA256':el('sha').value,"
    "'X-Pebble-Token':el('token').value},body:el('bin').files[0]});el('out').textContent=await r.text();"
    "}catch(e){el('out').textContent='Connection lost; check USB status before retrying.';}"
    "finally{b.disabled=false;}};</script></html>";

static esp_err_t landing(httpd_req_t *req)
{
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    httpd_resp_set_hdr(req, "X-Content-Type-Options", "nosniff");
    httpd_resp_set_hdr(req, "X-Frame-Options", "DENY");
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    return httpd_resp_send(req, web_page, sizeof(web_page) - 1);
}

static void hex_encode(char *out, const uint8_t *bytes, size_t n)
{
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < n; ++i) {
        out[2*i] = digits[bytes[i] >> 4];
        out[2*i+1] = digits[bytes[i] & 15];
    }
    out[2*n] = '\0';
}

static esp_err_t prepare_wifi(void)
{
    esp_err_t err;
    if (!netif_inited) {
        if ((err = esp_netif_init()) != ESP_OK) return err;
        netif_inited = true;
    }
    if (!event_loop_inited) {
        if ((err = esp_event_loop_create_default()) != ESP_OK) return err;
        event_loop_inited = true;
    }
    if (!ap_netif) {
        ap_netif = esp_netif_create_default_wifi_ap();
        if (!ap_netif) return ESP_ERR_NO_MEM;
    }
    if (!wifi_inited) {
        wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
        cfg.nvs_enable = 0;
        if ((err = esp_wifi_init(&cfg)) != ESP_OK) return err;
        wifi_inited = true;
    }
    return esp_wifi_set_storage(WIFI_STORAGE_RAM);
}

void pebble_recovery_ap_stop(void)
{
    if (server) {
        if (httpd_stop(server) != ESP_OK) return;
        server = NULL;
    }
    if (wifi_started && esp_wifi_stop() == ESP_OK) wifi_started = false;
    memset(pass, 0, sizeof(pass));
    memset(token, 0, sizeof(token));
}

esp_err_t pebble_recovery_ap_start(void)
{
    const esp_partition_t *running = esp_ota_get_running_partition();
    if (!running || running->subtype != ESP_PARTITION_SUBTYPE_APP_FACTORY) return ESP_ERR_INVALID_STATE;
    if (!server) {
        esp_err_t err = prepare_wifi();
        if (err != ESP_OK) return err;
        if (wifi_started) return ESP_ERR_INVALID_STATE; /* Previous shutdown didn't finish. */

        /* Hardware entropy before Wi-Fi start. No ADC/digital sampler users in this app. */
        uint8_t random[34];
        bootloader_random_enable();
        esp_fill_random(random, sizeof(random));
        bootloader_random_disable();
        hex_encode(pass, random, 16);
        hex_encode(token, random + 16, 16);
        snprintf(ssid, sizeof(ssid), "Pebble-Recovery-%02x%02x", random[32], random[33]);
        wifi_config_t cfg = {
            .ap = { .authmode = WIFI_AUTH_WPA2_PSK, .channel = 1, .max_connection = 1 },
        };
        memcpy(cfg.ap.ssid, ssid, strlen(ssid));
        memcpy(cfg.ap.password, pass, sizeof(pass));
        if ((err = esp_wifi_set_mode(WIFI_MODE_AP)) != ESP_OK ||
            (err = esp_wifi_set_config(WIFI_IF_AP, &cfg)) != ESP_OK ||
            (err = esp_wifi_start()) != ESP_OK) goto fail;
        wifi_started = true;
        httpd_config_t http = HTTPD_DEFAULT_CONFIG();
        http.stack_size = 10240;
        http.core_id = 0;  /* Shared bootloader RTC API requires PRO_CPU. */
        http.max_open_sockets = 3;
        http.recv_wait_timeout = 4;
        http.send_wait_timeout = 4;
        expires_at = esp_timer_get_time() + AP_WINDOW_US;
        if ((err = httpd_start(&server, &http)) != ESP_OK) goto fail;
        const httpd_uri_t root = { .uri = "/", .method = HTTP_GET, .handler = landing };
        const httpd_uri_t ota_uri = { .uri = "/ota", .method = HTTP_POST, .handler = upload };
        if ((err = httpd_register_uri_handler(server, &root)) != ESP_OK ||
            (err = httpd_register_uri_handler(server, &ota_uri)) != ESP_OK) goto fail;
        goto ready;
    fail:
        pebble_recovery_ap_stop();
        return err;
    }
ready:
    /* Only the soliciting local USB console sees these values. */
    printf("SSID: %s\nWPA2 password: %s\nX-Pebble-Token: %s\nOpen http://192.168.4.1/\n", ssid, pass, token);
    return ESP_OK;
}

void pebble_recovery_ap_poll(void)
{
    if (server && esp_timer_get_time() >= expires_at) pebble_recovery_ap_stop();
}
