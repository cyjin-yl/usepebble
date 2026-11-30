#include "bootloader.h"

#include <inttypes.h>
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(e) do { if (!(e)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #e); abort(); \
} } while (0)

#define BASE 0x1000u
#define ERASE 256u
#define UNIT 8u
#define SIZE (10u * ERASE)
#define META (BASE + ERASE)
#define APP (BASE + 3u * ERASE)
#define APP_SIZE (6u * ERASE)
#define MARK (META + 40u)
#define SEED UINT32_C(0x582f2026)
#define TRIALS 1000u

static const struct ph_bl_layout layout = {BASE, SIZE, ERASE, UNIT, APP, APP_SIZE, META};
static struct ph_bl bl;
static jmp_buf power_loss;
static uint32_t rng = SEED;

struct device {
    uint8_t bytes[SIZE];
    bool written[SIZE / UNIT];
};

struct machine {
    struct device nv;
    unsigned mutations;
    unsigned target;
    unsigned phase;
    unsigned cut_kind;
    unsigned wire_cut;
    unsigned wire_bytes;
    uint32_t lie_at;
    uint32_t read_fail_at;
};

static struct machine hw;
static struct device empty, installed;
static uint8_t old_image[391], image[APP_SIZE];
static uint32_t old_crc;
#define OLD_ID UINT32_C(0x11112222)
#define NEW_ID UINT32_C(0x33447799)

static uint32_t random32(void)
{
    rng ^= rng << 13;
    rng ^= rng >> 17;
    rng ^= rng << 5;
    return rng;
}

static uint32_t ref_crc(const uint8_t *p, size_t len)
{
    const uint32_t nibble[] = {
        0x00000000u, 0x1db71064u, 0x3b6e20c8u, 0x26d930acu,
        0x76dc4190u, 0x6b6b51f4u, 0x4db26158u, 0x5005713cu,
        0xedb88320u, 0xf00f9344u, 0xd6d6a3e8u, 0xcb61b38cu,
        0x9b64c2b0u, 0x86d3d2d4u, 0xa00ae278u, 0xbdbdf21cu,
    };
    uint32_t crc = UINT32_MAX;
    while (len--) {
        crc ^= *p++;
        crc = (crc >> 4) ^ nibble[crc & 0xfu];
        crc = (crc >> 4) ^ nibble[crc & 0xfu];
    }
    return ~crc;
}

static bool app_address(uint32_t addr, size_t len)
{
    return addr >= APP && addr - APP <= APP_SIZE && len <= APP_SIZE - (addr - APP);
}

static bool update_address(uint32_t addr, size_t len)
{
    return (addr >= META && addr - META <= ERASE && len <= ERASE - (addr - META)) ||
           app_address(addr, len);
}

static bool flash_read(void *ctx, uint32_t addr, uint8_t *dst, size_t len)
{
    struct machine *m = ctx;
    CHECK(update_address(addr, len));
    if (m->read_fail_at >= addr && m->read_fail_at - addr < len) {
        return false;
    }
    memcpy(dst, m->nv.bytes + (addr - BASE), len);
    return true;
}

static uint8_t cut_mask(const struct machine *m, size_t i, size_t len)
{
    switch (m->phase) {
    case 0u: return 0u;                       /* immediately before operation */
    case 1u: return i < len / 2u ? 0xffu : 0u; /* partial, address-ordered */
    case 2u: return (uint8_t)random32();       /* partial, bit dispersal */
    case 3u: return 0xffu;                    /* complete, before normal return */
    default: return i == 4u ? 0xffu : 0u;    /* record torn, commit marker untouched */
    }
}

static void before_mutation(const struct machine *m, uint32_t addr, size_t len)
{
    CHECK(update_address(addr, len));
    if (app_address(addr, len)) {
        for (size_t i = 0; i < ERASE; ++i) {
            CHECK(m->nv.bytes[META - BASE + i] == 0xffu);
        }
    }
}

