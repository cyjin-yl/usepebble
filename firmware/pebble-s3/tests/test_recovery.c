#include "pebble.h"
#include "pebble_ota.h"
#include "pebble_recovery.h"

#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

static uint32_t draw(uint32_t *s)
{
    uint32_t x = *s;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    return *s = x;
}

static void check_hash(const char *hex, const uint8_t *data, size_t n, unsigned repeat)
{
    struct pb_sha256 sha;
    uint8_t got[32], expected[32];
    assert(pb_sha256_parse(hex, strlen(hex), expected));
    pb_sha256_init(&sha);
    for (unsigned i = 0; i < repeat; ++i) pb_sha256_update(&sha, data, n);
    pb_sha256_final(&sha, got);
    assert(memcmp(got, expected, sizeof(got)) == 0);
}

static void hash_vectors(void)
{
    const char mid[] = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    uint8_t a[1000];
    memset(a, 'a', sizeof(a));
    check_hash("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", NULL, 0, 1);
    check_hash("BA7816BF8F01CFEA414140DE5DAE2223B00361A396177A9CB410FF61F20015AD", (const uint8_t *)"abc", 3, 1);
    check_hash("248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1", (const uint8_t *)mid, sizeof(mid) - 1, 1);
    check_hash("cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0", a, sizeof(a), 1000);
    assert(!pb_sha256_parse("abc", 3, a));
    assert(!pb_sha256_parse("z000000000000000000000000000000000000000000000000000000000000000", 64, a));
    puts("pebble recovery SHA-256: 4 known-answer vectors + malformed hex passed");
}

#define IMAGE_SIZE 768u

enum flash_fault { GOOD, BAD_BEGIN, BAD_WRITE, BAD_FINISH, BAD_SELECT, SELECT_THEN_ERROR };
struct flash {
    size_t n, writes;
    unsigned begins, closes, selects, aborts;
    enum flash_fault fault;
    unsigned bad_write_no;
    bool open, validated, selected;
    uint8_t data[IMAGE_SIZE];
};

static bool flash_begin(void *ctx, size_t n)
{
    struct flash *f = ctx;
    assert(!f->open && n <= sizeof(f->data));
    f->begins++;
    f->n = 0;
    f->open = f->fault != BAD_BEGIN;
    return f->open;
}

static bool flash_write(void *ctx, const uint8_t *data, size_t n)
{
    struct flash *f = ctx;
    assert(f->open && n <= IMAGE_SIZE - f->n);
    f->writes++;
    if (f->fault == BAD_WRITE && f->writes == f->bad_write_no) return false;
    memcpy(f->data + f->n, data, n);
    f->n += n;
    return true;
}

static bool flash_finish(void *ctx, size_t size, const uint8_t expected[PB_SHA256_BYTES])
{
    (void)expected;
    struct flash *f = ctx;
    assert(f->open && size == f->n);
    f->open = false;
    f->closes++;
    return f->validated = f->fault != BAD_FINISH;
}

static bool flash_select(void *ctx)
{
    struct flash *f = ctx;
    assert(f->validated && !f->open);
    f->selects++;
    f->selected = f->fault != BAD_SELECT;
    return f->fault == GOOD || f->fault == BAD_WRITE;
}

static void flash_abort(void *ctx)
{
    struct flash *f = ctx;
    assert(f->open);
    f->open = false;
    f->aborts++;
}

static const struct pb_ota_storage storage = {
    .begin = flash_begin, .write = flash_write, .finish = flash_finish,
    .select = flash_select, .abort = flash_abort,
};

static void image_bytes(uint8_t *img, uint32_t *prng)
{
    for (size_t i = 0; i < IMAGE_SIZE; ++i) img[i] = (uint8_t)draw(prng);
    img[0] = 0xe9; img[1] = 1; img[12] = 9; img[13] = 0; img[23] = 1;
    img[28] = 0; img[29] = 1; img[30] = 0; img[31] = 0;
    img[32] = 0x32; img[33] = 0x54; img[34] = 0xcd; img[35] = 0xab;
}

static void image_hash(uint8_t *out, const uint8_t *img)
{
    struct pb_sha256 sha;
    pb_sha256_init(&sha);
    pb_sha256_update(&sha, img, IMAGE_SIZE);
    pb_sha256_final(&sha, out);
}

