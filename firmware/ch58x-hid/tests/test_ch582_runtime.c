#include "ch582_runtime.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct memory_flash {
    uint8_t bytes[2 * PH_STORE_BANK_BYTES];
    int remaining;
    bool read_failure;
};

static bool read_flash(void *context, uint32_t offset, uint8_t *bytes, size_t length)
{
    struct memory_flash *flash = context;
    if (flash->read_failure || offset > sizeof(flash->bytes) || length > sizeof(flash->bytes) - offset) return false;
    memcpy(bytes, flash->bytes + offset, length);
    return true;
}

static bool step(struct memory_flash *flash)
{
    if (flash->remaining == 0) return false;
    if (flash->remaining > 0) --flash->remaining;
    return true;
}

static bool erase_flash(void *context, uint32_t offset, size_t length)
{
    struct memory_flash *flash = context;
    assert(offset % PH_STORE_BANK_BYTES == 0 && length == PH_STORE_BANK_BYTES);
    for (size_t i = 0; i < length; ++i) {
        if (!step(flash)) return false;
        flash->bytes[offset + i] = 0xff;
    }
    return true;
}

static bool write_flash(void *context, uint32_t offset, const uint8_t *bytes, size_t length)
{
    struct memory_flash *flash = context;
    assert(offset + length <= sizeof(flash->bytes));
    for (size_t i = 0; i < length; ++i) {
        if (!step(flash)) return false;
        assert((flash->bytes[offset + i] & bytes[i]) == bytes[i]);
        flash->bytes[offset + i] &= bytes[i];
    }
    return true;
}

static const struct ph_flash_io io = {read_flash, erase_flash, write_flash};

static void test_uart_ring(void)
{
    struct ph_rx_ring ring = {0};
    uint8_t byte;
    for (unsigned i = 0; i < 100000; ++i) {
        assert(ph_rx_push(&ring, (uint8_t)i));
        assert(ph_rx_pop(&ring, &byte) && byte == (uint8_t)i);
    }
    assert(!ph_rx_pop(&ring, &byte));
    for (unsigned i = 0; i < PH_RX_BYTES; ++i) assert(ph_rx_push(&ring, (uint8_t)i));
    assert(!ph_rx_push(&ring, 0));
    assert(ring.lost && !ph_rx_pop(&ring, &byte));
    ph_rx_reset(&ring);
    assert(!ring.lost && !ph_rx_pop(&ring, &byte));
    assert(ph_rx_push(&ring, 0xa5) && ph_rx_pop(&ring, &byte) && byte == 0xa5);
}

static void test_queue_and_neutralization(void)
{
    struct ph_report_queue queue = {0};
    uint8_t key[8] = {2, 0, 4};
    assert(!ph_report_push(&queue, 4, key, 8));
    assert(!ph_report_push(&queue, 1, key, 7));
    for (unsigned i = 0; i < PH_TX_REPORTS - 3; ++i) assert(ph_report_push(&queue, 1, key, 8));
    key[2] = 0;
    assert(ph_report_front(&queue)->bytes[2] == 4); /* caller buffer copied */
    assert(!ph_report_push(&queue, 1, key, 8));
    ph_report_neutralize(&queue, 7);
    for (unsigned id = 1; id <= 3; ++id) {
        const struct ph_report *report = ph_report_front(&queue);
        assert(report && report->id == id);
        for (unsigned i = 0; i < report->length; ++i) assert(report->bytes[i] == 0);
        ph_report_pop(&queue);
    }
    assert(ph_report_front(&queue) == NULL);
}

