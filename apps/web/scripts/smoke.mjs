import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { gatewaySmoke } from './gateway-smoke.mjs'

const project = new URL('../', import.meta.url)
const entries = Object.entries(JSON.parse(await readFile(new URL('package-lock.json', project), 'utf8')).packages)
const proto = entries.filter(([name]) => name.includes('node_modules/@proto.ui/'))
assert(proto.length > 3 && proto.every(([, entry]) => entry.version === '0.3.0-rc.1'))
const managedBridge = process.env.PEBBLE_SMOKE_BRIDGE === '1'
assert(!(managedBridge && process.env.PEBBLE_SMOKE_URL), 'Choose a managed bridge or an existing mock URL, not both')
const bridgeMode = managedBridge || !!process.env.PEBBLE_SMOKE_URL
const base = process.env.PEBBLE_SMOKE_URL || (managedBridge ? 'http://127.0.0.1:8030' : 'http://127.0.0.1:4173')
const stateDirectory = managedBridge ? await mkdtemp(join(tmpdir(), 'pebble-smoke-')) : null
const preview = managedBridge ? spawn(process.env.PYTHON || 'python3', ['-m', 'bridge', '--host', '127.0.0.1', '--port', '8030'], {
  cwd: new URL('../../', project), stdio: 'inherit', env: { ...process.env,
    PEBBLE_MODE: 'mock', PEBBLE_HARDWARE_CHANNELS: '4', PEBBLE_ACTIVE_LIMIT: '4', PEBBLE_PAIRED_LIMIT: '256',
    PEBBLE_REGISTRY_FILE: join(stateDirectory, 'registry.json'), PEBBLE_WEB_DIST: fileURLToPath(new URL('dist/', project)),
  },
}) : process.env.PEBBLE_SMOKE_URL ? null : spawn(process.execPath, ['node_modules/vite/bin/vite.js', 'preview', '--host', '127.0.0.1', '--port', '4173', '--strictPort'], { cwd: project, stdio: 'inherit' })
const screenshot = fileURLToPath(new URL('../../../docs/assets/usepebble-web.png', import.meta.url))
let browser
try {
  for (let attempt = 0; ; attempt++) {
    if (preview?.exitCode != null) throw new Error(`Preview exited (${preview.exitCode})`)
    if (await fetch(base).then(response => response.ok).catch(() => false)) break
    assert(attempt < 40, 'preview was not ready')
    await new Promise(resolve => setTimeout(resolve, 125))
  }
  if (bridgeMode) {
    const health = await fetch(`${base}/healthz`).then(response => response.json())
    assert.equal(health.mode, 'mock', 'Bridge integration smoke only runs against mock mode')
  }
  browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined,
    ...(process.env.PEBBLE_CHROMIUM_SINGLE_PROCESS === '1' ? { args: ['--single-process', '--no-zygote', '--disable-dev-shm-usage'] } : {}),
  })
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, colorScheme: 'light' })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', event => { if (event.type() === 'error') errors.push(event.text()) })
  await page.goto(`${base}/?demo=1`)
  await page.getByRole('heading', { name: 'Bench Mac' }).waitFor()
  await page.getByRole('textbox', { name: 'Send text' }).waitFor()
  assert.equal(await page.getByRole('navigation', { name: 'HID channels' }).getByRole('button').count(), 4)
  await page.getByRole('heading', { name: 'Devices', exact: true }).waitFor()
  await page.getByRole('textbox', { name: 'Search devices' }).fill('Workshop')
  assert.equal(await page.getByRole('article').count(), 1)
  await page.getByRole('textbox', { name: 'Search devices' }).fill('')
  await mkdir(new URL('../../../docs/assets/', import.meta.url), { recursive: true })
  await page.screenshot({ path: screenshot, fullPage: true, animations: 'disabled' })

  const rail = page.getByRole('switch', { name: 'Power rail' })
  assert.equal(await rail.getAttribute('aria-checked'), 'true')
  await rail.focus()
  await page.keyboard.press('Space')
  await page.getByText('Disabled TPS22918 rail', { exact: true }).first().waitFor()
  assert.equal(await rail.getAttribute('aria-checked'), 'false')
  await rail.click()
  await page.getByRole('button', { name: 'Pair', exact: true }).click()
  await page.getByRole('row', { name: /Opened pairing window/ }).waitFor()
  await page.getByRole('textbox', { name: 'Send text' }).fill('abc')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await page.getByRole('row', { name: /Typed 3 characters/ }).waitFor()
  await page.getByRole('button', { name: 'Move right' }).click()
  await page.getByRole('row', { name: /Moved the pointer/ }).waitFor()
  await page.getByRole('button', { name: 'Capture input' }).click()
  await page.getByRole('button', { name: 'Release input' }).waitFor()
  await page.waitForFunction(() => document.activeElement === document.querySelector('.stream.capturing'))
  await page.keyboard.press('A')
  await page.getByRole('row', { name: /Pressed .*A/ }).waitFor()
  await page.locator('.sample-desktop').click()
  await page.getByRole('row', { name: /Tapped the viewport/ }).waitFor()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Capture input' }).waitFor()
  await page.getByRole('button', { name: /Linux station/ }).click()
  await page.getByRole('heading', { name: 'Linux station' }).waitFor()

  await page.getByRole('tab', { name: 'Agent' }).click()
  await page.getByRole('textbox', { name: 'Agent task' }).fill('Check the receiver')
  await page.getByRole('button', { name: 'Dispatch task' }).click()
  await page.getByRole('row', { name: /Completed sample task: Check the receiver/ }).waitFor()
  await page.getByRole('tab', { name: 'Input' }).click()
  await page.getByRole('textbox', { name: 'Send text' }).waitFor()

  const recoveryTrigger = page.getByRole('button', { name: /Firmware & recovery/ })
  await recoveryTrigger.click()
  await page.getByRole('dialog', { name: /Firmware & recovery/ }).getByText('One-way UART').waitFor()
  await page.keyboard.press('Escape')
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  const appearance = page.getByRole('combobox', { name: 'Appearance' })
  await appearance.click()
  await page.getByRole('option', { name: 'Dark' }).click()
  await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark')
  await page.setViewportSize({ width: 390, height: 844 })
  const widths = await page.evaluate(() => ({ page: document.documentElement.scrollWidth, viewport: innerWidth }))
  assert(widths.page <= widths.viewport, `Narrow viewport overflows: ${JSON.stringify(widths)}`)
  await page.getByText('About demo mode', { exact: true }).hover()
  await page.getByText('This session does not send commands to hardware.', { exact: true }).waitFor()
  assert.deepEqual(errors, [])
  console.log(`Demo smoke passed: 9 Proto UI families, 4 channels, HID, agent trace, recovery, theme, tooltip and narrow viewport. Browser errors: ${errors.length}.`)

  if (bridgeMode) {
    await page.setViewportSize({ width: 1440, height: 1000 })
    await page.goto(base)
    await page.locator('.stream img').waitFor({ timeout: 8000 })
    await page.getByRole('button', { name: /CH3/ }).click()
    await page.waitForFunction(async () => (await (await fetch('/api/channels')).json()).active_channel === 3)
    await page.locator('.stream img[alt="Screen from CH3"]').waitFor()
    await page.getByRole('textbox', { name: 'Send text' }).fill('pebble smoke')
    const response = page.waitForResponse(resp => resp.url().endsWith('/api/channels/3/actions'))
    await page.getByRole('button', { name: 'Send', exact: true }).click()
    const actionResponse = await response
    assert.equal(actionResponse.status(), 200)
    assert.equal(actionResponse.request().headers()['x-pebble-target'], 'linux', 'HID must identify the expected target, not just its current channel')
    // Device identity survives connection-limit changes and channel reuse.
    const unique = `browser-${Date.now()}`
    await page.getByRole('button', { name: 'Add device', exact: true }).click()
    await page.getByRole('textbox', { name: 'Device name', exact: true }).fill('Browser test laptop')
    await page.getByRole('textbox', { name: 'Device ID', exact: true }).fill(unique)
    await page.getByRole('button', { name: 'Remember device', exact: true }).click()
    const device = page.getByRole('article', { name: 'Browser test laptop', exact: true })
    await device.waitFor()
    await device.getByRole('button', { name: 'Connect', exact: true }).click()
    await page.getByRole('heading', { name: 'Browser test laptop', exact: true }).waitFor()
    await device.getByRole('button', { name: 'Selected', exact: true }).waitFor()
    await device.getByRole('button', { name: 'Pin', exact: true }).click()
    await device.getByRole('button', { name: 'Pinned', exact: true }).waitFor()
    await device.getByRole('button', { name: 'Pinned', exact: true }).click()
    await device.getByRole('button', { name: 'Pin', exact: true }).waitFor()
    await page.getByRole('combobox', { name: 'Connection limit' }).click()
    await page.getByRole('option', { name: '2', exact: true }).click()
    await page.waitForFunction(async id => {
      const snapshot = await (await fetch('/api/devices')).json()
      return snapshot.capacity.active_limit === 2 && snapshot.capacity.connected_count <= 2 && snapshot.devices.some(device => device.id === id)
    }, unique)
    const autoRoam = page.getByRole('switch', { name: 'Auto roam' })
    const enabled = await autoRoam.getAttribute('aria-checked') === 'true'
    await autoRoam.click()
    await page.waitForFunction(async expected => (await (await fetch('/api/roaming')).json()).enabled === expected, !enabled)
    await page.getByRole('textbox', { name: 'Search devices' }).fill(unique)
    assert.equal(await page.getByRole('article').count(), 1)
    await page.setViewportSize({ width: 390, height: 844 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Device controls overflow the mobile viewport')
    // Clean up the test record, restoring a live four-channel bridge.
    await page.request.post(`${base}/api/devices/${unique}/disconnect`)
    assert.equal((await page.request.delete(`${base}/api/devices/${unique}`)).status(), 200)
    assert.equal((await page.request.patch(`${base}/api/product`, { data: { active_limit: 4 } })).status(), 200)
    await page.request.patch(`${base}/api/roaming`, { data: { enabled } })
    assert.deepEqual(errors, [])
    console.log('Host bridge smoke passed: HTTP channel selection, WebSocket PNG, HID, remembered device CRUD, pinned connection, 2/4 capacity, roaming control, search and mobile layout; browser errors: 0.')
  }
  await gatewaySmoke(browser, base)
  console.log(`Screenshot: ${screenshot}`)
} finally {
  await browser?.close()
  preview?.kill()
  if (stateDirectory) await rm(stateDirectory, { recursive: true, force: true })
}