static bool flash_erase(void *ctx, uint32_t addr)
{
    struct machine *m = ctx;
    before_mutation(m, addr, ERASE);
    CHECK(addr % ERASE == 0u);
    const size_t p = addr - BASE;
    if (++m->mutations == m->target) {
        for (size_t i = 0; i < ERASE; ++i) {
            m->nv.bytes[p + i] |= cut_mask(m, i, ERASE);
        }
        /* Conservatively require another erase before using any torn unit. */
        for (size_t i = 0; i < ERASE / UNIT; ++i) {
            m->nv.written[p / UNIT + i] = m->phase != 3u;
        }
        m->cut_kind = addr == META ? 1u : 2u;
        longjmp(power_loss, 1);
    }
    if (addr != m->lie_at) {
        memset(m->nv.bytes + p, 0xff, ERASE);
        memset(m->nv.written + p / UNIT, 0, (ERASE / UNIT) * sizeof m->nv.written[0]);
    }
    return true;
}

static bool flash_program(void *ctx, uint32_t addr, const uint8_t *src)
{
    struct machine *m = ctx;
    before_mutation(m, addr, UNIT);
    CHECK(addr % UNIT == 0u);
    const size_t p = addr - BASE;
    CHECK(!m->nv.written[p / UNIT]);
    for (size_t i = 0; i < UNIT; ++i) {
        CHECK(m->nv.bytes[p + i] == 0xffu);
    }
    if (++m->mutations == m->target) {
        for (size_t i = 0; i < UNIT; ++i) {
            m->nv.bytes[p + i] &= (uint8_t)(src[i] | (uint8_t)~cut_mask(m, i, UNIT));
        }
        m->nv.written[p / UNIT] = true;
        m->cut_kind = addr == MARK ? 5u : (app_address(addr, UNIT) ? 3u : 4u);
        longjmp(power_loss, 1);
    }
    if (addr != m->lie_at) {
        memcpy(m->nv.bytes + p, src, UNIT);
        m->nv.written[p / UNIT] = true;
    }
    return true;
}

static const struct ph_bl_flash flash = {flash_read, flash_erase, flash_program};

static void boot(void)
{
    memset(&bl, 0xaa, sizeof bl); /* no RAM or parser state survives */
    CHECK(ph_bl_init(&bl, &layout, &flash, &hw));
}

static void start(const struct device *nv)
{
    memset(&hw, 0, sizeof hw);
    hw.nv = *nv;
    boot();
}

static void le32(uint8_t *out, uint32_t x)
{
    out[0] = (uint8_t)x;
    out[1] = (uint8_t)(x >> 8);
    out[2] = (uint8_t)(x >> 16);
    out[3] = (uint8_t)(x >> 24);
}

struct wire {
    uint8_t data[PH_BL_MAX_ENCODED + 2u];
    size_t len;
};

/* Reference sender for the bounded v1 wire format (all COBS runs < 254). */
static struct wire frame(uint8_t op, uint32_t id, const uint8_t *payload, size_t n, bool corrupt)
{
    uint8_t raw[PH_BL_MAX_RAW] = {'A', 'K', 'B', 'L', 1u, op, (uint8_t)n, (uint8_t)(n >> 8)};
    CHECK(n <= sizeof raw - 16u);
    le32(raw + 8u, id);
    if (n) {
        memcpy(raw + 12u, payload, n);
    }
    le32(raw + 12u + n, ref_crc(raw, n + 12u) ^ (corrupt ? 1u : 0u));
    struct wire f = {{0}, 2u};
    size_t code = 1u;
    for (size_t i = 0; i < n + 16u; ++i) {
        if (raw[i]) {
            f.data[f.len++] = raw[i];
        } else {
            f.data[code] = (uint8_t)(f.len - code);
            code = f.len++;
        }
    }
    f.data[code] = (uint8_t)(f.len - code);
    f.data[f.len++] = 0u;
    CHECK(f.len <= sizeof f.data);
    return f;
}

static struct wire intro(uint32_t id, uint32_t len, uint32_t crc, bool corrupt)
{
    uint8_t p[8];
    le32(p, len);
    le32(p + 4u, crc);
    return frame(PH_BL_OP_BEGIN, id, p, sizeof p, corrupt);
}

static struct wire data_frame(uint32_t id, uint32_t offset, const uint8_t *data, size_t len, bool corrupt)
{
    uint8_t p[4u + PH_BL_CHUNK_SIZE];
    CHECK(len <= PH_BL_CHUNK_SIZE);
    le32(p, offset);
    memcpy(p + 4u, data, len);
    return frame(PH_BL_OP_DATA, id, p, 4u + len, corrupt);
}

