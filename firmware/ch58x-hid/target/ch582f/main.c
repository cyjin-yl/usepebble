/* CH582F A0 UART-to-BLE application.
 * Initialization follows WCH's CH583 EVT HAL API. WCH SDK sources/binaries
 * are used only with microcontrollers made by Nanjing Qinheng Microelectronics.
 * Pebble changes: checked journaled SNV, RX-only PA8, bounded queues, report-only
 * HID service, one explicit durable bond, and fail-closed handoff. */
#include "CONFIG.h"
#include "RTC.h"
#include "pebble_gatt.h"
#include "ch582_runtime.h"
#include <string.h>

#define PEBBLE_BOND_CAPACITY 1u
#define SNV_LOGICAL_BASE 0x1000u
#define STORE_EEPROM_BASE 0x7000u
#define EVENT_START 0x0001u
#define EVENT_POLL 0x0002u
#define EVENT_CALIBRATE 0x0004u

_Static_assert(PEBBLE_BOND_CAPACITY == 1u, "This binding maps one public SDK bond; no virtual 256-slot store");
_Static_assert(STORE_EEPROM_BASE + 2u * PH_STORE_BANK_BYTES <= EEPROM_MAX_SIZE, "Data Flash range");
__attribute__((aligned(4))) uint32_t MEM_BUF[BLE_MEMHEAP_SIZE / 4u];

/* Read through a debugger. These are local observations, never UART ACKs. */
volatile struct {
    uint32_t startup_error, uart_errors, rx_overflows, tx_overflows;
    uint32_t flash_errors, gatt_errors, unexpected_disconnects;
    uint16_t bond_capacity, connection_handle;
    uint8_t connected, encrypted, nv_consistent;
} pebble_diagnostics = {.bond_capacity = PEBBLE_BOND_CAPACITY, .connection_handle = INVALID_CONNHANDLE};

static struct ph_store store;
static struct ph_core core;
static struct ph_rx_ring rx;
static struct ph_report_queue tx;
static struct ph_drain drain;
static tmosTaskID task;
static uint16_t connection = INVALID_CONNHANDLE;
static uint16_t pairing_connection = INVALID_CONNHANDLE;
static bool connected, core_ready, nv_consistent, started;
static bool pairing_armed;
static bool forced_release;
static enum ph_ble_mode mode = PH_BLE_IDLE;
static uint8_t sent_mask;
static uint32_t now_ms, last_clock, clock_remainder, last_rx_ms;

static bool flash_read(void *context, uint32_t offset, uint8_t *bytes, size_t length)
{
    (void)context;
    if (offset > 2u * PH_STORE_BANK_BYTES || length > 2u * PH_STORE_BANK_BYTES - offset) return false;
    return EEPROM_READ(STORE_EEPROM_BASE + offset, bytes, length) == 0;
}

static bool flash_erase(void *context, uint32_t offset, size_t length)
{
    (void)context;
    if (offset % EEPROM_PAGE_SIZE || length % EEPROM_PAGE_SIZE ||
        offset > 2u * PH_STORE_BANK_BYTES || length > 2u * PH_STORE_BANK_BYTES - offset) return false;
    return EEPROM_ERASE(STORE_EEPROM_BASE + offset, length) == 0;
}

static bool flash_write(void *context, uint32_t offset, const uint8_t *bytes, size_t length)
{
    (void)context;
    if (offset > 2u * PH_STORE_BANK_BYTES || length > 2u * PH_STORE_BANK_BYTES - offset) return false;
    return EEPROM_WRITE(STORE_EEPROM_BASE + offset, (void *)bytes, length) == 0;
}

static const struct ph_flash_io flash_io = {flash_read, flash_erase, flash_write};

static uint32_t snv_read(uint32_t address, uint32_t words, uint32_t *out)
{
    if (store.fault || address < SNV_LOGICAL_BASE || words > PH_STORE_SNV_BYTES / 4u ||
        address - SNV_LOGICAL_BASE > PH_STORE_SNV_BYTES - words * 4u) return 1;
    memcpy(out, store.payload + address - SNV_LOGICAL_BASE, words * 4u);
    return 0;
}

