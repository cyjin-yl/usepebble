#ifndef AIRKVM_PEBBLE_OTA_H
#define AIRKVM_PEBBLE_OTA_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PB_SHA256_BYTES 32u
#define PB_OTA_PREFIX_BYTES 36u  /* 24-byte image header + 8-byte segment header + app magic */
#define PB_OTA_MIN_BYTES 304u   /* Includes the complete 256-byte app descriptor and checksum block. */

enum pb_ota_result {
    PB_OTA_OK, PB_OTA_STATE, PB_OTA_SIZE, PB_OTA_HEADER, PB_OTA_DIGEST, PB_OTA_STORAGE
};

enum pb_ota_state {
    PB_OTA_EMPTY, PB_OTA_RECEIVING, PB_OTA_FAILED, PB_OTA_STAGED, PB_OTA_SELECT_UNCERTAIN
};

/* Single serialized writer. Never supply the running or factory partition.
 * begin failure must leave no open handle; finish consumes the handle even on
 * failure. finish must validate the actual flashed application and its size;
 * select alone may change boot metadata. An interrupted upload is not resumable. */
struct pb_ota_storage {
    bool (*begin)(void *ctx, size_t size);
    bool (*write)(void *ctx, const uint8_t *data, size_t size);
    bool (*finish)(void *ctx, size_t size, const uint8_t digest[PB_SHA256_BYTES]);
    bool (*select)(void *ctx);
    void (*abort)(void *ctx);
};

struct pb_sha256 {
    uint32_t h[8];
    uint64_t count;
    uint8_t block[64];
};

struct pb_ota {
    const struct pb_ota_storage *storage;
    void *ctx;
    struct pb_sha256 sha;
    size_t size, received;
    uint8_t prefix[PB_OTA_PREFIX_BYTES], expected[PB_SHA256_BYTES];
    enum pb_ota_state state;
    bool handle_open;
};

void pb_sha256_init(struct pb_sha256 *hash);
void pb_sha256_update(struct pb_sha256 *hash, const uint8_t *data, size_t size);
void pb_sha256_final(struct pb_sha256 *hash, uint8_t out[PB_SHA256_BYTES]);
/* Exact 64-character hex digest; no implicit whitespace/terminator handling. */
bool pb_sha256_parse(const char *text, size_t size, uint8_t out[PB_SHA256_BYTES]);

/* Zero initialize the object once. Failed sessions can start again; staged
 * sessions cannot. If finish returns PB_OTA_STORAGE after trying select, boot
 * metadata may require reinspection: the persistence outcome can be ambiguous. */
enum pb_ota_result pb_ota_start(struct pb_ota *ota, const struct pb_ota_storage *storage,
                                void *ctx, size_t size, size_t capacity,
                                const uint8_t digest[PB_SHA256_BYTES]);
enum pb_ota_result pb_ota_feed(struct pb_ota *ota, const uint8_t *data, size_t size);
enum pb_ota_result pb_ota_finish(struct pb_ota *ota);
void pb_ota_cancel(struct pb_ota *ota);

#endif
