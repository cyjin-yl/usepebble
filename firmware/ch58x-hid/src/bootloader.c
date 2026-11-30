#include "bootloader.h"

#define RECORD_LEN 20u
#define RECORD_ENCODED_LEN (2u * RECORD_LEN)

static uint32_t crc_update(uint32_t crc, const uint8_t *data, size_t len)
{
    while (len--) {
        crc ^= *data++;
        for (unsigned i = 0; i < 8u; ++i) {
            crc = (crc >> 1) ^ ((crc & 1u) ? UINT32_C(0xedb88320) : 0u);
        }
    }
    return crc;
}

uint32_t ph_bl_crc32(const uint8_t *data, size_t len)
{
    return ~crc_update(UINT32_MAX, data, len);
}

static uint32_t load32(const uint8_t *d)
{
    return (uint32_t)d[0] | ((uint32_t)d[1] << 8) |
           ((uint32_t)d[2] << 16) | ((uint32_t)d[3] << 24);
}

static void store32(uint8_t *d, uint32_t word)
{
    for (unsigned i = 0; i < 4u; ++i) {
        d[i] = (uint8_t)(word >> (8u * i));
    }
}

static bool equals(const uint8_t *a, const uint8_t *b, size_t len)
{
    for (size_t i = 0; i < len; ++i) {
        if (a[i] != b[i]) {
            return false;
        }
    }
    return true;
}

static bool all(const uint8_t *a, size_t len, uint8_t value)
{
    for (size_t i = 0; i < len; ++i) {
        if (a[i] != value) {
            return false;
        }
    }
    return true;
}

static uint32_t record_span(uint32_t unit)
{
    return ((RECORD_ENCODED_LEN + unit - 1u) / unit) * unit;
}

static bool contained(const struct ph_bl_layout *l, uint32_t base, uint32_t len)
{
    return len <= l->flash_size && base >= l->flash_base &&
           base - l->flash_base <= l->flash_size - len;
}

static bool layout_ok(const struct ph_bl_layout *l)
{
    if (!l || !l->erase_size || !l->program_size || !l->flash_size || !l->app_size ||
        l->flash_base > UINT32_MAX - (l->flash_size - 1u) ||
        l->program_size > PH_BL_CHUNK_SIZE || PH_BL_CHUNK_SIZE % l->program_size ||
        l->erase_size % l->program_size ||
        l->erase_size < record_span(l->program_size) + l->program_size ||
        l->flash_base % l->erase_size || l->flash_size % l->erase_size ||
        l->app_base % l->erase_size || l->app_size % l->erase_size ||
        l->metadata_base % l->erase_size ||
        !contained(l, l->app_base, l->app_size) ||
        !contained(l, l->metadata_base, l->erase_size)) {
        return false;
    }
    return l->metadata_base >= l->app_base ?
           l->metadata_base - l->app_base >= l->app_size :
           l->app_base - l->metadata_base >= l->erase_size;
}

static bool manifest_ok(const struct ph_bl *bl, const struct ph_bl_manifest *m)
{
    return m->image_id && m->image_size && m->image_size <= bl->layout.app_size;
}

static bool image_ok(const struct ph_bl *bl, const struct ph_bl_manifest *m)
{
    uint8_t buf[PH_BL_CHUNK_SIZE];
    uint32_t crc = UINT32_MAX;
    for (uint32_t offset = 0; offset < m->image_size;) {
        const uint32_t left = m->image_size - offset;
        const size_t n = left < sizeof buf ? (size_t)left : sizeof buf;
        if (!bl->flash->read(bl->context, bl->layout.app_base + offset, buf, n)) {
            return false;
        }
        crc = crc_update(crc, buf, n);
        offset += (uint32_t)n;
    }
    return ~crc == m->image_crc32;
}

static bool read_manifest(const struct ph_bl *bl, struct ph_bl_manifest *m)
{
    uint8_t record[RECORD_ENCODED_LEN];
    uint8_t mark[PH_BL_CHUNK_SIZE];
    const uint32_t base = bl->layout.metadata_base;
    const uint32_t unit = bl->layout.program_size;
    if (!bl->flash->read(bl->context, base + record_span(unit), mark, unit) ||
        !all(mark, unit, 0u) ||
        !bl->flash->read(bl->context, base, record, sizeof record) ||
        !equals(record, (const uint8_t *)"AKB1", 4u)) {
        return false;
    }
    for (size_t i = 0; i < RECORD_LEN; ++i) {
        if ((record[i] ^ record[i + RECORD_LEN]) != 0xffu) {
            return false;
        }
    }
    if (ph_bl_crc32(record, 16u) != load32(record + 16u)) {
        return false;
    }
    m->image_id = load32(record + 4u);
    m->image_size = load32(record + 8u);
    m->image_crc32 = load32(record + 12u);
    return manifest_ok(bl, m);
}