static uint32_t snv_write(uint32_t address, uint32_t words, uint32_t *bytes)
{
    if (address < SNV_LOGICAL_BASE || words > PH_STORE_SNV_BYTES / 4u ||
        address - SNV_LOGICAL_BASE > PH_STORE_SNV_BYTES - words * 4u ||
        !ph_store_write_snv(&store, address - SNV_LOGICAL_BASE, bytes, words * 4u)) {
        ++pebble_diagnostics.flash_errors;
        store.fault = true;
        return 1;
    }
    return 0;
}

static bool set_bond_byte(uint16_t parameter, uint8_t value)
{
    return GAPBondMgr_SetParameter(parameter, sizeof(value), &value) == SUCCESS;
}

static bool set_role_byte(uint16_t parameter, uint8_t value)
{
    return GAPRole_SetParameter(parameter, sizeof(value), &value) == SUCCESS;
}

static bool sdk_bond_count(uint8_t *count)
{
    return GAPBondMgr_GetParameter(GAPBOND_BOND_COUNT, count) == SUCCESS;
}

static bool usb_ready(void *context) { (void)context; return false; }

static bool ble_ready(void *context, uint16_t slot)
{
    (void)context;
    return slot == 0 && connected && nv_consistent && ph_store_occupied(&store) &&
           mode == PH_BLE_RECONNECT && drain.phase == PH_DRAIN_IDLE &&
           linkDB_State(connection, LINK_ENCRYPTED) && linkDB_State(connection, LINK_BOUND) &&
           !pebble_gatt_suspended() && pebble_gatt_subscriptions(connection) != 0;
}

static void start_release(bool forced)
{
    if (!connected || drain.phase != PH_DRAIN_IDLE) return;
    forced_release = forced;
    ph_report_neutralize(&tx, sent_mask);
    ph_drain_begin(&drain, now_ms);
    /* Losing a previously used CCCD prevents proving neutral delivery. */
    if (sent_mask & (uint8_t)~pebble_gatt_subscriptions(connection)) drain.phase = PH_DRAIN_FAILED;
}

static void hid_send(void *context, enum ph_transport transport, uint8_t id,
                      const uint8_t *bytes, size_t length)
{
    (void)context;
    if (transport != PH_BLE || !ble_ready(NULL, 0) ||
        !(pebble_gatt_subscriptions(connection) & (1u << (id - 1u)))) return;
    if (!ph_report_push(&tx, id, bytes, length)) {
        ++pebble_diagnostics.tx_overflows;
        start_release(true);
    }
}

static void ble_configure(void *context, enum ph_ble_mode requested, uint16_t slot)
{
    (void)context;
    mode = requested;
    pairing_armed = false;
    pairing_connection = INVALID_CONNHANDLE;
    if (!started) return;
    (void)set_role_byte(GAPROLE_ADVERT_ENABLED, FALSE);
    if (store.fault || !nv_consistent || (requested != PH_BLE_IDLE && slot != 0)) return;
    if (requested == PH_BLE_IDLE) {
        if (!ph_store_mark(&store, ph_store_occupied(&store), false)) return;
        (void)set_bond_byte(GAPBOND_PERI_PAIRING_MODE, GAPBOND_PAIRING_MODE_NO_PAIRING);
        if (connected) (void)GAPRole_TerminateLink(connection); /* expired/canceled unaccepted pairing */
        return;
    }
    if (requested == PH_BLE_RECONNECT) {
        if (!ph_store_occupied(&store) || !ph_store_mark(&store, true, true) ||
            !set_bond_byte(GAPBOND_PERI_PAIRING_MODE, GAPBOND_PAIRING_MODE_NO_PAIRING) ||
            !set_role_byte(GAPROLE_ADV_FILTER_POLICY, GAP_FILTER_POLICY_WHITE_CON)) return;
    } else {
        uint8_t count = 0;
        if (ph_store_occupied(&store) || !sdk_bond_count(&count) || count != 0 ||
            !set_bond_byte(GAPBOND_PERI_PAIRING_MODE, GAPBOND_PAIRING_MODE_WAIT_FOR_REQ) ||
            !set_role_byte(GAPROLE_ADV_FILTER_POLICY, GAP_FILTER_POLICY_ALL)) return;
    }
    if (!connected && drain.phase == PH_DRAIN_IDLE && set_role_byte(GAPROLE_ADVERT_ENABLED, TRUE))
        pairing_armed = requested == PH_BLE_PAIRING;
}

