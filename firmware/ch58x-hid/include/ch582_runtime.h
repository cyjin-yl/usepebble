#ifndef PEBBLE_CH582_RUNTIME_H
#define PEBBLE_CH582_RUNTIME_H

#include "pebble_hid.h"

#define PH_RX_BYTES 256u
#define PH_TX_REPORTS 16u
#define PH_STORE_SNV_BYTES 256u
#define PH_STORE_BANK_BYTES 512u
#define PH_STORE_PAYLOAD_BYTES 260u

/* One IRQ producer, one serialized main-loop consumer. 16-bit accesses are
 * naturally atomic on CH582; neither side writes the other's cursor. */
struct ph_rx_ring {
    volatile uint16_t head, tail;
    volatile bool lost;
    uint8_t bytes[PH_RX_BYTES];
};
bool ph_rx_push(struct ph_rx_ring *ring, uint8_t byte);
bool ph_rx_pop(struct ph_rx_ring *ring, uint8_t *byte);
/* Call with the UART IRQ disabled; discards the damaged stream entirely. */
void ph_rx_reset(struct ph_rx_ring *ring);

struct ph_report { uint8_t id, length, bytes[PH_MAX_PAYLOAD]; };
struct ph_report_queue {
    uint8_t head, count;
    struct ph_report reports[PH_TX_REPORTS];
};
bool ph_report_push(struct ph_report_queue *queue, uint8_t id,
                    const uint8_t *bytes, size_t length);
const struct ph_report *ph_report_front(const struct ph_report_queue *queue);
void ph_report_pop(struct ph_report_queue *queue);
/* Drop stale queued input, then reserve neutral reports for previously sent
 * report types. Bits 0..2 correspond to keyboard/mouse/digitizer. */
void ph_report_neutralize(struct ph_report_queue *queue, uint8_t report_mask);

enum ph_drain_phase { PH_DRAIN_IDLE, PH_DRAIN_REPORTS, PH_DRAIN_DISCONNECT,
                      PH_DRAIN_COMPLETE, PH_DRAIN_FAILED };
enum ph_drain_action { PH_DRAIN_NONE, PH_DRAIN_REQUEST_DISCONNECT };
struct ph_drain { enum ph_drain_phase phase; uint32_t started_ms; };
void ph_drain_begin(struct ph_drain *drain, uint32_t now_ms);
enum ph_drain_action ph_drain_poll(struct ph_drain *drain, bool connected,
                                  bool queue_empty, uint32_t unacked,
                                  uint32_t now_ms);

struct ph_flash_io {
    bool (*read)(void *context, uint32_t offset, uint8_t *bytes, size_t length);
    bool (*erase)(void *context, uint32_t offset, size_t length);
    bool (*write)(void *context, uint32_t offset, const uint8_t *bytes, size_t length);
};

/* Logical SDK SNV contents + separately committed occupied/selected flags.
 * The SDK owns the contents of snv[]; we never interpret its private layout. */
struct ph_store {
    const struct ph_flash_io *io;
    void *context;
    uint32_t sequence;
    uint8_t active_bank;
    bool valid, fault;
    _Alignas(4) uint8_t payload[PH_STORE_PAYLOAD_BYTES];
};
bool ph_store_open(struct ph_store *store, const struct ph_flash_io *io, void *context);
bool ph_store_commit(struct ph_store *store, const uint8_t payload[PH_STORE_PAYLOAD_BYTES]);
bool ph_store_write_snv(struct ph_store *store, size_t offset, const void *bytes, size_t length);
bool ph_store_mark(struct ph_store *store, bool occupied, bool selected);
bool ph_store_occupied(const struct ph_store *store);
bool ph_store_selected(const struct ph_store *store);

#endif