static void test_drain_requires_link_ack_and_disconnect_event(void)
{
    struct ph_drain drain = {0};
    ph_drain_begin(&drain, 100);
    assert(ph_drain_poll(&drain, true, false, 0, 101) == PH_DRAIN_NONE);
    assert(ph_drain_poll(&drain, true, true, 1, 102) == PH_DRAIN_NONE);
    assert(ph_drain_poll(&drain, true, true, 0, 103) == PH_DRAIN_REQUEST_DISCONNECT);
    assert(drain.phase == PH_DRAIN_DISCONNECT);
    assert(ph_drain_poll(&drain, true, true, 0, 104) == PH_DRAIN_NONE);
    assert(drain.phase != PH_DRAIN_COMPLETE);
    (void)ph_drain_poll(&drain, false, true, 0, 105);
    assert(drain.phase == PH_DRAIN_COMPLETE);
    ph_drain_begin(&drain, 200);
    (void)ph_drain_poll(&drain, false, true, 0, 201);
    assert(drain.phase == PH_DRAIN_FAILED); /* disconnect before ACK is not completion */
    ph_drain_begin(&drain, 300);
    (void)ph_drain_poll(&drain, true, true, UINT32_MAX, 301);
    assert(drain.phase == PH_DRAIN_FAILED);
    ph_drain_begin(&drain, UINT32_MAX - 100);
    (void)ph_drain_poll(&drain, true, true, 1, 2900);
    assert(drain.phase == PH_DRAIN_FAILED); /* wrap-safe timeout */
}

static void test_store_and_power_loss(void)
{
    struct memory_flash initial = {.remaining = -1};
    memset(initial.bytes, 0xff, sizeof(initial.bytes));
    struct ph_store store;
    assert(ph_store_open(&store, &io, &initial));
    assert(!ph_store_occupied(&store));
    uint8_t key[16];
    memset(key, 0x53, sizeof(key));
    assert(ph_store_write_snv(&store, 20, key, sizeof(key)));
    assert(ph_store_mark(&store, true, true));
    assert(ph_store_occupied(&store) && ph_store_selected(&store));
    const struct memory_flash saved = initial;
    uint8_t previous[PH_STORE_PAYLOAD_BYTES], desired[PH_STORE_PAYLOAD_BYTES];
    memcpy(previous, store.payload, sizeof(previous));
    memcpy(desired, previous, sizeof(desired));
    desired[22] = 0x96;
    desired[PH_STORE_SNV_BYTES + 1u] = 0;
    /* Interrupt every byte of erase + payload write + final commit word.
     * A reopened store must be exactly the old committed snapshot or the new
     * one; no half-persisted keys or selected metadata can be observed. */
    for (int cut = 0; cut <= 1024; ++cut) {
        struct memory_flash flash = saved;
        assert(ph_store_open(&store, &io, &flash));
        flash.remaining = cut;
        const bool committed = ph_store_commit(&store, desired);
        if (!committed) {
            assert(store.fault);
            assert(!ph_store_mark(&store, false, false));
        }
        flash.remaining = -1;
        struct ph_store rebooted;
        assert(ph_store_open(&rebooted, &io, &flash));
        assert(memcmp(rebooted.payload, previous, sizeof(previous)) == 0 ||
               memcmp(rebooted.payload, desired, sizeof(desired)) == 0);
        if (committed) assert(memcmp(rebooted.payload, desired, sizeof(desired)) == 0);
    }
    initial = saved;
    assert(ph_store_open(&store, &io, &initial));
    assert(ph_store_mark(&store, false, false));
    assert(ph_store_open(&store, &io, &initial));
    assert(!ph_store_occupied(&store) && !ph_store_selected(&store));
    assert(!ph_store_write_snv(&store, PH_STORE_SNV_BYTES - 1, key, sizeof(key)));
    assert(!ph_store_mark(&store, false, true));
    initial.read_failure = true;
    assert(!ph_store_open(&store, &io, &initial) && store.fault);
    initial.read_failure = false;
    memset(initial.bytes, 0, sizeof(initial.bytes));
    assert(!ph_store_open(&store, &io, &initial) && store.fault); /* never erase unexplained corruption */
    memset(initial.bytes, 0xff, sizeof(initial.bytes));
    initial.remaining = 513; /* blank-bank erase, then one byte of first-ever header */
    assert(!ph_store_open(&store, &io, &initial));
    initial.remaining = -1;
    assert(!ph_store_open(&store, &io, &initial) && store.fault); /* physical service required; no old snapshot */
}

int main(void)
{
    test_uart_ring();
    test_queue_and_neutralization();
    test_drain_requires_link_ack_and_disconnect_event();
    test_store_and_power_loss();
    puts("CH582 runtime: UART wrap/overflow, copied bounded reports, ACK/disconnect gates, 1025 journal power-cut points passed");
    return 0;
}