static bool ble_release_disconnect(void *context, uint16_t previous_slot)
{
    (void)context;
    if (previous_slot != 0) return false;
    if (drain.phase == PH_DRAIN_COMPLETE) {
        drain.phase = PH_DRAIN_IDLE;
        return true;
    }
    if (drain.phase == PH_DRAIN_FAILED) return false;
    if (!connected && drain.phase == PH_DRAIN_IDLE) return true;
    start_release(false);
    return false;
}

static bool ble_clear_bonds(void *context)
{
    (void)context;
    uint8_t count = 0;
    if (connected || store.fault || !set_role_byte(GAPROLE_ADVERT_ENABLED, FALSE) ||
        !set_bond_byte(GAPBOND_PERI_PAIRING_MODE, GAPBOND_PAIRING_MODE_NO_PAIRING) ||
        GAPBondMgr_SetParameter(GAPBOND_ERASE_ALLBONDS, 0, NULL) != SUCCESS ||
        store.fault || !sdk_bond_count(&count) || count != 0 ||
        !ph_store_mark(&store, false, false)) return false;
    nv_consistent = true;
    return true;
}

static bool ble_forget_bond(void *context, uint16_t slot)
{
    return slot == 0 && ble_clear_bonds(context);
}

static const struct ph_hal hal = {usb_ready, ble_ready, hid_send, ble_configure,
                                  ble_clear_bonds, ble_release_disconnect, ble_forget_bond};

static void gap_state(gapRole_States_t state, gapRoleEvent_t *event)
{
    if (state == GAPROLE_STARTED) {
        uint8_t count = 0;
        started = true;
        nv_consistent = sdk_bond_count(&count) && count == (ph_store_occupied(&store) ? 1u : 0u);
        const uint8_t bitmap = ph_store_occupied(&store) ? 1u : 0u;
        const uint16_t selected = ph_store_selected(&store) ? 0u : PH_NO_SLOT;
        core_ready = ph_core_init_registry(&core, &hal, NULL, &bitmap, sizeof(bitmap), PEBBLE_BOND_CAPACITY, selected);
    } else if (state == GAPROLE_CONNECTED) {
        if (!event || event->gap.opcode != GAP_LINK_ESTABLISHED_EVENT || event->gap.hdr.status != SUCCESS) return;
        connection = event->linkCmpl.connectionHandle;
        pairing_connection = mode == PH_BLE_PAIRING && pairing_armed ? connection : INVALID_CONNHANDLE;
        pairing_armed = false;
        connected = true;
        sent_mask = 0;
        memset(&tx, 0, sizeof(tx));
        pebble_gatt_connected();
        (void)set_role_byte(GAPROLE_ADVERT_ENABLED, FALSE);
        if (mode == PH_BLE_IDLE || !nv_consistent || store.fault || drain.phase != PH_DRAIN_IDLE)
            (void)GAPRole_TerminateLink(connection);
    } else if (connected && event && event->gap.opcode == GAP_LINK_TERMINATED_EVENT &&
               event->gap.hdr.status == SUCCESS && event->linkTerminate.connectionHandle == connection) {
        connected = false;
        pairing_connection = INVALID_CONNHANDLE;
        connection = INVALID_CONNHANDLE;
        pebble_gatt_reset();
        memset(&tx, 0, sizeof(tx));
        if (drain.phase == PH_DRAIN_DISCONNECT || drain.phase == PH_DRAIN_REPORTS)
            (void)ph_drain_poll(&drain, false, true, 0, now_ms);
        else if (drain.phase == PH_DRAIN_IDLE) {
            ++pebble_diagnostics.unexpected_disconnects;
            ble_configure(NULL, mode, mode == PH_BLE_IDLE ? PH_NO_SLOT : 0);
        }
    } else if (state == GAPROLE_ERROR) {
        /* An error state alone is not evidence that the link disconnected. */
        if (drain.phase != PH_DRAIN_IDLE) drain.phase = PH_DRAIN_FAILED;
        if (connected) (void)GAPRole_TerminateLink(connection);
    }
}