bool ph_bl_init(struct ph_bl *bl, const struct ph_bl_layout *layout,
                const struct ph_bl_flash *flash, void *context)
{
    bl->state = PH_BL_RECOVERY;
    bl->flash = NULL;
    bl->context = context;
    bl->next = 0u;
    bl->transfer_ms = 0u;
    ph_bl_uart_reset(bl);
    if (!flash || !flash->erase || !flash->program || !flash->read || !layout_ok(layout)) {
        return false;
    }
    bl->layout.flash_base = layout->flash_base;
    bl->layout.flash_size = layout->flash_size;
    bl->layout.erase_size = layout->erase_size;
    bl->layout.program_size = layout->program_size;
    bl->layout.app_base = layout->app_base;
    bl->layout.app_size = layout->app_size;
    bl->layout.metadata_base = layout->metadata_base;
    bl->flash = flash;
    if (read_manifest(bl, &bl->manifest) && image_ok(bl, &bl->manifest)) {
        bl->state = PH_BL_READY;
    }
    return true;
}

enum ph_bl_state ph_bl_status(const struct ph_bl *bl)
{
    return bl->state;
}

bool ph_bl_candidate(const struct ph_bl *bl, uint32_t *base, struct ph_bl_manifest *m)
{
    if (bl->state != PH_BL_READY) {
        return false;
    }
    if (base) {
        *base = bl->layout.app_base;
    }
    if (m) {
        *m = bl->manifest;
    }
    return true;
}

static bool erase_checked(const struct ph_bl *bl, uint32_t base)
{
    uint8_t buf[PH_BL_CHUNK_SIZE];
    if (!bl->flash->erase(bl->context, base)) {
        return false;
    }
    for (uint32_t offset = 0; offset < bl->layout.erase_size;) {
        const uint32_t left = bl->layout.erase_size - offset;
        const size_t n = left < sizeof buf ? (size_t)left : sizeof buf;
        if (!bl->flash->read(bl->context, base + offset, buf, n) || !all(buf, n, 0xffu)) {
            return false;
        }
        offset += (uint32_t)n;
    }
    return true;
}

static bool program_checked(const struct ph_bl *bl, uint32_t addr, const uint8_t *data)
{
    uint8_t readback[PH_BL_CHUNK_SIZE];
    const size_t n = bl->layout.program_size;
    return bl->flash->program(bl->context, addr, data) &&
           bl->flash->read(bl->context, addr, readback, n) && equals(data, readback, n);
}

static bool commit(const struct ph_bl *bl)
{
    uint8_t record[RECORD_ENCODED_LEN];
    uint8_t buf[PH_BL_CHUNK_SIZE];
    const uint32_t base = bl->layout.metadata_base;
    const uint32_t unit = bl->layout.program_size;
    const uint32_t span = record_span(unit);
    record[0] = 'A'; record[1] = 'K'; record[2] = 'B'; record[3] = '1';
    store32(record + 4u, bl->manifest.image_id);
    store32(record + 8u, bl->manifest.image_size);
    store32(record + 12u, bl->manifest.image_crc32);
    store32(record + 16u, ph_bl_crc32(record, 16u));
    for (size_t i = 0; i < RECORD_LEN; ++i) {
        record[i + RECORD_LEN] = (uint8_t)~record[i];
    }
    for (uint32_t offset = 0; offset < span; offset += unit) {
        for (uint32_t i = 0; i < unit; ++i) {
            buf[i] = offset + i < sizeof record ? record[offset + i] : 0xffu;
        }
        if (!program_checked(bl, base + offset, buf)) {
            return false;
        }
    }
    for (uint32_t i = 0; i < unit; ++i) {
        buf[i] = 0u;
    }
    return program_checked(bl, base + span, buf);
}

static void abandon(struct ph_bl *bl)
{
    bl->state = PH_BL_RECOVERY;
    bl->next = 0u;
    bl->transfer_ms = 0u;
}

static void begin(struct ph_bl *bl, const struct ph_bl_manifest *m)
{
    if (!manifest_ok(bl, m)) {
        return;
    }
    if (bl->state != PH_BL_RECOVERY && m->image_id == bl->manifest.image_id &&
        m->image_size == bl->manifest.image_size && m->image_crc32 == bl->manifest.image_crc32) {
        if (bl->state == PH_BL_RECEIVING) {
            bl->transfer_ms = PH_BL_TRANSFER_TIMEOUT_MS;
        }
        return;
    }
    if (bl->state == PH_BL_RECEIVING) {
        return;
    }
    /* No application erase is allowed until the last boot candidate is gone. */
    abandon(bl);
    if (erase_checked(bl, bl->layout.metadata_base)) {
        bl->manifest = *m;
        bl->transfer_ms = PH_BL_TRANSFER_TIMEOUT_MS;
        bl->state = PH_BL_RECEIVING;
    }
}