static void send(struct wire f)
{
    for (size_t i = 0; i < f.len; ++i) {
        if (++hw.wire_bytes == hw.wire_cut) {
            hw.cut_kind = 6u;
            longjmp(power_loss, 1);
        }
        ph_bl_receive(&bl, f.data + i, 1u);
    }
}

struct stats {
    unsigned dropped, corrupt, truncated, duplicated;
};

static void send_maybe(struct wire f, struct stats *s)
{
    if (s) {
        const uint32_t mode = random32() % 8u;
        if (!mode) { ++s->dropped; return; }
        if (mode == 1u) { ++s->corrupt; f.data[2u] ^= 1u; }
        if (mode == 2u) { ++s->truncated; f.len /= 2u; }
        if (mode == 3u) { ++s->duplicated; send(f); }
    }
    send(f);
}

static void pass(uint32_t id, const uint8_t *data, uint32_t len, struct stats *s)
{
    send_maybe(intro(id, len, ref_crc(data, len), false), s);
    for (uint32_t off = 0; off < len; off += PH_BL_CHUNK_SIZE) {
        const uint32_t left = len - off;
        const size_t n = left < PH_BL_CHUNK_SIZE ? left : PH_BL_CHUNK_SIZE;
        send_maybe(data_frame(id, off, data + off, n, false), s);
    }
    send_maybe(frame(PH_BL_OP_FINISH, id, NULL, 0u, false), s);
}

static void guard_intact(void)
{
    for (size_t i = 0; i < SIZE; ++i) {
        if (!update_address(BASE + (uint32_t)i, 1u)) {
            CHECK(hw.nv.bytes[i] == empty.bytes[i]);
            CHECK(hw.nv.written[i / UNIT] == empty.written[i / UNIT]);
        }
    }
}

static bool candidate(uint32_t id, uint32_t len, uint32_t crc, const uint8_t *data)
{
    uint32_t addr;
    struct ph_bl_manifest m;
    if (!ph_bl_candidate(&bl, &addr, &m)) {
        return false;
    }
    CHECK(addr == APP);
    if (m.image_id != id) {
        return false;
    }
    CHECK(m.image_size == len && m.image_crc32 == crc);
    CHECK(!memcmp(hw.nv.bytes + (APP - BASE), data, len));
    return true;
}

static void fill(uint8_t *p, size_t len)
{
    for (size_t i = 0; i < len; ++i) {
        p[i] = (uint8_t)random32();
    }
}

static void setup(void)
{
    memset(&empty, 0, sizeof empty);
    for (size_t i = 0; i < SIZE; ++i) {
        if (update_address(BASE + (uint32_t)i, 1u)) {
            empty.bytes[i] = 0xffu;
        } else {
            empty.bytes[i] = (uint8_t)(i * 17u + 0xa5u);
            empty.written[i / UNIT] = true;
        }
    }
    fill(old_image, sizeof old_image);
    old_crc = ref_crc(old_image, sizeof old_image);
    start(&empty);
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    pass(OLD_ID, old_image, sizeof old_image, NULL);
    boot();
    CHECK(candidate(OLD_ID, sizeof old_image, old_crc, old_image));
    installed = hw.nv;
}