static void pairing_state(uint16_t handle, uint8_t state, uint8_t status)
{
    if (!connected || handle != connection || !core_ready) return;
    if (state == GAPBOND_PAIRING_STATE_BOND_SAVED) {
        uint8_t count = 0;
        if (status == SUCCESS && mode == PH_BLE_PAIRING && pairing_connection == handle && core.pairing_ms && core.pair_slot == 0 &&
            !store.fault && sdk_bond_count(&count) && count == 1 &&
            linkDB_State(connection, LINK_ENCRYPTED) && ph_store_mark(&store, true, true)) {
            nv_consistent = true;
            if (!ph_core_bond_saved(&core, 0)) nv_consistent = false;
        } else {
            nv_consistent = false; /* orphan/stale/failed save; explicit CLEAR required */
            (void)GAPRole_TerminateLink(connection);
        }
    } else if (state == GAPBOND_PAIRING_STATE_COMPLETE && status != SUCCESS) {
        (void)GAPRole_TerminateLink(connection);
    }
}

static void passcode(uint8_t *address, uint16_t handle, uint8_t input, uint8_t output)
{
    (void)address; (void)input; (void)output;
    /* A0 has no trusted passkey input/display path. Never accept a fixed PIN. */
    (void)GAPBondMgr_PasscodeRsp(handle, SMP_PAIRING_FAILED_PASSKEY_ENTRY_FAILED, 0);
}

static gapBondCBs_t bond_callbacks = {passcode, pairing_state, NULL};
static gapRolesCBs_t role_callbacks = {gap_state, NULL, NULL};

static void service_uart(void)
{
    if (rx.lost) {
        PFIC_DisableIRQ(UART1_IRQn);
        ph_rx_reset(&rx);
        R8_UART1_FCR |= RB_FCR_RX_FIFO_CLR;
        PFIC_EnableIRQ(UART1_IRQn);
        ph_core_uart_reset(&core);
        start_release(true);
        return;
    }
    uint8_t byte;
    unsigned budget = 128;
    while (budget-- && ph_rx_pop(&rx, &byte)) {
        if (core_ready) ph_core_receive(&core, &byte, 1);
        last_rx_ms = now_ms;
    }
    if (core.used && (uint32_t)(now_ms - last_rx_ms) >= 10u) ph_core_uart_reset(&core);
}

static void service_reports(void)
{
    if (!connected) return;
    if (store.fault || !nv_consistent) { (void)GAPRole_TerminateLink(connection); return; }
    const struct ph_report *report = ph_report_front(&tx);
    if (report) {
        const bStatus_t status = pebble_gatt_send(connection, report->id, report->bytes, report->length);
        if (status == SUCCESS) {
            sent_mask |= 1u << (report->id - 1u);
            ph_report_pop(&tx);
        } else if (status != bleMemAllocError && status != MSG_BUFFER_NOT_AVAIL && status != blePending) {
            ++pebble_diagnostics.gatt_errors;
            start_release(true);
            if (drain.phase == PH_DRAIN_REPORTS) drain.phase = PH_DRAIN_FAILED;
        }
    }
    if (ph_drain_poll(&drain, connected, tx.count == 0,
                      LL_GetNumberOfUnAckPacket(connection), now_ms) == PH_DRAIN_REQUEST_DISCONNECT) {
        if (GAPRole_TerminateLink(connection) != SUCCESS) drain.phase = PH_DRAIN_FAILED;
    }
    if (drain.phase == PH_DRAIN_FAILED) (void)GAPRole_TerminateLink(connection);
}

/* RTC.c from the pinned SDK calls this exact public HAL hook. */
void Lib_Calibration_LSI(void) { Calibration_LSI(Level_64); }

static uint16_t temperature(void)
{
    const uint8_t saved_sensor = R8_TEM_SENSOR, saved_channel = R8_ADC_CHANNEL;
    const uint8_t saved_config = R8_ADC_CFG, saved_touch = R8_TKEY_CFG;
    ADC_InterTSSampInit();
    R8_ADC_CONVERT |= RB_ADC_START;
    while (R8_ADC_CONVERT & RB_ADC_START) { }
    const uint16_t value = R16_ADC_DATA;
    R8_TEM_SENSOR = saved_sensor; R8_ADC_CHANNEL = saved_channel;
    R8_ADC_CFG = saved_config; R8_TKEY_CFG = saved_touch;
    return value;
}