static bool write_chunk(const struct ph_bl *bl, uint32_t offset, const uint8_t *d, size_t len)
{
    uint8_t buf[PH_BL_CHUNK_SIZE];
    const uint32_t unit = bl->layout.program_size;
    while (len) {
        const uint32_t addr = bl->layout.app_base + offset;
        if (!(offset % bl->layout.erase_size) && !erase_checked(bl, addr)) {
            return false;
        }
        const size_t n = len < unit ? len : unit;
        for (size_t i = 0; i < unit; ++i) {
            buf[i] = i < n ? d[i] : 0xffu;
        }
        if (!program_checked(bl, addr, buf)) {
            return false;
        }
        len -= n;
        d += n;
        offset += (uint32_t)n;
    }
    return true;
}

static void chunk(struct ph_bl *bl, uint32_t offset, const uint8_t *d, size_t len)
{
    if (offset >= bl->manifest.image_size || offset % PH_BL_CHUNK_SIZE || offset > bl->next) {
        return;
    }
    const uint32_t left = bl->manifest.image_size - offset;
    if (len != (left < PH_BL_CHUNK_SIZE ? left : PH_BL_CHUNK_SIZE)) {
        return;
    }
    if (offset < bl->next) {
        uint8_t buf[PH_BL_CHUNK_SIZE];
        if (!bl->flash->read(bl->context, bl->layout.app_base + offset, buf, len) ||
            !equals(d, buf, len)) {
            abandon(bl);
            return;
        }
    } else if (write_chunk(bl, offset, d, len)) {
        bl->next += (uint32_t)len;
    } else {
        abandon(bl);
        return;
    }
    bl->transfer_ms = PH_BL_TRANSFER_TIMEOUT_MS;
}

static void dispatch(struct ph_bl *bl, const uint8_t *raw, size_t len)
{
    if (len < PH_BL_HEADER_SIZE + 4u || !equals(raw, (const uint8_t *)"AKBL", 4u) ||
        raw[4] != PH_BL_VERSION || load32(raw + len - 4u) != ph_bl_crc32(raw, len - 4u)) {
        return;
    }
    const size_t n = len - PH_BL_HEADER_SIZE - 4u;
    if (n != (size_t)(raw[6] | ((uint16_t)raw[7] << 8))) {
        return;
    }
    const uint32_t id = load32(raw + 8u);
    const uint8_t *d = raw + PH_BL_HEADER_SIZE;
    if (raw[5] == PH_BL_OP_BEGIN && n == 8u) {
        const struct ph_bl_manifest m = {id, load32(d), load32(d + 4u)};
        begin(bl, &m);
    } else if (bl->state == PH_BL_RECEIVING && id == bl->manifest.image_id) {
        if (raw[5] == PH_BL_OP_DATA && n > 4u) {
            chunk(bl, load32(d), d + 4u, n - 4u);
        } else if (raw[5] == PH_BL_OP_FINISH && !n && bl->next == bl->manifest.image_size) {
            if (image_ok(bl, &bl->manifest) && commit(bl)) {
                bl->state = PH_BL_READY;
                bl->transfer_ms = 0u;
            } else {
                abandon(bl);
            }
        }
    }
}

static void decode(struct ph_bl *bl)
{
    uint8_t raw[PH_BL_MAX_RAW];
    size_t r = 0u, w = 0u;
    while (r < bl->used) {
        const size_t code = bl->encoded[r++];
        const size_t run = code - 1u;
        if (run > bl->used - r || run > sizeof raw - w) {
            return;
        }
        for (size_t i = 0; i < run; ++i) {
            raw[w++] = bl->encoded[r++];
        }
        if (code != 0xffu && r < bl->used) {
            if (w == sizeof raw) {
                return;
            }
            raw[w++] = 0u;
        }
    }
    dispatch(bl, raw, w);
}

void ph_bl_receive(struct ph_bl *bl, const uint8_t *data, size_t len)
{
    if (!bl->flash) {
        return;
    }
    while (len--) {
        const uint8_t b = *data++;
        if (!b) {
            if (bl->used) {
                decode(bl);
            }
            bl->used = 0u;
            bl->synchronized = true;
            bl->frame_ms = PH_BL_FRAME_TIMEOUT_MS;
        } else if (bl->synchronized) {
            if (bl->used == sizeof bl->encoded) {
                ph_bl_uart_reset(bl);
            } else {
                bl->encoded[bl->used++] = b;
                bl->frame_ms = PH_BL_FRAME_TIMEOUT_MS;
            }
        }
    }
}

void ph_bl_uart_reset(struct ph_bl *bl)
{
    bl->used = 0u;
    bl->synchronized = false;
    bl->frame_ms = 0u;
}

void ph_bl_tick(struct ph_bl *bl, uint32_t elapsed_ms)
{
    if (bl->frame_ms) {
        if (elapsed_ms >= bl->frame_ms) {
            ph_bl_uart_reset(bl);
        } else {
            bl->frame_ms -= elapsed_ms;
        }
    }
    if (bl->transfer_ms) {
        if (elapsed_ms >= bl->transfer_ms) {
            abandon(bl);
        } else {
            bl->transfer_ms -= elapsed_ms;
        }
    }
}