static void test_protocol(void)
{
    static const uint8_t golden_finish[] = {
        0x00, 0x07, 'A', 'K', 'B', 'L', 0x01, 0x03, 0x01, 0x09,
        0x99, 0x77, 0x44, 0x33, 0x3a, 0xa5, 0xe2, 0xc0, 0x00,
    };
    CHECK(ph_bl_crc32((const uint8_t *)"123456789", 9u) == UINT32_C(0xcbf43926));
    CHECK(ph_bl_crc32(NULL, 0u) == 0u);
    const uint32_t len = 517u;
    fill(image, len);
    const uint32_t crc = ref_crc(image, len);
    struct ph_bl_layout invalid = layout;
    unsigned n;
    start(&installed);
    invalid.metadata_base = APP;
    CHECK(!ph_bl_init(&bl, &invalid, &flash, &hw));
    send(intro(NEW_ID, len, crc, false));
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY && hw.mutations == 0u);
    invalid = layout; invalid.flash_size = UINT32_MAX;
    CHECK(!ph_bl_init(&bl, &invalid, &flash, &hw));
    invalid = layout; invalid.program_size = 3u;
    CHECK(!ph_bl_init(&bl, &invalid, &flash, &hw));
    invalid = layout; invalid.metadata_base += 1u;
    CHECK(!ph_bl_init(&bl, &invalid, &flash, &hw));
    boot();

    send(intro(0u, len, crc, false));
    send(intro(NEW_ID, 0u, crc, false));
    send(intro(NEW_ID, APP_SIZE + 1u, crc, false));
    send(intro(NEW_ID, len, crc, true));
    struct wire f = intro(NEW_ID, len, crc, false);
    ph_bl_receive(&bl, f.data, 6u);
    ph_bl_tick(&bl, PH_BL_FRAME_TIMEOUT_MS);
    ph_bl_receive(&bl, f.data + 6u, f.len - 6u);
    ph_bl_receive(&bl, f.data, 6u);
    ph_bl_uart_reset(&bl);
    ph_bl_receive(&bl, f.data + 6u, f.len - 6u);
    uint8_t noise[PH_BL_MAX_ENCODED + 10u];
    memset(noise, 1, sizeof noise);
    ph_bl_receive(&bl, noise, sizeof noise);
    CHECK(candidate(OLD_ID, sizeof old_image, old_crc, old_image) && hw.mutations == 0u);

    send(f);
    CHECK(ph_bl_status(&bl) == PH_BL_RECEIVING && !ph_bl_candidate(&bl, NULL, NULL));
    CHECK(hw.mutations == 1u);
    send(data_frame(NEW_ID, 128u, image + 128u, 128u, false)); /* future */
    send(data_frame(OLD_ID, 0u, image, 128u, false)); /* wrong transfer */
    send(data_frame(NEW_ID, 1u, image, 128u, false)); /* misaligned */
    send(data_frame(NEW_ID, 0u, image, 127u, false)); /* short nonfinal */
    send(frame(PH_BL_OP_FINISH, NEW_ID, NULL, 0u, false));
    CHECK(hw.mutations == 1u);
    send(data_frame(NEW_ID, 0u, image, 128u, false));
    n = hw.mutations;
    send(data_frame(NEW_ID, 0u, image, 128u, false)); /* exact duplicate */
    send(intro(OLD_ID, sizeof old_image, old_crc, false)); /* conflicts */
    send(f);
    CHECK(hw.mutations == n && ph_bl_status(&bl) == PH_BL_RECEIVING);
    ph_bl_tick(&bl, PH_BL_TRANSFER_TIMEOUT_MS - 1u);
    send(data_frame(NEW_ID, 0u, image, 128u, false));
    ph_bl_tick(&bl, PH_BL_TRANSFER_TIMEOUT_MS - 1u);
    CHECK(ph_bl_status(&bl) == PH_BL_RECEIVING);
    ph_bl_tick(&bl, UINT32_MAX);
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    send(data_frame(NEW_ID, 128u, image + 128u, 128u, false));
    CHECK(hw.mutations == n);

    send(f);
    send(data_frame(NEW_ID, 0u, image, 128u, false));
    image[0] ^= 1u;
    send(data_frame(NEW_ID, 0u, image, 128u, false));
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    image[0] ^= 1u;

    send(f);
    send(data_frame(NEW_ID, 0u, image, 128u, false));
    for (uint32_t off = 128u; off < len; off += 128u) {
        const size_t count = len - off < 128u ? len - off : 128u;
        send(data_frame(NEW_ID, off, image + off, count, false));
    }
    const struct wire finish = frame(PH_BL_OP_FINISH, NEW_ID, NULL, 0u, false);
    CHECK(sizeof golden_finish == finish.len && !memcmp(golden_finish, finish.data, finish.len));
    ph_bl_receive(&bl, golden_finish, sizeof golden_finish);
    CHECK(candidate(NEW_ID, len, crc, image));
    n = hw.mutations;
    boot();
    pass(NEW_ID, image, len, NULL);
    CHECK(candidate(NEW_ID, len, crc, image) && hw.mutations == n);
    for (size_t i = len; i % UNIT; ++i) {
        CHECK(hw.nv.bytes[APP - BASE + i] == 0xffu);
    }
    hw.nv.bytes[APP - BASE + 31u] ^= 1u;
    boot();
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    pass(NEW_ID, image, len, NULL);
    CHECK(candidate(NEW_ID, len, crc, image));
    hw.nv.bytes[META - BASE + 21u] ^= 1u;
    boot();
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    guard_intact();

    start(&installed);
    hw.lie_at = META;
    send(f); /* failed blank check cannot allow an app write */
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY && hw.mutations == 1u);
    boot();
    CHECK(candidate(OLD_ID, sizeof old_image, old_crc, old_image));
    start(&installed);
    hw.lie_at = MARK;
    pass(NEW_ID, image, len, NULL);
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    boot();
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    start(&installed);
    hw.read_fail_at = APP + 1u;
    boot();
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    start(&installed);
    send(intro(NEW_ID, 1u, 0u, false));
    send(data_frame(NEW_ID, 0u, image, 1u, false));
    send(finish);
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    boot();
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    puts("bootloader protocol/flash contracts: ok");
}