static tmosEvents process_events(tmosTaskID id, tmosEvents events)
{
    if (events & SYS_EVENT_MSG) {
        uint8_t *message;
        while ((message = tmos_msg_receive(id)) != NULL) {
            if (((tmos_event_hdr_t *)message)->event == GATT_MSG_EVENT)
                GATT_bm_free(&((gattMsgEvent_t *)message)->msg, ((gattMsgEvent_t *)message)->method);
            tmos_msg_deallocate(message);
        }
        events ^= SYS_EVENT_MSG;
    }
    if (events & EVENT_START) {
        if (GAPRole_PeripheralStartDevice(task, &bond_callbacks, &role_callbacks) != SUCCESS)
            pebble_diagnostics.startup_error = 6;
        events ^= EVENT_START;
    }
    if (events & EVENT_POLL) {
        const uint32_t clock = TMOS_GetSystemClock();
        const uint64_t scaled = (uint64_t)(uint32_t)(clock - last_clock) * 5u + clock_remainder;
        const uint32_t elapsed = (uint32_t)(scaled / 8u);
        last_clock = clock; clock_remainder = (uint32_t)(scaled % 8u); now_ms += elapsed;
        if (core_ready) ph_core_tick(&core, elapsed);
        service_uart();
        service_reports();
        /* An RX/TX fault initiated by this HAL has no pending core command.
         * Consume its proven completion through the public core API so a
         * later SELECT 0 does not take the "already selected" fast path. */
        if (core_ready && forced_release && drain.phase == PH_DRAIN_COMPLETE && ph_core_disconnect(&core)) {
            drain.phase = PH_DRAIN_IDLE;
            forced_release = false;
        }
        pebble_diagnostics.connected = connected;
        pebble_diagnostics.connection_handle = connection;
        pebble_diagnostics.encrypted = connected && linkDB_State(connection, LINK_ENCRYPTED);
        pebble_diagnostics.nv_consistent = nv_consistent && !store.fault;
        tmos_start_task(task, EVENT_POLL, MS1_TO_SYSTEM_TIME(5));
        events ^= EVENT_POLL;
    }
    if (events & EVENT_CALIBRATE) {
        BLE_RegInit();
        Lib_Calibration_LSI();
        tmos_start_task(task, EVENT_CALIBRATE, MS1_TO_SYSTEM_TIME(120000));
        events ^= EVENT_CALIBRATE;
    }
    return events;
}

__INTERRUPT __HIGH_CODE void UART1_IRQHandler(void)
{
    const uint8_t status = R8_UART1_LSR;
    if (status & (RB_LSR_OVER_ERR | RB_LSR_PAR_ERR | RB_LSR_FRAME_ERR | RB_LSR_BREAK_ERR)) {
        rx.lost = true; ++pebble_diagnostics.uart_errors;
    }
    unsigned budget = 16;
    while (budget-- && R8_UART1_RFC) {
        const uint8_t byte = R8_UART1_RBR;
        if (!ph_rx_push(&rx, byte)) ++pebble_diagnostics.rx_overflows;
    }
    (void)R8_UART1_IIR;
}

static void uart_init(void)
{
    R16_PIN_ALTERNATE &= (uint16_t)~RB_PIN_UART1;
    GPIOA_ModeCfg(GPIO_Pin_8, GPIO_ModeIN_PU);
    UART1_DefInit();
    UART1_BaudRateCfg(115200);
    R8_UART1_IER = 0; /* TX driver stays disabled; A0 has no return wire. */
    UART1_INTCfg(ENABLE, RB_IER_RECV_RDY | RB_IER_LINE_STAT);
    PFIC_EnableIRQ(UART1_IRQn);
}

