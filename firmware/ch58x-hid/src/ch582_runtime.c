#include "ch582_runtime.h"
#include <stdatomic.h>
#include <string.h>

bool ph_rx_push(struct ph_rx_ring *r, uint8_t byte)
{
    const uint16_t head = r->head;
    if (r->lost || (uint16_t)(head - r->tail) >= PH_RX_BYTES) {
        r->lost = true;
        return false;
    }
    r->bytes[head % PH_RX_BYTES] = byte;
    atomic_signal_fence(memory_order_release);
    r->head = (uint16_t)(head + 1u);
    return true;
}

bool ph_rx_pop(struct ph_rx_ring *r, uint8_t *byte)
{
    const uint16_t tail = r->tail;
    if (r->lost || tail == r->head) return false;
    atomic_signal_fence(memory_order_acquire);
    *byte = r->bytes[tail % PH_RX_BYTES];
    r->tail = (uint16_t)(tail + 1u);
    return true;
}

void ph_rx_reset(struct ph_rx_ring *r)
{
    r->tail = r->head;
    r->lost = false;
}

static size_t report_length(uint8_t id)
{
    switch (id) {
    case PH_REPORT_KEYBOARD: return PH_KEYBOARD_LEN;
    case PH_REPORT_MOUSE: return PH_MOUSE_LEN;
    case PH_REPORT_DIGITIZER: return PH_DIGITIZER_LEN;
    default: return 0;
    }
}

bool ph_report_push(struct ph_report_queue *q, uint8_t id, const uint8_t *bytes, size_t length)
{
    if (!bytes || !length || length != report_length(id) || q->count >= PH_TX_REPORTS - 3u) return false;
    struct ph_report *report = &q->reports[(q->head + q->count) % PH_TX_REPORTS];
    report->id = id;
    report->length = (uint8_t)length;
    memcpy(report->bytes, bytes, length);
    ++q->count;
    return true;
}

const struct ph_report *ph_report_front(const struct ph_report_queue *q)
{
    return q->count ? &q->reports[q->head] : NULL;
}

void ph_report_pop(struct ph_report_queue *q)
{
    if (q->count) { q->head = (q->head + 1u) % PH_TX_REPORTS; --q->count; }
}

void ph_report_neutralize(struct ph_report_queue *q, uint8_t mask)
{
    static const uint8_t zero[PH_MAX_PAYLOAD] = {0};
    q->head = q->count = 0;
    for (uint8_t id = 1; id <= 3; ++id) {
        if (mask & (1u << (id - 1u))) (void)ph_report_push(q, id, zero, report_length(id));
    }
}

void ph_drain_begin(struct ph_drain *d, uint32_t now_ms)
{
    d->started_ms = now_ms;
    d->phase = PH_DRAIN_REPORTS;
}

enum ph_drain_action ph_drain_poll(struct ph_drain *d, bool connected,
                                  bool queue_empty, uint32_t unacked, uint32_t now_ms)
{
    if (d->phase != PH_DRAIN_REPORTS && d->phase != PH_DRAIN_DISCONNECT) return PH_DRAIN_NONE;
    if ((uint32_t)(now_ms - d->started_ms) >= 3000u) {
        d->phase = PH_DRAIN_FAILED;
    } else if (d->phase == PH_DRAIN_DISCONNECT) {
        if (!connected) d->phase = PH_DRAIN_COMPLETE;
    } else if (!connected || unacked == UINT32_MAX) {
        d->phase = PH_DRAIN_FAILED;
    } else if (queue_empty && unacked == 0) {
        d->phase = PH_DRAIN_DISCONNECT;
        return PH_DRAIN_REQUEST_DISCONNECT;
    }
    return PH_DRAIN_NONE;
}

static uint32_t read32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void write32(uint8_t *p, uint32_t n)
{
    for (unsigned i = 0; i < 4; ++i) p[i] = (uint8_t)(n >> (8u * i));
}

static uint32_t crc32(const uint8_t *p, size_t length)
{
    uint32_t crc = UINT32_MAX;
    while (length--) {
        crc ^= *p++;
        for (unsigned bit = 0; bit < 8; ++bit) crc = (crc >> 1) ^ ((crc & 1u) ? 0xedb88320u : 0);
    }
    return ~crc;
}

static bool record_valid(const uint8_t record[PH_STORE_BANK_BYTES])
{
    return read32(record) == 0x31424850u && read32(record + 4) == 1u &&
           read32(record + 508) == 0x54494d43u &&
           read32(record + 504) == crc32(record, 504) &&
           record[16 + PH_STORE_SNV_BYTES] <= 1u &&
           record[17 + PH_STORE_SNV_BYTES] <= record[16 + PH_STORE_SNV_BYTES];
}