static unsigned count_mutations(uint32_t len)
{
    return 1u + (len + ERASE - 1u) / ERASE + (len + UNIT - 1u) / UNIT + 40u / UNIT + 1u;
}

static bool interrupted_pass(uint32_t len, struct stats *s)
{
    if (setjmp(power_loss)) {
        hw.target = 0u;
        hw.wire_cut = 0u;
        boot();
        return true;
    }
    pass(NEW_ID, image, len, s);
    hw.target = 0u;
    hw.wire_cut = 0u;
    return false;
}

static void test_torn_record_with_old_marker(void)
{
    start(&installed);
    hw.target = 1u;
    hw.phase = 4u;
    CHECK(interrupted_pass(1u, NULL));
    CHECK(hw.cut_kind == 1u);
    for (size_t i = 0; i < UNIT; ++i) {
        CHECK(hw.nv.bytes[MARK - BASE + i] == 0u);
    }
    CHECK(!memcmp(hw.nv.bytes + (APP - BASE), old_image, sizeof old_image));
    CHECK(ph_bl_status(&bl) == PH_BL_RECOVERY);
    guard_intact();
}

struct outcomes {
    unsigned old, recovery, committed;
    unsigned kinds[7];
};

static void check_cut(struct outcomes *o, bool had_old, uint32_t len, uint32_t crc)
{
    switch (ph_bl_status(&bl)) {
    case PH_BL_READY:
        if (candidate(NEW_ID, len, crc, image)) {
            ++o->committed;
        } else {
            CHECK(had_old && candidate(OLD_ID, sizeof old_image, old_crc, old_image));
            ++o->old;
        }
        break;
    case PH_BL_RECOVERY:
        CHECK(!ph_bl_candidate(&bl, NULL, NULL));
        ++o->recovery;
        break;
    default: CHECK(false); /* receiver RAM cannot survive a cold reset */
    }
    CHECK(hw.cut_kind > 0u && hw.cut_kind < sizeof o->kinds / sizeof o->kinds[0]);
    ++o->kinds[hw.cut_kind];
    guard_intact();
}

static void retry_clean(uint32_t len, uint32_t crc)
{
    pass(NEW_ID, image, len, NULL);
    CHECK(candidate(NEW_ID, len, crc, image));
    const unsigned mutations = hw.mutations;
    boot();
    CHECK(candidate(NEW_ID, len, crc, image));
    pass(NEW_ID, image, len, NULL);
    CHECK(hw.mutations == mutations); /* repeated installed pass is wear-free */
    guard_intact();
}

