#ifndef PEBBLE_BOOTLOADER_H
#define PEBBLE_BOOTLOADER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PH_BL_VERSION 1u
#define PH_BL_OP_BEGIN 1u
#define PH_BL_OP_DATA 2u
#define PH_BL_OP_FINISH 3u
#define PH_BL_CHUNK_SIZE 128u
#define PH_BL_HEADER_SIZE 12u
#define PH_BL_MAX_RAW (PH_BL_HEADER_SIZE + 4u + PH_BL_CHUNK_SIZE + 4u)
#define PH_BL_MAX_ENCODED (PH_BL_MAX_RAW + 1u)
#define PH_BL_FRAME_TIMEOUT_MS 50u
#define PH_BL_TRANSFER_TIMEOUT_MS 5000u

/* Physical byte addresses in a single uniform-geometry writable aperture.
 * Both regions are erase-aligned, nonoverlapping and contained in the aperture.
 * The metadata region is exactly one erase block. Regions outside these two
 * are never written by the core. The board must protect/validate their mapping. */
struct ph_bl_layout {
    uint32_t flash_base;
    uint32_t flash_size;
    uint32_t erase_size;
    uint32_t program_size;
    uint32_t app_base;
    uint32_t app_size;
    uint32_t metadata_base;
};

/* Synchronous operations. Erase exactly one block; program exactly one aligned
 * fresh unit (1->0 only); read arbitrary byte ranges. An interrupted operation
 * may tear within its requested unit/block (erase only 0->1, program only
 * 1->0), never affect another one, and no caller code continues at power loss.
 * On false, the operation is quiescent
 * but may have partially or completely modified its target. Driver owns any
 * RAM execution, alignment, clock, interrupt and cache handling. */
struct ph_bl_flash {
    bool (*read)(void *context, uint32_t addr, uint8_t *dst, size_t len);
    bool (*erase)(void *context, uint32_t addr);
    bool (*program)(void *context, uint32_t addr, const uint8_t *src);
};

struct ph_bl_manifest {
    uint32_t image_id;
    uint32_t image_size;
    uint32_t image_crc32;
};

enum ph_bl_state { PH_BL_RECOVERY, PH_BL_RECEIVING, PH_BL_READY };

/* Bare-metal allocation: treat fields as private. Calls must be serialized. */
struct ph_bl {
    struct ph_bl_layout layout;
    const struct ph_bl_flash *flash;
    void *context;
    struct ph_bl_manifest manifest;
    enum ph_bl_state state;
    uint32_t next;
    uint32_t frame_ms;
    uint32_t transfer_ms;
    size_t used;
    bool synchronized;
    uint8_t encoded[PH_BL_MAX_ENCODED];
};

/* Returns false only for invalid configuration (no flash accesses then).
 * Otherwise cold-scans metadata and CRCs the image before reporting READY.
 * No entry into update mode, jump, TX, or reset is ever performed by this core. */
bool ph_bl_init(struct ph_bl *bl, const struct ph_bl_layout *layout,
                const struct ph_bl_flash *flash, void *context);
enum ph_bl_state ph_bl_status(const struct ph_bl *bl);
/* On READY only, writes non-null outputs; board still validates jump contract. */
bool ph_bl_candidate(const struct ph_bl *bl, uint32_t *base,
                     struct ph_bl_manifest *manifest);
/* Board calls receive only when an authorized update is allowed. */
void ph_bl_receive(struct ph_bl *bl, const uint8_t *data, size_t len);
void ph_bl_tick(struct ph_bl *bl, uint32_t elapsed_ms);
/* Hardware UART overrun/framing error: drop parser state, not staged data. */
void ph_bl_uart_reset(struct ph_bl *bl);
uint32_t ph_bl_crc32(const uint8_t *data, size_t len);

#endif