static enum pb_ota_result feed_chunks(struct pb_ota *o, const uint8_t *img, size_t size, uint32_t *s)
{
    size_t offset = 0;
    while (offset < size) {
        size_t n = 1 + draw(s) % 43;
        if (n > size - offset) n = size - offset;
        assert(pb_ota_feed(o, NULL, 0) == PB_OTA_OK);
        const enum pb_ota_result r = pb_ota_feed(o, img + offset, n);
        if (r != PB_OTA_OK) return r;
        offset += n;
    }
    return PB_OTA_OK;
}

static void randomized_uploads(void)
{
    const uint32_t seed = UINT32_C(0x514afed0);
    uint32_t s = seed;
    enum { M_OK, M_TRUNCATE, M_OVERRUN, M_PREFIX, M_HASH, M_CANCEL, M_BEGIN, M_WRITE,
           M_FINISH, M_SELECT_NO, M_SELECT_MAYBE, M_REBOOT_LOST, MODES };
    unsigned seen[MODES] = { 0 };
    const unsigned rounds = 10000;
    for (unsigned i = 0; i < rounds; ++i) {
        const unsigned mode = draw(&s) % MODES;
        ++seen[mode];
        struct flash f = { .bad_write_no = 1u + draw(&s) % 3u };
        struct pb_ota o = { 0 };
        uint8_t img[IMAGE_SIZE], hash[32];
        image_bytes(img, &s);
        image_hash(hash, img);
        if (mode == M_PREFIX) {
            static const uint8_t bad_fields[] = {0, 1, 12, 13, 23, 31, 32, 33, 34, 35};
            img[bad_fields[draw(&s) % sizeof(bad_fields)]] ^= 0x80;
            image_hash(hash, img);  /* Keep digest valid to isolate header rejection. */
        }
        if (mode == M_HASH) img[PB_OTA_PREFIX_BYTES + draw(&s) % (IMAGE_SIZE - PB_OTA_PREFIX_BYTES)] ^= 1;
        if (mode == M_BEGIN) f.fault = BAD_BEGIN;
        if (mode == M_WRITE) f.fault = BAD_WRITE;
        if (mode == M_FINISH) f.fault = BAD_FINISH;
        if (mode == M_SELECT_NO) f.fault = BAD_SELECT;
        if (mode == M_SELECT_MAYBE) f.fault = SELECT_THEN_ERROR;
        assert(pb_ota_start(&o, &storage, &f, PB_OTA_MIN_BYTES - 1, IMAGE_SIZE, hash) == PB_OTA_SIZE);
        assert(pb_ota_start(&o, &storage, &f, IMAGE_SIZE, IMAGE_SIZE - 1, hash) == PB_OTA_SIZE);
        assert(pb_ota_start(&o, &storage, &f, IMAGE_SIZE, IMAGE_SIZE, hash) == PB_OTA_OK);
        assert(!f.begins && pb_ota_start(&o, &storage, &f, IMAGE_SIZE, IMAGE_SIZE, hash) == PB_OTA_STATE);

        size_t limit = IMAGE_SIZE;
        if (mode == M_TRUNCATE || mode == M_CANCEL || mode == M_REBOOT_LOST)
            limit = draw(&s) % IMAGE_SIZE;
        enum pb_ota_result result = feed_chunks(&o, img, limit, &s);
        if (mode == M_CANCEL) {
            assert(result == PB_OTA_OK);
            pb_ota_cancel(&o);
            pb_ota_cancel(&o);
            assert(o.state == PB_OTA_FAILED && f.aborts == f.begins);
        } else if (mode == M_REBOOT_LOST) {
            assert(result == PB_OTA_OK && !f.selected);
            o = (struct pb_ota){ 0 };  /* Reset loses the RAM handle without committing OTA metadata. */
            f.open = false;
            assert(pb_ota_finish(&o) == PB_OTA_STATE);
        } else if (mode == M_OVERRUN) {
            assert(result == PB_OTA_OK && pb_ota_feed(&o, img, 1) == PB_OTA_SIZE);
            assert(f.aborts == 1 && !f.closes);
        } else {
            if (result == PB_OTA_OK) result = pb_ota_finish(&o);
            if (mode == M_OK) {
                assert(result == PB_OTA_OK && o.state == PB_OTA_STAGED && f.selected);
                assert(memcmp(img, f.data, IMAGE_SIZE) == 0);
            } else if (mode == M_PREFIX) {
                assert(result == PB_OTA_HEADER && !f.begins);
            } else if (mode == M_TRUNCATE) {
                assert(result == PB_OTA_SIZE && f.aborts == f.begins);
            } else if (mode == M_HASH) {
                assert(result == PB_OTA_DIGEST && f.aborts == 1 && !f.closes);
            } else {
                assert(result == PB_OTA_STORAGE);
                assert(f.aborts == (mode == M_WRITE ? 1u : 0u));
                assert(f.closes == (mode >= M_FINISH ? 1u : 0u));
                assert((o.state == PB_OTA_SELECT_UNCERTAIN) == (mode >= M_SELECT_NO));
            }
        }
        assert(!f.open);
        assert(f.selects == (mode == M_OK || mode == M_SELECT_NO || mode == M_SELECT_MAYBE ? 1u : 0u));
        assert(f.selected == (mode == M_OK || mode == M_SELECT_MAYBE));
        if (o.state == PB_OTA_STAGED || o.state == PB_OTA_SELECT_UNCERTAIN)
            assert(pb_ota_start(&o, &storage, &f, IMAGE_SIZE, IMAGE_SIZE, hash) == PB_OTA_STATE);
    }
    for (unsigned i = 0; i < MODES; ++i) assert(seen[i]);
    printf("pebble randomized OTA faults: seed=0x%08" PRIx32 " count=%u, abortive reboot=%u, "
           "passed=%u, select uncertain=%u\n", seed, rounds, seen[M_REBOOT_LOST], seen[M_OK],
           seen[M_SELECT_NO] + seen[M_SELECT_MAYBE]);
}