bool ph_store_open(struct ph_store *s, const struct ph_flash_io *io, void *context)
{
    _Alignas(4) uint8_t records[2][PH_STORE_BANK_BYTES];
    memset(s, 0, sizeof(*s));
    s->io = io; s->context = context;
    if (!io || !io->read || !io->erase || !io->write) { s->fault = true; return false; }
    for (unsigned i = 0; i < 2; ++i) {
        if (!io->read(context, i * PH_STORE_BANK_BYTES, records[i], PH_STORE_BANK_BYTES)) {
            s->fault = true; return false;
        }
    }
    const bool a = record_valid(records[0]), b = record_valid(records[1]);
    if (a || b) {
        s->active_bank = b && (!a || (int32_t)(read32(records[1] + 8) - read32(records[0] + 8)) > 0) ? 1u : 0u;
        s->sequence = read32(records[s->active_bank] + 8);
        memcpy(s->payload, records[s->active_bank] + 16, PH_STORE_PAYLOAD_BYTES);
        s->valid = true;
        return true;
    }
    for (unsigned i = 0; i < sizeof(records); ++i) {
        if (((uint8_t *)records)[i] != 0xffu) { s->fault = true; return false; }
    }
    memset(s->payload, 0xff, PH_STORE_SNV_BYTES);
    memset(s->payload + PH_STORE_SNV_BYTES, 0, PH_STORE_PAYLOAD_BYTES - PH_STORE_SNV_BYTES);
    return ph_store_commit(s, s->payload);
}

bool ph_store_commit(struct ph_store *s, const uint8_t payload[PH_STORE_PAYLOAD_BYTES])
{
    _Alignas(4) uint8_t record[PH_STORE_BANK_BYTES], verify[PH_STORE_BANK_BYTES];
    if (s->fault || payload[PH_STORE_SNV_BYTES] > 1u ||
        payload[PH_STORE_SNV_BYTES + 1u] > payload[PH_STORE_SNV_BYTES]) return false;
    if (s->valid && memcmp(s->payload, payload, PH_STORE_PAYLOAD_BYTES) == 0) return true;
    const uint8_t bank = s->valid ? (uint8_t)(s->active_bank ^ 1u) : 0u;
    const uint32_t address = bank * PH_STORE_BANK_BYTES;
    memset(record, 0xff, sizeof(record));
    write32(record, 0x31424850u); /* PHB1 */
    write32(record + 4, 1);
    write32(record + 8, s->sequence + 1u);
    memcpy(record + 16, payload, PH_STORE_PAYLOAD_BYTES);
    write32(record + 504, crc32(record, 504));
    if (!s->io->erase(s->context, address, PH_STORE_BANK_BYTES) ||
        !s->io->write(s->context, address, record, 508) ||
        !s->io->read(s->context, address, verify, 508) || memcmp(record, verify, 508) != 0) goto failed;
    write32(record + 508, 0x54494d43u); /* CMIT; write last */
    if (!s->io->write(s->context, address + 508, record + 508, 4) ||
        !s->io->read(s->context, address, verify, sizeof(verify)) ||
        memcmp(record, verify, sizeof(record)) != 0 || !record_valid(verify)) goto failed;
    memcpy(s->payload, record + 16, PH_STORE_PAYLOAD_BYTES);
    s->active_bank = bank; ++s->sequence; s->valid = true;
    return true;
failed:
    s->fault = true;
    return false;
}

bool ph_store_write_snv(struct ph_store *s, size_t offset, const void *bytes, size_t length)
{
    uint8_t payload[PH_STORE_PAYLOAD_BYTES];
    if (!bytes || offset > PH_STORE_SNV_BYTES || length > PH_STORE_SNV_BYTES - offset) return false;
    memcpy(payload, s->payload, sizeof(payload));
    memcpy(payload + offset, bytes, length);
    return ph_store_commit(s, payload);
}

bool ph_store_mark(struct ph_store *s, bool occupied, bool selected)
{
    uint8_t payload[PH_STORE_PAYLOAD_BYTES];
    if (selected && !occupied) return false;
    memcpy(payload, s->payload, sizeof(payload));
    payload[PH_STORE_SNV_BYTES] = occupied;
    payload[PH_STORE_SNV_BYTES + 1u] = selected;
    return ph_store_commit(s, payload);
}

bool ph_store_occupied(const struct ph_store *s) { return s->valid && !s->fault && s->payload[PH_STORE_SNV_BYTES] == 1u; }
bool ph_store_selected(const struct ph_store *s) { return ph_store_occupied(s) && s->payload[PH_STORE_SNV_BYTES + 1u] == 1u; }