static bool radio_init(void)
{
    bleConfig_t config = {0};
    if (memcmp(VER_LIB, VER_FILE, strlen(VER_FILE)) != 0) return false;
    SysTick_Config(SysTick_LOAD_RELOAD_Msk);
    PFIC_DisableIRQ(SysTick_IRQn);
    config.MEMAddr = (uint32_t)MEM_BUF; config.MEMLen = sizeof(MEM_BUF);
    config.SNVAddr = SNV_LOGICAL_BASE; config.SNVBlock = PH_STORE_SNV_BYTES; config.SNVNum = 1;
    config.readFlashCB = snv_read; config.writeFlashCB = snv_write;
    config.BufMaxLen = 27; config.BufNumber = 5; config.TxNumEvent = 1;
    config.TxPower = LL_TX_POWEER_0_DBM; config.ConnectNumber = 1;
    config.SelRTCClock = 1; config.srandCB = SYS_GetSysTickCnt;
    config.tsCB = temperature; config.rcCB = Lib_Calibration_LSI;
    if (GetMACAddress(config.MacAddr) != 0) return false;
    return BLE_LibInit(&config) == SUCCESS;
}

int main(void)
{
    /* Selected 9 pF crystal, external capacitors DNP. Code 1 = 12 pF each;
     * 9 pF effective assumes 3 pF stray and still requires measured tuning. */
    HSECFG_Capacitance(HSECap_12p);
    SetSysClock(CLK_SOURCE_PLL_60MHz);
    if (!ph_store_open(&store, &flash_io, NULL)) { pebble_diagnostics.startup_error = 1; for (;;) { } }
    if (!radio_init()) { pebble_diagnostics.startup_error = 2; for (;;) { } }
    HAL_TimeInit();
    GAPRole_PeripheralInit();
    GGS_AddService(GATT_ALL_SERVICES);
    GATTServApp_AddService(GATT_ALL_SERVICES);
    if (pebble_gatt_init() != SUCCESS) { pebble_diagnostics.startup_error = 3; for (;;) { } }
    const uint8_t advertising[] = {2, GAP_ADTYPE_FLAGS, GAP_ADTYPE_FLAGS_GENERAL | GAP_ADTYPE_FLAGS_BREDR_NOT_SUPPORTED,
                                  3, GAP_ADTYPE_16BIT_COMPLETE, 0x12, 0x18,
                                  3, GAP_ADTYPE_APPEARANCE, 0xc0, 0x03};
    const uint8_t scan_response[] = {10, GAP_ADTYPE_LOCAL_NAME_COMPLETE, 'P','e','b','b','l','e',' ','A','0'};
    const uint8_t name[] = "Pebble A0";
    if (!set_role_byte(GAPROLE_ADVERT_ENABLED, FALSE) ||
        GAPRole_SetParameter(GAPROLE_ADVERT_DATA, sizeof(advertising), (void *)advertising) != SUCCESS ||
        GAPRole_SetParameter(GAPROLE_SCAN_RSP_DATA, sizeof(scan_response), (void *)scan_response) != SUCCESS ||
        GGS_SetParameter(GGS_DEVICE_NAME_ATT, sizeof(name), (void *)name) != SUCCESS ||
        !set_bond_byte(GAPBOND_PERI_PAIRING_MODE, GAPBOND_PAIRING_MODE_NO_PAIRING) ||
        !set_bond_byte(GAPBOND_PERI_BONDING_ENABLED, TRUE) ||
        !set_bond_byte(GAPBOND_PERI_MITM_PROTECTION, FALSE) ||
        !set_bond_byte(GAPBOND_PERI_IO_CAPABILITIES, GAPBOND_IO_CAP_NO_INPUT_NO_OUTPUT) ||
        !set_bond_byte(GAPBOND_ERASE_AUTO, FALSE) ||
        !set_bond_byte(GAPBOND_AUTO_SYNC_WL, TRUE) || !set_bond_byte(GAPBOND_AUTO_SYNC_RL, TRUE)) {
        pebble_diagnostics.startup_error = 4; for (;;) { }
    }
    task = TMOS_ProcessEventRegister(process_events);
    if (task == 0xff) { pebble_diagnostics.startup_error = 5; for (;;) { } }
    uart_init();
    last_clock = TMOS_GetSystemClock();
    tmos_set_event(task, EVENT_START);
    tmos_start_task(task, EVENT_POLL, MS1_TO_SYSTEM_TIME(5));
    tmos_start_task(task, EVENT_CALIBRATE, MS1_TO_SYSTEM_TIME(500));
    for (;;) TMOS_SystemProcess();
}