static void test_faults(void)
{
    struct outcomes sweep = {0}, random = {0};
    struct stats uart = {0};
    rng = SEED;
    fill(image, sizeof image);
    const uint32_t fixed_len = 517u;
    const uint32_t fixed_crc = ref_crc(image, fixed_len);
    const unsigned operations = count_mutations(fixed_len);
    for (unsigned prior = 0; prior < 2u; ++prior) {
        for (unsigned phase = 0; phase < 4u; ++phase) {
            for (unsigned op = 1u; op <= operations; ++op) {
                start(prior ? &installed : &empty);
                hw.target = op;
                hw.phase = phase;
                CHECK(interrupted_pass(fixed_len, NULL));
                check_cut(&sweep, prior != 0u, fixed_len, fixed_crc);
                retry_clean(fixed_len, fixed_crc);
            }
        }
    }
    CHECK(sweep.old && sweep.committed && sweep.recovery);
    CHECK(sweep.kinds[1] == 8u && sweep.kinds[2] && sweep.kinds[3] && sweep.kinds[4] && sweep.kinds[5] == 8u);
    printf("power-cut sweep: operations=%u cuts=%u old=%u recovery=%u committed=%u partial_boots=0 retries_ok=%u\n",
           operations, operations * 8u, sweep.old, sweep.recovery, sweep.committed, operations * 8u);

    unsigned cuts = 0u, uart_only = 0u, clean_retries = 0u;
    unsigned started_blank = 0u, started_installed = 0u;
    for (unsigned trial = 0; trial < TRIALS; ++trial) {
        const bool had_old = (random32() & 1u) != 0u;
        const uint32_t len = 1u + random32() % APP_SIZE;
        fill(image, len);
        const uint32_t crc = ref_crc(image, len);
        start(had_old ? &installed : &empty);
        if (had_old) { ++started_installed; } else { ++started_blank; }
        const uint32_t type = random32() % 3u;
        hw.phase = random32() % 4u;
        if (!type) {
            hw.target = 1u + random32() % count_mutations(len);
        } else if (type == 1u) {
            hw.wire_cut = 1u + random32() % (len + 19u);
        }
        if (interrupted_pass(len, type ? &uart : NULL)) {
            ++cuts;
            check_cut(&random, had_old, len, crc);
        } else {
            ++uart_only;
        }
        /* Two more blind, noisy passes; a final clean pass has no omissions. */
        pass(NEW_ID, image, len, &uart);
        pass(NEW_ID, image, len, &uart);
        retry_clean(len, crc);
        ++clean_retries;
    }
    CHECK(cuts && uart_only && started_blank && started_installed);
    CHECK(uart.dropped && uart.corrupt && uart.truncated && uart.duplicated);
    CHECK(random.kinds[6] && random.kinds[1] && random.kinds[2] && random.kinds[3] && random.kinds[4] && random.kinds[5]);
    printf("random faults: seed=0x%08" PRIx32 " trials=%u blank=%u installed=%u cuts=%u no_cut=%u "
           "old=%u recovery=%u committed=%u partial_boots=0 retries_ok=%u\n",
           SEED, TRIALS, started_blank, started_installed, cuts, uart_only,
           random.old, random.recovery, random.committed, clean_retries);
    printf("random fault breakdown: metadata_erase=%u app_erase=%u app_program=%u metadata_program=%u "
           "commit_program=%u uart_power_cut=%u dropped=%u corrupt=%u truncated=%u duplicated=%u\n",
           random.kinds[1], random.kinds[2], random.kinds[3], random.kinds[4], random.kinds[5], random.kinds[6],
           uart.dropped, uart.corrupt, uart.truncated, uart.duplicated);
}

static int test_stream(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) {
        perror(path);
        return 1;
    }
    uint8_t buf[173];
    size_t n;
    start(&empty);
    while ((n = fread(buf, 1u, sizeof buf, f)) != 0u) {
        ph_bl_receive(&bl, buf, n);
    }
    const bool read_failed = ferror(f) != 0;
    if (fclose(f) || read_failed) {
        perror(path);
        return 1;
    }
    boot();
    uint32_t addr;
    struct ph_bl_manifest m;
    if (!ph_bl_candidate(&bl, &addr, &m)) {
        fprintf(stderr, "%s: stream did not leave a committed image\n", path);
        return 1;
    }
    CHECK(addr == APP && m.image_crc32 == ref_crc(hw.nv.bytes + (APP - BASE), m.image_size));
    guard_intact();
    printf("stream committed: image_id=0x%08" PRIx32 " size=%" PRIu32 " crc32=0x%08" PRIx32 "\n",
           m.image_id, m.image_size, m.image_crc32);
    return 0;
}

int main(int argc, char **argv)
{
    setup();
    if (argc == 3 && !strcmp(argv[1], "--stream")) {
        return test_stream(argv[2]);
    }
    CHECK(argc == 1 || (argc == 2 && !strcmp(argv[1], "--faults-only")));
    if (argc == 1) {
        test_protocol();
        test_torn_record_with_old_marker();
    }
    test_faults();
    return 0;
}
