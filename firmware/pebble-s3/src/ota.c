#include "pebble_ota.h"

#include <string.h>

static uint32_t read_le32(const uint8_t *b)
{
    return (uint32_t)b[0] | (uint32_t)b[1] << 8 | (uint32_t)b[2] << 16 | (uint32_t)b[3] << 24;
}

static bool valid_prefix(const struct pb_ota *o)
{
    const uint8_t *p = o->prefix;
    const uint32_t first_segment = read_le32(p + 28);
    /* ESP-IDF app file, not a bootloader, partition table, or merged image.
     * ESP32-S3 chip id = 9, segment count 1..16, hash flag 0/1. */
    return p[0] == 0xe9 && p[1] >= 1 && p[1] <= 16 && p[12] == 9 && !p[13] &&
           p[23] <= 1 && read_le32(p + 32) == UINT32_C(0xabcd5432) &&
           first_segment >= 256u && first_segment <= o->size - 33u;
}

static enum pb_ota_result fail(struct pb_ota *o, enum pb_ota_result reason)
{
    if (o->handle_open) {
        o->storage->abort(o->ctx);
        o->handle_open = false;
    }
    o->state = PB_OTA_FAILED;
    return reason;
}

enum pb_ota_result pb_ota_start(struct pb_ota *o, const struct pb_ota_storage *s,
                                void *ctx, size_t size, size_t capacity,
                                const uint8_t digest[PB_SHA256_BYTES])
{
    if (o->state != PB_OTA_EMPTY && o->state != PB_OTA_FAILED) return PB_OTA_STATE;
    if (!s || !s->begin || !s->write || !s->finish || !s->select || !s->abort || !digest)
        return PB_OTA_STATE;
    if (size < PB_OTA_MIN_BYTES || size > capacity) return PB_OTA_SIZE;
    *o = (struct pb_ota){ .storage = s, .ctx = ctx, .size = size, .state = PB_OTA_RECEIVING };
    memcpy(o->expected, digest, sizeof(o->expected));
    pb_sha256_init(&o->sha);
    return PB_OTA_OK;  /* Do not erase anything until a valid prefix arrives. */
}

enum pb_ota_result pb_ota_feed(struct pb_ota *o, const uint8_t *data, size_t size)
{
    if (o->state != PB_OTA_RECEIVING) return PB_OTA_STATE;
    if (size > o->size - o->received) return fail(o, PB_OTA_SIZE);
    if (!size) return PB_OTA_OK;
    if (!data) return fail(o, PB_OTA_STATE);
    pb_sha256_update(&o->sha, data, size);
    if (o->received < sizeof(o->prefix)) {
        size_t n = sizeof(o->prefix) - o->received;
        if (n > size) n = size;
        memcpy(o->prefix + o->received, data, n);
        data += n;
        size -= n;
        o->received += n;
        if (o->received < sizeof(o->prefix)) return PB_OTA_OK;
        if (!valid_prefix(o)) return fail(o, PB_OTA_HEADER);
        if (!o->storage->begin(o->ctx, o->size)) return fail(o, PB_OTA_STORAGE);
        o->handle_open = true;
        if (!o->storage->write(o->ctx, o->prefix, sizeof(o->prefix))) return fail(o, PB_OTA_STORAGE);
    }
    if (size && !o->storage->write(o->ctx, data, size)) return fail(o, PB_OTA_STORAGE);
    o->received += size;
    return PB_OTA_OK;
}

enum pb_ota_result pb_ota_finish(struct pb_ota *o)
{
    if (o->state != PB_OTA_RECEIVING) return PB_OTA_STATE;
    if (o->received != o->size) return fail(o, PB_OTA_SIZE);
    uint8_t digest[PB_SHA256_BYTES], differ = 0;
    pb_sha256_final(&o->sha, digest);
    for (size_t i = 0; i < sizeof(digest); ++i) differ |= digest[i] ^ o->expected[i];
    if (differ) return fail(o, PB_OTA_DIGEST);
    o->handle_open = false;  /* finish consumes the platform handle. */
    if (!o->storage->finish(o->ctx, o->size, o->expected)) return fail(o, PB_OTA_STORAGE);
    if (!o->storage->select(o->ctx)) {
        /* Do not allow retries without a reboot if a metadata write was attempted. */
        o->state = PB_OTA_SELECT_UNCERTAIN;
        return PB_OTA_STORAGE;
    }
    o->state = PB_OTA_STAGED;
    return PB_OTA_OK;
}

void pb_ota_cancel(struct pb_ota *o)
{
    if (o->state == PB_OTA_RECEIVING) (void)fail(o, PB_OTA_STATE);
}