struct boot_pin {
    uint32_t low_samples, high_glitch, samples, delay_ms;
};

static bool mock_pin(void *ctx)
{
    struct boot_pin *p = ctx;
    const uint32_t n = p->samples++;
    return n >= p->low_samples || n == p->high_glitch;
}

static void mock_delay(void *ctx, uint32_t delay)
{
    struct boot_pin *p = ctx;
    p->delay_ms += delay;
}

/* Host model of SDK NEW -> PENDING -> ABORTED and the CRC-checked starts
 * supplied to the pure policy. This does not emulate ESP flash or RTC hardware. */
enum trial { OLD, NEW, PENDING, VALID };
static void rapid_reboots(void)
{
    const uint32_t seed = UINT32_C(0x75b00823);
    uint32_t s = seed;
    const uint32_t required = PB_RECOVERY_HOLD_MS / PB_RECOVERY_SAMPLE_MS + 1;
    const unsigned sessions = 2500, boots = 12;
    unsigned holds = 0, streaks = 0, attempts = 0, confirmed = 0, rollback = 0;
    for (unsigned i = 0; i < sessions; ++i) {
        enum trial state = NEW;
        uint16_t count = 0;
        for (unsigned j = 0; j < boots; ++j) {
            struct boot_pin pin = { .low_samples = draw(&s) % (2u * required), .high_glitch = UINT32_MAX };
            if ((draw(&s) % 3u) == 0) pin.high_glitch = draw(&s) % (2u * required);
            const unsigned reason = draw(&s) % 16u;
            const enum pb_reset_source reset = reason == 0 ? PB_RESET_FRESH : reason == 1 ? PB_RESET_DEEP_SLEEP : PB_RESET_WARM;
            const bool held = pin.low_samples >= required && pin.high_glitch >= required;
            const enum pb_boot_choice expected = reset != PB_RESET_FRESH && count >= PB_RECOVERY_STREAK
                ? PB_BOOT_FACTORY_STREAK : reset != PB_RESET_DEEP_SLEEP && held ? PB_BOOT_FACTORY_BUTTON : PB_BOOT_NORMAL;
            const enum pb_boot_choice choice = pb_recovery_choose(reset, count, mock_pin, mock_delay, &pin);
            assert(choice == expected && pin.samples <= required);
            if (choice == PB_BOOT_FACTORY_STREAK || reset == PB_RESET_DEEP_SLEEP) assert(!pin.samples && !pin.delay_ms);
            else assert(pin.delay_ms == pin.samples * PB_RECOVERY_SAMPLE_MS);
            if (reset == PB_RESET_FRESH) count = 0;
            ++count;  /* ESP-IDF increments upon successful image load, before app. */
            if (choice != PB_BOOT_NORMAL) {
                holds += choice == PB_BOOT_FACTORY_BUTTON;
                streaks += choice == PB_BOOT_FACTORY_STREAK;
                if (state != NEW && state != PENDING && draw(&s) % 4u == 0) {
                    state = NEW;  /* Fully validated and persisted new slot. */
                    count = 0;
                }
                continue;
            }
            if (state == PENDING) {
                state = OLD;
                ++rollback;
            } else if (state == NEW) {
                state = PENDING;
                ++attempts;
                if ((draw(&s) % 3u) == 0) {
                    state = VALID;
                    count = 0;
                    ++confirmed;
                }
            } else if (draw(&s) % 3u == 0) {
                count = 0;  /* Compatible previous app passed its health window. */
            }
        }
    }
    assert(holds && streaks && attempts && rollback && confirmed);
    printf("pebble randomized rapid-reboot model: seed=0x%08" PRIx32 " count=%u, "
           "button factory=%u, streak factory=%u, trials=%u, confirmed=%u, rolled back=%u\n",
           seed, sessions * boots, holds, streaks, attempts, confirmed, rollback);
}

