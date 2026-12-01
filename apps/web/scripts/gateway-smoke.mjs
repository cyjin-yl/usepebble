import assert from 'node:assert/strict'

// Exercise serial-mode UI boundaries with protocol fixtures. This is not a
// hardware or BLE test; the bridge's PTY tests exercise the actual gateway.
export async function gatewaySmoke(browser, base) {
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  const gateway = { version: 1, local_only: true, available: true, source: 'esp_gpio_latch',
    ble_ack: false, fitted_channels: 1, active_limit: 1, qualified_channels: 1,
    powered_mask: 0, ready_mask: 0, faulted: false, power_qualified: true }
  const channel = { id: 1, label: 'CH1', target_id: 'bench', target_name: 'Gateway bench',
    width: 1024, height: 640, power_enabled: false, connected: null, gateway,
    capabilities: { switch: true, frame: false, hid: true, power: true, pair: false, disconnect: false },
    reasons: { frame: 'No screen receiver configured.' } }
  let sent = 0
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    let response
    if (path === '/api/channels') response = { mode: 'serial', active_channel: 1, channels: [channel] }
    else if (path === '/api/operator') response = { run: null, events: [], vlm: { available: false } }
    else if (path === '/api/devices') response = { mode: 'serial', active_device: 'bench', devices: [],
      capacity: { paired_limit: 256, paired_count: 1, hardware_channels: 1, active_limit: 1, connected_count: null },
      roaming: { enabled: false, idle_seconds: 30, min_dwell_seconds: 15 },
      capabilities: { register: false, connect: false, disconnect: false, roam: false } }
    else if (path === '/api/channels/1/power') {
      channel.power_enabled = request.postDataJSON().enabled
      gateway.powered_mask = gateway.ready_mask = channel.power_enabled ? 1 : 0
      response = { ok: true, effect: 'local_power_changed' }
    } else if (path === '/api/channels/1/actions') {
      assert.equal(channel.power_enabled, true)
      assert.equal(request.headers()['x-pebble-target'], 'bench')
      sent++
      response = { ok: true, effect: 'uart_drained' }
    } else throw new Error(`Unexpected gateway UI request: ${path}`)
    await route.fulfill({ json: response })
  })
  try {
    await page.goto(base)
    await page.getByRole('heading', { name: 'Gateway bench', exact: true }).waitFor()
    const input = page.getByRole('textbox', { name: 'Send text' })
    assert.equal(await input.isDisabled(), true, 'A known disabled rail must inhibit HID in serial mode')
    await page.getByRole('switch', { name: 'Power rail' }).click()
    await page.getByRole('status').filter({ hasText: 'Local power switch updated. Bluetooth connection is unverified.' }).waitFor()
    await input.fill('abc')
    await page.getByRole('button', { name: 'Send', exact: true }).click()
    await page.getByRole('status').filter({ hasText: 'Pebble finished forwarding the input. Bluetooth delivery is unverified.' }).waitFor()
    assert.equal(sent, 1)
    assert.equal(channel.connected, null)
    await page.getByRole('switch', { name: 'Power rail' }).click()
    await page.waitForFunction(() => document.querySelector('input[aria-label="Send text"]')?.disabled)
    channel.gateway = { version: 1, local_only: true, available: false, source: 'esp_gpio_latch',
      ble_ack: false, error: 'Gateway reply timed out.' }
    channel.power_enabled = null
    channel.capabilities.hid = channel.capabilities.power = false
    await page.getByText('Gateway reply timed out.', { exact: true }).waitFor()
    assert.equal(await input.isDisabled(), true)
    assert.equal(await page.getByRole('switch', { name: 'Power rail' }).isDisabled(), true)
    assert.deepEqual(errors, [])
    console.log('Gateway UI fixtures passed: known-off inhibition, local ACK labels, BLE unknown and disconnected controls.')
  } finally {
    await page.close()
  }
}