static void randomized_health(void)
{
    const uint32_t seed = UINT32_C(0x0368c877);
    uint32_t s = seed;
    const unsigned rounds = 4000;
    unsigned passed = 0, failed = 0;
    for (unsigned i = 0; i < rounds; ++i) {
        const uint32_t start = (i & 1u) ? UINT32_MAX - (draw(&s) % 4000u) : draw(&s);
        const unsigned fault = draw(&s) % 4u, at = 1 + draw(&s) % PB_HEALTH_MIN_BEATS;
        struct pb_health h;
        pb_health_init(&h, start);
        assert(pb_health_beat(&h, start + 1u, true) == PB_HEALTH_PENDING && !h.count);
        uint32_t now = start;
        enum pb_health_state state = PB_HEALTH_PENDING;
        for (unsigned j = 1; j <= 20 && state == PB_HEALTH_PENDING; ++j) {
            uint32_t step = PB_HEALTH_SAMPLE_MS - 40u + draw(&s) % 100u;
            if (fault == 2 && j == at) step += PB_HEALTH_DEADLINE_MS;
            if (fault == 3) step = 950;  /* Gaps pass; total deadline must still fail. */
            now += step;
            state = pb_health_beat(&h, now, !(fault == 1 && j == at));
        }
        assert(state == (fault ? PB_HEALTH_FAILED : PB_HEALTH_PASSED));
        if (state == PB_HEALTH_PASSED) {
            assert(h.count >= PB_HEALTH_MIN_BEATS && now - start >= PB_HEALTH_MIN_MS);
            ++passed;
        } else {
            assert(pb_health_beat(&h, now + 500u, true) == PB_HEALTH_FAILED);
            ++failed;
        }
    }
    printf("pebble randomized probation: seed=0x%08" PRIx32 " count=%u, passed=%u, rejected=%u\n",
           seed, rounds, passed, failed);
}

static void randomized_button(void)
{
    const uint32_t seed = UINT32_C(0x5e44d091);
    uint32_t s = seed;
    unsigned singles = 0, doubles = 0;
    const unsigned count = 4000;
    for (unsigned i = 0; i < count; ++i) {
        const uint32_t start = i & 1u ? UINT32_MAX - (draw(&s) % 900u) : draw(&s);
        const unsigned clicks = 1u + draw(&s) % 2u;
        const bool close = (draw(&s) & 1u) != 0;
        struct pb_button b;
        pb_button_init(&b, true, start);
        unsigned single = 0, dbl = 0;
        for (uint32_t t = 1; t < 950; ++t) {
            const unsigned edge[] = {30, 110, close ? 185u : 420u, close ? 265u : 500u};
            bool high = true;
            for (unsigned e = 0; e < 2u * clicks; ++e) {
                if (t >= edge[e]) high = t - edge[e] >= 18 ? (e & 1u) != 0 : (draw(&s) & 1u) != 0;
            }
            const enum pb_button_event event = pb_button_sample(&b, high, start + t);
            single += event == PB_BUTTON_SINGLE;
            dbl += event == PB_BUTTON_DOUBLE;
        }
        const bool expect_double = clicks == 2 && close;
        assert(dbl == (unsigned)expect_double && single == (expect_double ? 0u : clicks));
        singles += single;
        doubles += dbl;
    }
    printf("pebble randomized PAIR bounce/wrap: seed=0x%08" PRIx32 " count=%u, "
           "single=%u, double=%u\n", seed, count, singles, doubles);
}

int main(void)
{
    hash_vectors();
    randomized_uploads();
    rapid_reboots();
    randomized_health();
    randomized_button();
    return 0;
}
